import copy
import unittest
from app.business import DATA, calculate, fresh, refund_summary
from tests import test_business as helpers


class RefundDisplayTests(unittest.TestCase):
    setUp = helpers.BusinessTests.setUp
    tearDown = helpers.BusinessTests.tearDown
    call = helpers.BusinessTests.call
    prepare = helpers.BusinessTests.prepare
    read = helpers.BusinessTests.read

    def test_all_ordinary_previews_use_actual_calculator_without_writing(self):
        expected = {"NORMAL": 90, "ZERO": 0, "HISTORY": 90, "CANCEL": 100, "UNKNOWN": 80}
        for case in DATA["cases"][:10]:
            record = fresh(case)
            original = copy.deepcopy(record)
            shown = refund_summary(record)
            self.assertEqual(record, original, case["case_id"])
            if case["case_id"] in expected:
                self.assertEqual(shown["stage"], "estimated")
                self.assertEqual(shown["refund_yuan"], expected[case["case_id"]])
                self.assertEqual(shown["refund_yuan"], calculate(record)["refund_fen"] / 100)
            else:
                self.assertIsNone(shown["refund_yuan"], case["case_id"])
                self.assertEqual(shown["stage"], "unavailable")

    def test_quote_plan_display_payment_and_balance_match(self):
        for cid, amount, action in [("NORMAL", 90, "inspect"), ("HISTORY", 90, "inspect"), ("CANCEL", 100, "cancel")]:
            self.prepare(cid)
            before = self.read(cid)
            self.assertEqual(before["refund_summary"]["stage"], "confirmed")
            self.assertEqual(before["refund_summary"]["refund_yuan"], amount)
            self.assertEqual(before["quote"]["refund_fen"], before["plan"]["refund_fen"])
            self.assertEqual(before["case"]["order_record"]["total_refunded_amount"], 0)
            from app.business import dispatch
            dispatch({"operation": "demo", "case_id": cid, "action": action})
            after = self.read(cid)
            self.assertEqual(after["refund_summary"]["refund_yuan"], amount)
            self.assertEqual(after["payments"][0]["amount_yuan"], amount)
            self.assertEqual(after["case"]["order_record"]["total_refunded_amount"], amount)
            self.assertEqual(after["refund_summary"]["quote"], before["quote"])

    def test_unknown_payment_keeps_amount_before_and_after_query(self):
        self.prepare("UNKNOWN")
        self.call("UNKNOWN", "execute_plan")
        self.assertEqual(self.read("UNKNOWN")["refund_summary"]["refund_yuan"], 80)
        self.assertEqual(self.read("UNKNOWN")["case"]["order_record"]["total_refunded_amount"], 0)
        self.call("UNKNOWN", "query_payment")
        self.assertEqual(self.read("UNKNOWN")["refund_summary"]["refund_yuan"], 80)

    def test_zero_is_real_amount_and_pending_decisions_have_no_amount(self):
        self.prepare("ZERO")
        self.assertEqual(self.read("ZERO")["refund_summary"]["refund_yuan"], 0)
        for cid in ("RISK", "QUALITY", "RESEND", "EXPIRED", "EVIDENCE"):
            self.prepare(cid)
            self.assertIsNone(self.read(cid)["refund_summary"]["refund_yuan"])

    def test_list_and_detail_show_the_same_amount(self):
        from app.business import dispatch
        self.prepare("NORMAL")
        rows = dispatch({"operation": "list"})
        row = next(row for row in rows if row["case_id"] == "NORMAL")
        self.assertEqual(row["refund_summary"], self.read("NORMAL")["refund_summary"])

if __name__ == "__main__":
    unittest.main()
