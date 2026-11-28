"""Read-only V3 refund calculator. Standard library only; amounts are integer fen."""

import argparse
import json
import sys
from typing import Any

RULE_VERSION = "3.0"


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def _integer(minimum: int = 0) -> dict:
    return {"type": "integer", "minimum": minimum}


_ID = {"type": "string", "minLength": 1}
INPUT_SCHEMA = _object({
    "rules_version": {"type": "string", "enum": [RULE_VERSION]},
    "currency": {"type": "string", "enum": ["CNY"]},
    "settlement_type": {"type": "string", "enum": [
        "STANDARD_NO_REASON", "MERCHANT_RESPONSIBILITY", "MIXED", "ADJUSTED"]},
    "has_pending_processing": {"type": "boolean"},
    "goods_paid_fen": _integer(),
    "goods_refunded_fen": _integer(),
    "promotion": {"anyOf": [{"type": "null"}, _object({
        "threshold_fen": _integer(1), "discount_fen": _integer(1)})]},
    "items": {"type": "array", "minItems": 1, "items": _object({
        "order_item_id": _ID, "unit_price_fen": _integer(),
        "quantity": _integer(1), "processed_quantity": _integer()})},
    "return_items": {"type": "array", "minItems": 1, "items": _object({
        "order_item_id": _ID, "quantity": _integer(1)})},
})
INPUT_SCHEMA["properties"]["has_pending_processing"]["description"] = (
    "Whether any earlier return, inspection or refund on this order is unfinished; "
    "exclude the current request.")
INPUT_SCHEMA["properties"]["items"]["items"]["properties"]["processed_quantity"]["description"] = (
    "Completed return/refund quantity, including completed zero-yuan returns.")

# Framework-neutral tool declaration. Pass parameters to your agent's tool registry.
TOOL_SCHEMA = {
    "name": "calculate_refund_v3",
    "description": "按家居日用品 V3 规则计算无理由退货金额（整数分）；只读，不批准或执行退款。",
    "parameters": INPUT_SCHEMA,
}


class InputError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _validate(value: Any, schema: dict, path: str = "input") -> None:
    """Validate exactly the schema subset used above, without third-party imports."""
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            try:
                _validate(value, option, path)
                return
            except InputError:
                pass
        raise InputError("INVALID_INPUT", f"{path}: 不符合允许的结构")
    kind = schema["type"]
    valid = {
        "object": type(value) is dict, "array": type(value) is list,
        "integer": type(value) is int, "boolean": type(value) is bool,
        "string": type(value) is str, "null": value is None,
    }[kind]
    if not valid:
        raise InputError("INVALID_INPUT", f"{path}: 必须为 {kind}")
    if "enum" in schema and value not in schema["enum"]:
        raise InputError("INVALID_INPUT", f"{path}: 不在允许值中")
    if kind == "object":
        missing = set(schema["required"]) - value.keys()
        extra = value.keys() - schema["properties"].keys()
        if missing or extra:
            raise InputError("INVALID_INPUT", f"{path}: 缺少字段 {sorted(missing)}；未知字段 {sorted(extra)}")
        for key, child in schema["properties"].items():
            _validate(value[key], child, f"{path}.{key}")
    elif kind == "array":
        if len(value) < schema.get("minItems", 0):
            raise InputError("INVALID_INPUT", f"{path}: 数组不能为空")
        for index, item in enumerate(value):
            _validate(item, schema["items"], f"{path}[{index}]")
    elif kind == "integer" and value < schema.get("minimum", 0):
        raise InputError("INVALID_INPUT", f"{path}: 数值低于下限")
    elif kind == "string" and len(value.strip()) < schema.get("minLength", 0):
        raise InputError("INVALID_INPUT", f"{path}: 字符串不能为空")


def _result(status: str, **fields: Any) -> dict:
    return {"status": status, "rules_version": RULE_VERSION, **fields}


