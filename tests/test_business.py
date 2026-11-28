import copy
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.business import DATA, assessment, dispatch, fresh, history, validate_case


class BusinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.previous = os.environ.get("SHOPSHIELD_DB")
        os.environ["SHOPSHIELD_DB"] = str(Path(self.temp.name) / "test.sqlite3")

    def tearDown(self):
        if self.previous is None:
            os.environ.pop("SHOPSHIELD_DB", None)
        else:
            os.environ["SHOPSHIELD_DB"] = self.previous
        self.temp.cleanup()

    def call(self, cid, tool, **args):
        result = dispatch({"operation": "tool", "case_id": cid, "tool": tool, "args": args})
        self.assertNotIn("error", result, result)
        return result

    def prepare(self, cid):
        for name in ["intake", "risk", "refund", "execution"]:
            self.call(cid, "load_skill", name=name)
        evaluation = self.call(cid, "assess_request")
        if evaluation["decision"] in ("APPROVE_REFUND_ONLY", "APPROVE_RETURN_REFUND"):
            quote = self.call(cid, "calculate_refund")
            self.assertEqual(quote["status"], "calculated")
        return self.call(cid, "record_decision", decision=evaluation["decision"], rule_ids=evaluation["rule_ids"], reason_summary=evaluation["message"])

    def read(self, cid):
        return dispatch({"operation": "read", "case_id": cid})

    def test_all_seed_data_and_field_limits(self):
        for case in DATA["cases"]:
            validate_case(case)
        case = copy.deepcopy(DATA["cases"][0])
        case["order_record"]["items"][0]["name"] = "字" * 21
        with self.assertRaises(ValueError): validate_case(case)
        case = copy.deepcopy(DATA["cases"][0])
        case["request"]["description"] = "字" * 501
        with self.assertRaises(ValueError): validate_case(case)
        case = copy.deepcopy(DATA["cases"][0])
        case["order_record"]["items"][0]["unit_price"] = 0.001
        with self.assertRaises(ValueError): validate_case(case)

    def test_fixture_goods_facts_match_shipping_and_confirmed_damage(self):
        for case in DATA["cases"]:
            if case["case_id"] == "CANCEL":
                self.assertTrue(all(not item["unsealed"] for item in case["order_record"]["items"]))
            if case["case_id"] in ("QUALITY", "RISK"):
                requested = {item["item_id"] for item in case["request"]["items"]}
                for item in case["order_record"]["items"]:
                    if item["item_id"] in requested:
                        self.assertFalse(item["intact"])

    def test_calendar_deadline_uses_first_request(self):
        record = fresh(DATA["cases"][0])
        record["case"]["order_record"].update(paid_at="2026-10-30 12:00:00", shipped_at="2026-10-31 12:00:00", delivered_at="2026-11-01 14:30:00")
        record["case"]["request"]["submitted_at"] = "2026-11-08 23:59:59"
        self.assertEqual(assessment(record)["decision"], "APPROVE_RETURN_REFUND")
        record["case"]["request"]["submitted_at"] = "2026-11-09 00:00:00"
        self.assertEqual(assessment(record)["decision"], "REJECT_APPLICATION")

    def test_history_deduplicates_other_orders(self):
        record = fresh(next(case for case in DATA["cases"] if case["case_id"] == "RISK"))
        record["case"]["buyer_profile"]["after_sales"] *= 2
        self.assertEqual(history(record)["distinct_refund_only_orders_30d"], 3)
        self.assertTrue(history(record)["triggered"])
        record["case"]["request"]["service_type"] = "RETURN_REFUND"
        self.assertFalse(history(record)["triggered"])

    def test_positive_return_waits_for_inspection_and_is_idempotent(self):
        self.prepare("NORMAL")
        self.assertEqual(self.call("NORMAL", "execute_plan")["status"], "待退货／待验收")
        self.assertEqual(len(self.read("NORMAL")["payments"]), 0)
        result = dispatch({"operation": "demo", "case_id": "NORMAL", "action": "inspect"})
        self.assertEqual(result["status"], "已退款")
        self.assertEqual(result["case"]["order_record"]["total_refunded_amount"], 90)
        self.call("NORMAL", "execute_plan")
        self.assertEqual(len(self.read("NORMAL")["payments"]), 1)
        self.assertEqual(self.read("NORMAL")["case"]["order_record"]["items"][1]["processed_qty"], 1)

    def test_zero_needs_confirmation_and_never_creates_payment(self):
        self.prepare("ZERO")
        self.assertEqual(self.call("ZERO", "execute_plan")["status"], "待用户确认方案")
        with self.assertRaises(ValueError):
            dispatch({"operation": "demo", "case_id": "ZERO", "action": "inspect"})
        dispatch({"operation": "demo", "case_id": "ZERO", "action": "confirm_zero"})
        result = dispatch({"operation": "demo", "case_id": "ZERO", "action": "inspect"})
        self.assertEqual(result["status"], "已完成")
        self.assertEqual(result["payments"], [])
        self.assertEqual(result["case"]["order_record"]["items"][1]["processed_qty"], 1)

    def test_history_zero_return_carries_discount_difference(self):
        self.prepare("HISTORY")
        self.assertEqual(self.read("HISTORY")["quote"]["refund_yuan"], 90)

    def test_unknown_payment_queries_original_intent_once(self):
        self.prepare("UNKNOWN")
        self.assertEqual(self.call("UNKNOWN", "execute_plan")["status"], "结果待核实")
        initial = self.read("UNKNOWN")["payments"][0]
        self.call("UNKNOWN", "execute_plan")
        self.assertEqual(self.read("UNKNOWN")["payments"][0]["attempts"], 1)
        self.call("UNKNOWN", "query_payment")
        self.call("UNKNOWN", "query_payment")
        record = self.read("UNKNOWN")
        self.assertEqual(record["payments"][0]["payment_id"], initial["payment_id"])
        self.assertEqual(record["case"]["order_record"]["total_refunded_amount"], 80)
        self.assertEqual(record["case"]["order_record"]["items"][0]["processed_qty"], 1)

    def test_cancel_requires_confirmed_stop_shipping(self):
        self.prepare("CANCEL")
        self.assertEqual(self.call("CANCEL", "execute_plan")["status"], "待退款")
        self.assertEqual(self.read("CANCEL")["payments"], [])
        result = dispatch({"operation": "demo", "case_id": "CANCEL", "action": "cancel"})
        self.assertEqual(result["case"]["order_record"]["total_refunded_amount"], 100)

    def test_non_standard_risk_and_evidence_paths(self):
        for cid, expected in [("QUALITY", "待人工复核"), ("RISK", "待人工复核"), ("EVIDENCE", "待补充凭证"), ("RESEND", "待补发／待换货")]:
            self.prepare(cid)
            self.call(cid, "execute_plan")
            record = self.read(cid)
            self.assertEqual(record["status"], expected)
            self.assertIsNotNone(record["task"])
            self.assertEqual(record["payments"], [])

    def test_concurrent_execute_cannot_double_pay(self):
        self.prepare("UNKNOWN")
        case = self.read("UNKNOWN")["case"]
        # Start another eligible case with known inspection and successful gateway.
        case["case_id"] = "NORMAL"
        case["order_record"]["order_id"] = "ORD-NORMAL"
        case["buyer_profile"]["user_id"] = "U-NORMAL"
        case["order_record"]["user_id"] = "U-NORMAL"
        case["fulfillment"]["payment_behavior"] = "SUCCESS"
        dispatch({"operation": "edit", "case_id": "NORMAL", "case": case})
        self.prepare("NORMAL")
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: dispatch({"operation": "tool", "case_id": "NORMAL", "tool": "execute_plan", "args": {}}), range(4)))
        record = self.read("NORMAL")
        self.assertEqual(len(record["payments"]), 1)
        self.assertEqual(record["case"]["order_record"]["total_refunded_amount"], 80)
        self.assertEqual(record["case"]["order_record"]["items"][0]["processed_qty"], 1)

    def test_supplement_keeps_original_application_time(self):
        self.prepare("EVIDENCE")
        original = self.read("EVIDENCE")["case"]["request"]["submitted_at"]
        result = dispatch({"operation": "supplement", "case_id": "EVIDENCE", "description": "仓库核验照片，确认破损。"})
        self.assertEqual(result["status"], "已受理")
        self.assertEqual(result["case"]["request"]["submitted_at"], original)
        self.assertEqual(assessment(result)["decision"], "APPROVE_RETURN_REFUND")

    def test_inconsistent_historical_settlement_goes_to_review(self):
        record = fresh(DATA["cases"][0])
        record["case"]["order_record"]["items"][0]["processed_qty"] = 1
        self.assertEqual(assessment(record)["decision"], "ESCALATE_TO_MANAGER")
        self.assertIn("R-042", assessment(record)["rule_ids"])

    def test_unverified_identity_does_not_expose_order(self):
        case = copy.deepcopy(DATA["cases"][0])
        case["fulfillment"]["ownership_verified"] = False
        dispatch({"operation": "edit", "case_id": "NORMAL", "case": case})
        result = self.call("NORMAL", "get_case")
        self.assertEqual(result["access"], "IDENTITY_REQUIRED")
        self.assertNotIn("order_record", result["case"])
        self.assertEqual(self.call("NORMAL", "load_skill", name="intake")["name"], "intake")
        self.assertEqual(self.call("NORMAL", "assess_request")["decision"], "REQUEST_SUPPLEMENT_EVIDENCE")

    def test_decision_cannot_override_facts(self):
        self.call("RISK", "load_skill", name="intake")
        self.call("RISK", "load_skill", name="execution")
        self.call("RISK", "load_skill", name="risk")
        result = dispatch({"operation": "tool", "case_id": "RISK", "tool": "record_decision", "args": {"decision": "APPROVE_REFUND_ONLY", "rule_ids": ["R-035"], "reason_summary": "测试越权"}})
        self.assertIn("error", result)
        self.assertEqual(self.read("RISK")["status"], "已受理")


if __name__ == "__main__": unittest.main()
