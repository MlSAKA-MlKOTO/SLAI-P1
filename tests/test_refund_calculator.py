"""V3 policy examples, invalid snapshots, history and JSON CLI contract."""

import copy
import itertools
import json
from pathlib import Path
import subprocess
import sys
import unittest

from shopshield.refund_calculator import INPUT_SCHEMA, TOOL_SCHEMA, calculate_refund_v3

ROOT = Path(__file__).resolve().parents[1]


def snapshot(prices, promotion=True, quantities=None):
    quantities = quantities or [1] * len(prices)
    gross = sum(p * q for p, q in zip(prices, quantities))
    return {
        "rules_version": "3.0", "currency": "CNY",
        "settlement_type": "STANDARD_NO_REASON", "has_pending_processing": False,
        "goods_paid_fen": gross - (3000 if promotion and gross >= 30000 else 0),
        "goods_refunded_fen": 0,
        "promotion": {"threshold_fen": 30000, "discount_fen": 3000} if promotion else None,
        "items": [{"order_item_id": str(i), "unit_price_fen": p,
                   "quantity": q, "processed_quantity": 0}
                  for i, (p, q) in enumerate(zip(prices, quantities))],
        "return_items": [{"order_item_id": "0", "quantity": 1}],
    }


def request(data, indices):
    data["return_items"] = [{"order_item_id": str(i), "quantity": 1} for i in indices]
    return calculate_refund_v3(**data)


def complete(data, indices, result):
    """Simulate caller updates AFTER successful payment or confirmed zero return."""
    for i in indices:
        data["items"][i]["processed_quantity"] += 1
    data["goods_refunded_fen"] += result["refund_fen"]