def _calculate(snapshot: dict) -> dict:
    _validate(snapshot, INPUT_SCHEMA)
    if snapshot["settlement_type"] != "STANDARD_NO_REASON":
        return _result("needs_review", code="NON_STANDARD_SETTLEMENT",
                       message="商家责任、混合原因或额外调整按 R-036 人工结算。", rule_ids=["R-036"])
    if snapshot["has_pending_processing"]:
        return _result("blocked", code="PENDING_PROCESSING",
                       message="先确认上一笔退货或退款结果，再计算本次金额。", rule_ids=["R-032", "R-042"])

    lines = {}
    gross = processed_gross = 0
    for line in snapshot["items"]:
        key = line["order_item_id"]
        if key in lines:
            raise InputError("DUPLICATE_ITEM", "订单明细 ID 重复")
        if line["processed_quantity"] > line["quantity"]:
            raise InputError("QUANTITY_EXCEEDED", "历史已处理数量超过购买数量")
        lines[key] = line
        gross += line["unit_price_fen"] * line["quantity"]
        processed_gross += line["unit_price_fen"] * line["processed_quantity"]

    promotion = snapshot["promotion"]
    original_discount = 0
    if promotion:
        threshold, discount = promotion["threshold_fen"], promotion["discount_fen"]
        if discount >= threshold:
            raise InputError("INVALID_PROMOTION", "满减参数必须满足门槛 > 优惠 > 0")
        if gross >= threshold:
            original_discount = discount
    paid, refunded = snapshot["goods_paid_fen"], snapshot["goods_refunded_fen"]
    if paid != gross - original_discount:
        raise InputError("PAYMENT_MISMATCH", "原实付与商品金额、原优惠不一致")
    if refunded > paid or refunded > processed_gross:
        raise InputError("HISTORY_MISMATCH", "历史退款超过原实付或已处理商品金额")

    def effective_discount(amount: int) -> int:
        return original_discount if promotion and amount >= promotion["threshold_fen"] else 0

    before_gross = gross - processed_gross
    before_due = before_gross - effective_discount(before_gross)
    # Zero-floor settlements can leave historical refunds ABOVE the ideal target.
    # They cannot leave refunds below that target once all prior processing is done.
    if refunded < max(0, paid - before_due):
        raise InputError("HISTORY_MISMATCH", "历史已处理数量与累计成功退款不一致")

    seen = set()
    return_gross = 0
    for request in snapshot["return_items"]:
        key = request["order_item_id"]
        if key in seen:
            raise InputError("DUPLICATE_RETURN_ITEM", "本次退货明细 ID 重复，请合并数量")
        seen.add(key)
        if key not in lines:
            raise InputError("UNKNOWN_ITEM", "退货明细不属于该订单")
        line = lines[key]
        if request["quantity"] > line["quantity"] - line["processed_quantity"]:
            raise InputError("QUANTITY_EXCEEDED", "本次退货数量超过剩余可处理数量")
        return_gross += line["unit_price_fen"] * request["quantity"]

    retained = before_gross - return_gross
    discount_after = effective_discount(retained)
    due = retained - discount_after
    remaining = paid - refunded
    raw = remaining - due
    refund = max(0, raw)
    if refund > remaining:
        raise InputError("REFUND_EXCEEDED", "本次退款超过剩余实付")
    return _result(
        "calculated", currency="CNY", original_goods_fen=gross,
        original_discount_fen=original_discount, goods_paid_fen=paid,
        goods_refunded_fen=refunded, remaining_paid_fen=remaining,
        return_goods_fen=return_gross, retained_goods_fen=retained,
        discount_before_fen=effective_discount(before_gross),
        effective_discount_fen=discount_after, remaining_due_fen=due,
        raw_difference_fen=raw, refund_fen=refund,
        requires_zero_refund_confirmation=(refund == 0),
        payment_required=(refund > 0),
        rule_ids=["R-030", "R-031", "R-032", "R-033", "R-034"],
    )


def calculate_refund_v3(**snapshot: Any) -> dict:
    """Accept tool arguments; return calculated/error/blocked/needs_review JSON data.

    The caller supplies a trusted, consistent order snapshot and validates eligibility.
    This function never changes quantities, touches a database or executes a payment.
    """
    try:
        return _calculate(snapshot)
    except InputError as exc:
        return _result("error", code=exc.code, message=str(exc))


def _unique_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 字段：{key}")
        result[key] = value
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", action="store_true", help="Print the tool declaration")
    args = parser.parse_args()
    if args.schema:
        result = TOOL_SCHEMA
    else:
        try:
            payload = json.load(sys.stdin, object_pairs_hook=_unique_keys)
            if type(payload) is not dict:
                raise ValueError("输入必须为 JSON 对象")
            result = calculate_refund_v3(**payload)
        except (ValueError, TypeError) as exc:
            result = _result("error", code="INVALID_JSON", message=str(exc))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0 if result.get("status") in (None, "calculated") else 2


if __name__ == "__main__":
    sys.exit(main())