class CalculatorTests(unittest.TestCase):
    def test_policy_examples(self):
        cases = [
            ([8000, 2000], False, [1], 2000),
            ([30000, 5000], True, [1], 5000),
            ([20000, 12000], True, [1], 9000),
            ([29000, 3000], True, [1], 0),
            ([29000, 2000], True, [1], 0),
            ([10000, 8000], True, [1], 8000),
        ]
        for prices, promotion, indices, expected in cases:
            with self.subTest(prices=prices):
                result = request(snapshot(prices, promotion), indices)
                self.assertEqual(result["status"], "calculated")
                self.assertEqual(result["refund_fen"], expected)

    def test_raw_negative_and_no_payment(self):
        result = request(snapshot([29000, 2000]), [1])
        self.assertEqual(result["raw_difference_fen"], -1000)
        self.assertEqual(result["refund_fen"], 0)
        self.assertTrue(result["requires_zero_refund_confirmation"])
        self.assertFalse(result["payment_required"])

    def test_zero_then_continue(self):
        data = snapshot([19000, 10000, 2000])
        for i, expected in [(2, 0), (1, 9000), (0, 19000)]:
            result = request(data, [i])
            self.assertEqual(result["status"], "calculated")
            self.assertEqual(result["refund_fen"], expected)
            complete(data, [i], result)
        self.assertEqual(data["goods_refunded_fen"], 28000)

    def test_order_dependence_is_intentional(self):
        data = snapshot([29000, 2000, 10000])
        combined = request(copy.deepcopy(data), [1, 2])
        self.assertEqual(combined["refund_fen"], 9000)
        first = request(data, [2])
        self.assertEqual(first["refund_fen"], 10000)
        complete(data, [2], first)
        second = request(data, [1])
        self.assertEqual(second["refund_fen"], 0)
        complete(data, [1], second)
        final = request(data, [0])
        self.assertEqual(final["refund_fen"], 28000)

    def test_successive_partial(self):
        data = snapshot([20000, 12000, 8000])
        for i, expected in [(2, 8000), (1, 9000), (0, 20000)]:
            result = request(data, [i])
            self.assertEqual(result["refund_fen"], expected)
            complete(data, [i], result)

    def test_multiple_units_and_fen(self):
        data = snapshot([10000, 6000], quantities=[3, 1])
        self.assertEqual(request(data, [0])["refund_fen"], 7000)
        data = snapshot([1001, 999], promotion=False)
        self.assertEqual(request(data, [1])["refund_fen"], 999)

    def test_many_return_orders_never_over_refund_and_finish_at_paid(self):
        cases = [[20000, 12000, 8000], [29000, 3000], [29000, 2000],
                 [19000, 10000, 2000], [29000, 2000, 10000],
                 [10000, 10000, 10000, 6000], [30000, 5000], [10000, 8000]]
        for prices in cases:
            for order in itertools.permutations(range(len(prices))):
                with self.subTest(prices=prices, order=order):
                    data = snapshot(prices)
                    for i in order:
                        result = request(data, [i])
                        self.assertEqual(result["status"], "calculated")
                        self.assertGreaterEqual(result["refund_fen"], 0)
                        self.assertLessEqual(result["refund_fen"],
                                             data["goods_paid_fen"] - data["goods_refunded_fen"])
                        complete(data, [i], result)
                    self.assertEqual(data["goods_refunded_fen"], data["goods_paid_fen"])

    def test_schema_rejects_invalid_types_and_missing_or_unknown_fields(self):
        for field, value in [("goods_paid_fen", 1.5), ("goods_paid_fen", True),
                             ("goods_paid_fen", "20000"), ("goods_refunded_fen", -1),
                             ("currency", "USD"), ("rules_version", "2.0"),
                             ("has_pending_processing", 0), ("items", []),
                             ("return_items", []), ("promotion", {})]:
            with self.subTest(field=field, value=value):
                data = snapshot([20000])
                data[field] = value
                self.assertEqual(calculate_refund_v3(**data)["code"], "INVALID_INPUT")
        data = snapshot([20000])
        del data["has_pending_processing"]
        self.assertEqual(calculate_refund_v3(**data)["code"], "INVALID_INPUT")
        data = snapshot([20000]); data["extra"] = 1
        self.assertEqual(calculate_refund_v3(**data)["code"], "INVALID_INPUT")
        data = snapshot([20000]); data["items"][0]["order_item_id"] = " "
        self.assertEqual(calculate_refund_v3(**data)["code"], "INVALID_INPUT")

    def test_invalid_promotion_and_payment(self):
        data = snapshot([20000]); data["promotion"]["discount_fen"] = 30000
        self.assertEqual(calculate_refund_v3(**data)["code"], "INVALID_PROMOTION")
        data = snapshot([20000]); data["goods_paid_fen"] += 1
        self.assertEqual(calculate_refund_v3(**data)["code"], "PAYMENT_MISMATCH")

    def test_duplicate_unknown_and_excess_quantities(self):
        cases = []
        data = snapshot([20000]); data["items"].append(copy.deepcopy(data["items"][0]))
        cases.append((data, "DUPLICATE_ITEM"))
        data = snapshot([20000]); data["return_items"] *= 2
        cases.append((data, "DUPLICATE_RETURN_ITEM"))
        data = snapshot([20000]); data["return_items"][0]["order_item_id"] = "missing"
        cases.append((data, "UNKNOWN_ITEM"))
        data = snapshot([20000]); data["return_items"][0]["quantity"] = 2
        cases.append((data, "QUANTITY_EXCEEDED"))
        data = snapshot([20000]); data["items"][0]["processed_quantity"] = 2
        cases.append((data, "QUANTITY_EXCEEDED"))
        for data, code in cases:
            self.assertEqual(calculate_refund_v3(**data)["code"], code)

    def test_completed_zero_return_cannot_be_returned_again(self):
        data = snapshot([19000, 10000, 2000])
        result = request(data, [2]); complete(data, [2], result)
        self.assertEqual(request(data, [2])["code"], "QUANTITY_EXCEEDED")

    def test_history_mismatch(self):
        data = snapshot([20000, 12000]); data["goods_refunded_fen"] = 1
        self.assertEqual(calculate_refund_v3(**data)["code"], "HISTORY_MISMATCH")
        data = snapshot([20000, 12000]); data["items"][1]["processed_quantity"] = 1
        self.assertEqual(calculate_refund_v3(**data)["code"], "HISTORY_MISMATCH")
        data = snapshot([20000]); data["goods_refunded_fen"] = 20001
        self.assertEqual(calculate_refund_v3(**data)["code"], "HISTORY_MISMATCH")

    def test_pending_and_non_standard_have_no_calculated_amount(self):
        data = snapshot([20000]); data["has_pending_processing"] = True
        result = calculate_refund_v3(**data)
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("refund_fen", result)
        for kind in ["MERCHANT_RESPONSIBILITY", "MIXED", "ADJUSTED"]:
            data = snapshot([20000]); data["settlement_type"] = kind
            result = calculate_refund_v3(**data)
            self.assertEqual(result["status"], "needs_review")
            self.assertNotIn("refund_fen", result)

    def test_input_not_mutated_and_repeated_calculations_identical(self):
        data = snapshot([29000, 2000]); before = copy.deepcopy(data)
        first = calculate_refund_v3(**data)
        self.assertEqual(data, before)
        self.assertEqual(first, calculate_refund_v3(**data))


class CliTests(unittest.TestCase):
    def cli(self, text="", *args):
        process = subprocess.run([sys.executable, "-B", "-m", "shopshield.refund_calculator", *args],
                                 input=text, text=True, capture_output=True, cwd=ROOT)
        return process, json.loads(process.stdout)

    def test_example_stdin(self):
        process, result = self.cli((ROOT / "docs/examples/refund_v3.json").read_text())
        self.assertEqual(process.returncode, 0)
        self.assertEqual(process.stderr, "")
        self.assertEqual(result["raw_difference_fen"], -1000)
        self.assertEqual(result["refund_fen"], 0)

    def test_invalid_json_and_duplicate_keys(self):
        for raw in ["", "{", "[]", '{"x":1,"x":2}', '{"x":{"a":1,"a":2}}']:
            with self.subTest(raw=raw):
                process, result = self.cli(raw)
                self.assertEqual(process.returncode, 2)
                self.assertEqual(result["code"], "INVALID_JSON")
                self.assertEqual(process.stderr, "")

    def test_schema_output(self):
        process, result = self.cli("", "--schema")
        self.assertEqual(process.returncode, 0)
        self.assertEqual(result, TOOL_SCHEMA)
        self.assertEqual(result["parameters"], INPUT_SCHEMA)

    def test_domain_error_and_blocked_exit_code(self):
        for data in [{}, {**snapshot([20000]), "has_pending_processing": True}]:
            process, result = self.cli(json.dumps(data))
            self.assertEqual(process.returncode, 2)
            self.assertNotIn("refund_fen", result)


if __name__ == "__main__":
    unittest.main()
