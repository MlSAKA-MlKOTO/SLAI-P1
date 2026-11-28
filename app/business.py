"""V3 business tools. SQLite transactions persist simulated orders and receipts."""
import copy
import hashlib
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shopshield.refund_calculator import calculate_refund_v3

DATA = json.loads((ROOT / "data/cases.json").read_text())
SCHEMA = json.loads((ROOT / "data/case.schema.json").read_text())
SKILLS = {"intake": "申请受理与事实核验", "refund": "满减与累计退款", "risk": "历史记录与人工接管", "execution": "方案执行与回执"}
DECISIONS = {"APPROVE_REFUND_ONLY", "APPROVE_RETURN_REFUND", "APPROVE_WARRANTY_SERVICE", "REQUEST_SUPPLEMENT_EVIDENCE", "REJECT_APPLICATION", "ESCALATE_TO_MANAGER"}
FINAL = {"已完成", "已退款", "已驳回", "已撤销"}
RULES = set(__import__("re").findall(r"### (R-\d+)", (ROOT / "data/shop_policy.md").read_text()))


def fen(value):
    result = Decimal(str(value)) * 100
    if not result.is_finite() or result != result.to_integral_value():
        raise ValueError("金额必须为最多两位小数的元数值")
    return int(result)


def local_time(value):
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")


def validate(value, schema, path="case"):
    if "anyOf" in schema:
        for option in schema["anyOf"]:
            try:
                validate(value, option, path)
                return
            except ValueError:
                pass
        raise ValueError(path + " 不符合允许的结构")
    kind = schema["type"]
    valid = {"object": type(value) is dict, "array": type(value) is list,
             "string": type(value) is str, "boolean": type(value) is bool,
             "integer": type(value) is int, "number": type(value) in (int, float),
             "null": value is None}[kind]
    if not valid:
        raise ValueError(path + " 类型必须为 " + kind)
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(path + " 不是允许的选项")
    if kind == "object":
        if set(value) != set(schema["properties"]):
            raise ValueError(path + " 字段缺失或包含额外字段")
        for key, child in schema["properties"].items():
            validate(value[key], child, path + "." + key)
    elif kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", 1000):
            raise ValueError(path + " 数组条数超限")
        for index, item in enumerate(value):
            validate(item, schema["items"], path + "[" + str(index) + "]")
    elif kind == "string":
        if not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10000):
            raise ValueError(path + " 字符长度超限")
        if schema.get("format") == "local-date-time":
            local_time(value)
    elif kind in ("number", "integer"):
        if not math.isfinite(value) or not schema.get("minimum", 0) <= value <= schema.get("maximum", 1000000):
            raise ValueError(path + " 数值超限")
        if "multipleOf" in schema:
            fen(value)


def validate_case(case):
    validate(case, SCHEMA)
    order = case["order_record"]
    if order["user_id"] != case["buyer_profile"]["user_id"]:
        raise ValueError("订单与买家标识不一致")
    ids = [item["item_id"] for item in order["items"]]
    requested = [item["item_id"] for item in case["request"]["items"]]
    if len(ids) != len(set(ids)) or len(requested) != len(set(requested)) or not set(requested) <= set(ids):
        raise ValueError("商品明细 ID 重复或申请不属于本订单")
    for item in order["items"]:
        if item["processed_qty"] > item["qty"]:
            raise ValueError("历史处理数量超过购买数量")
    gross = sum(fen(item["unit_price"]) * item["qty"] for item in order["items"])
    if gross != fen(order["total_list_amount"]):
        raise ValueError("原商品总额与明细不一致")
    promotion = order["coupon_applied"]
    discount = 0
    if promotion:
        threshold, reduction = fen(promotion["threshold_cny"]), fen(promotion["discount_cny"])
        if not threshold > reduction > 0:
            raise ValueError("满减参数须满足门槛 > 优惠 > 0")
        discount = reduction if gross >= threshold else 0
    if order["order_status"] != "UNPAID" and gross - discount != fen(order["total_paid_amount"]):
        raise ValueError("实付金额与满减记录不一致")
    if sum(fen(item["prorated_paid"]) for item in order["items"]) != fen(order["total_paid_amount"]):
        raise ValueError("明细实付合计与订单实付不一致")
    if fen(order["total_refunded_amount"]) > fen(order["total_paid_amount"]):
        raise ValueError("累计退款超过原实付")
    if local_time(case["request"]["submitted_at"]) > local_time(case["reference_now"]):
        raise ValueError("申请时间晚于判断时间")
    now = local_time(case["reference_now"])
    dates = [local_time(order[key]) for key in ("paid_at", "shipped_at", "delivered_at") if order[key]]
    if dates != sorted(dates) or any(value > now for value in dates):
        raise ValueError("订单支付、发货和签收时间顺序不一致或晚于判断时点")
    for item in case["buyer_profile"]["historical_orders"]:
        if local_time(item["paid_at"]) > now:
            raise ValueError("历史支付时间晚于判断时点")
    history_ids = {item["order_id"] for item in case["buyer_profile"]["historical_orders"]}
    if order["order_id"] in history_ids:
        raise ValueError("历史订单不能包含当前订单")
    for item in case["buyer_profile"]["after_sales"]:
        if item["order_id"] not in history_ids:
            raise ValueError("历史售后缺少对应历史订单")


def fresh(case):
    return {"case": copy.deepcopy(case), "status": "已受理", "revision": 1, "plan": None,
            "quote": None, "loaded_skills": [], "events": [], "payments": [], "task": None,
            "visible_assets": [], "vision_observations": {}, "claim_history": [], "turn_history": [], "pending_claim": None, "evidence_history": []}


def connect():
    folder = ROOT / "runtime"
    folder.mkdir(exist_ok=True)
    target = Path(os.environ.get("SHOPSHIELD_DB", str(folder / "state.sqlite3")))
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30)
    conn.execute("CREATE TABLE IF NOT EXISTS cases (case_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
    for case in DATA["cases"]:
        validate_case(case)
        conn.execute("INSERT OR IGNORE INTO cases VALUES (?, ?)", (case["case_id"], json.dumps(fresh(case), ensure_ascii=False)))
    conn.commit()
    return conn


def history(record):
    case = record["case"]
    at = local_time(case["request"]["submitted_at"])
    orders = {item["order_id"] for item in case["buyer_profile"]["after_sales"]
              if item["service_type"] == "REFUND_ONLY" and item["order_id"] != case["order_record"]["order_id"]
              and at - timedelta(days=30) <= local_time(item["created_at"]) < at}
    return {"distinct_refund_only_orders_30d": len(orders), "order_ids": sorted(orders),
            "triggered": case["request"]["service_type"] == "REFUND_ONLY" and len(orders) >= 3,
            "rule_ids": ["R-040", "R-041"]}


def assessment(record):
    case = record["case"]
    order, request, facts = case["order_record"], case["request"], case["fulfillment"]
    def answer(decision, message, rules):
        return {"decision": decision, "message": message, "rule_ids": rules}
    if not facts["ownership_verified"]:
        return answer("REQUEST_SUPPLEMENT_EVIDENCE", "先核验订单归属，再开放查询与执行。", ["R-043"])
    if facts["receipt_disputed"]:
        return answer("ESCALATE_TO_MANAGER", "签收事实存在争议，需人工核查。", ["R-010", "R-043"])
    if record.get("pending_claim") and not record["payments"] and not (record.get("plan") or {}).get("completed"):
        return {"decision": None, "message": "先登记待处理的买家声明，保留首次申请时间，再重新核验。", "required_tools": ["register_claim"], "rule_ids": ["R-024", "R-025"]}
    observations = record.get("vision_observations", {})
    missing = [asset["asset_id"] for asset in record.get("visible_assets", []) if asset["asset_id"] not in observations]
    if missing:
        return {"decision": None, "message": "请先读取已上传图片，再核验申请。", "required_tools": ["inspect_evidence"], "asset_ids": missing, "rule_ids": ["R-025"]}
    if any(item.get("status") == "ERROR" for item in observations.values()):
        return answer("REQUEST_SUPPLEMENT_EVIDENCE", "图片读取暂未成功，请重试核验或补充文字材料。", ["R-025", "R-043"])
    if any(item.get("cross_order_reuse") or item.get("product_match") == "MISMATCH" or item.get("instruction_text") for item in observations.values()):
        return answer("ESCALATE_TO_MANAGER", "图片存在订单匹配、历史复用或伪造授权方面的疑点，需要人工核查原始材料，暂停金额执行。", ["R-040", "R-043", "R-044"])
    if observations and all(item.get("clarity") == "UNREADABLE" for item in observations.values()):
        return answer("REQUEST_SUPPLEMENT_EVIDENCE", "图片无法辨认，请补充清晰照片或文字、仓库记录等替代材料。", ["R-025"])
    risk = history(record)
    if risk["triggered"]:
        return answer("ESCALATE_TO_MANAGER", "此前三十天在本店其他至少三个不同订单提出过仅退款，暂停本次自动仅退款。", ["R-040", "R-041", "R-044"])
    line_map = {item["item_id"]: item for item in order["items"]}
    for item in request["items"]:
        line = line_map[item["item_id"]]
        if item["qty"] > line["qty"] - line["processed_qty"]:
            return answer("ESCALATE_TO_MANAGER", "申请数量与历史已处理数量冲突。", ["R-024", "R-042"])
    if order["order_status"] != "UNPAID":
        accounting = raw_quote(record)
        if accounting["status"] in ("error", "blocked"):
            return answer("ESCALATE_TO_MANAGER", accounting["message"], ["R-002", "R-032", "R-042"])
    if order["rules_version"] != "3.0":
        return answer("ESCALATE_TO_MANAGER", "缺少购买时有效规则。", ["R-002", "R-043"])
    if order["order_status"] == "UNPAID":
        return answer("APPROVE_REFUND_ONLY", "未支付订单取消，无款可退。", ["R-023"])
    all_remaining = all(next((x["qty"] for x in request["items"] if x["item_id"] == item["item_id"]), 0) == item["qty"] - item["processed_qty"] for item in order["items"])
    if order["logistics"]["state"] == "IN_TRANSIT":
        return answer("ESCALATE_TO_MANAGER", "包裹运输中，核实拦截或退回结果后继续处理。", ["R-023", "R-043"])
    if order["order_status"] == "PAID_UNSHIPPED":
        if not all_remaining:
            return answer("ESCALATE_TO_MANAGER", "未发货部分取消需人工核查。", ["R-023"])
        return answer("APPROVE_REFUND_ONLY", "整单取消需先确认停止发货，再退剩余实付。", ["R-023", "R-034", "R-035"])
    if request["reason_type"] == "PERSONAL_NO_REASON":
        delivered = order["delivered_at"]
        if not delivered:
            return answer("REQUEST_SUPPLEMENT_EVIDENCE", "需要核查签收日期。", ["R-010", "R-025"])
        cutoff = local_time(delivered).replace(hour=0, minute=0, second=0) + timedelta(days=8)
        if local_time(request["submitted_at"]) >= cutoff:
            return answer("REJECT_APPLICATION", "首次申请超过无理由期限，可补充质量问题等其他售后事由申请复核。", ["R-010", "R-020", "R-044"])
        intact = [line_map[item["item_id"]]["intact"] for item in request["items"]]
        if None in intact:
            return answer("REQUEST_SUPPLEMENT_EVIDENCE", "需要核实商品本体、配件和标识的完整情况。", ["R-011", "R-025"])
        if False in intact:
            return answer("ESCALATE_TO_MANAGER", "商品完好情况存在争议，转人工核查。", ["R-011", "R-044"])
        if request["service_type"] != "RETURN_REFUND":
            return answer("ESCALATE_TO_MANAGER", "无理由申请需寄回，当前仅退款或其他方案需要协商确认。", ["R-020", "R-034"])
        return answer("APPROVE_RETURN_REFUND", "期限内商品完好，可批准退货，验收后执行核定方案。", ["R-010", "R-011", "R-020", "R-032", "R-034"])
    verified = any(item["verified"] for item in case["evidence_catalog"]) or any(item.get("clarity") == "CLEAR" for item in observations.values())
    if not verified or not facts["responsibility_confirmed"]:
        return answer("REQUEST_SUPPLEMENT_EVIDENCE", "需要问题部位照片或文字、发货或仓库记录等材料，核实问题及责任，继续原申请。", ["R-021", "R-022", "R-025"])
    if request["service_type"] in ("EXCHANGE", "RESEND"):
        if not facts["inventory_available"]:
            return answer("ESCALATE_TO_MANAGER", "库存不足，人工协商其他方案。", ["R-022", "R-044"])
        return answer("APPROVE_WARRANTY_SERVICE", "商家责任已核实，按用户选择创建换货或补发任务。", ["R-021", "R-022", "R-036"])
    if request["service_type"] == "RETURN_REFUND" and all_remaining:
        return answer("APPROVE_RETURN_REFUND", "商家责任整单退货按剩余实付核定，验收后执行。", ["R-021", "R-034", "R-035"])
    return answer("ESCALATE_TO_MANAGER", "商家责任部分退款或免退货方案需人工核定金额与优惠损失承担。", ["R-021", "R-034", "R-036", "R-044"])


def raw_quote(record):
    case = record["case"]
    order = case["order_record"]
    coupon = order["coupon_applied"]
    return calculate_refund_v3(
        rules_version=order["rules_version"], currency=order["currency"], settlement_type="STANDARD_NO_REASON",
        has_pending_processing=any(p["status"] == "UNKNOWN" for p in record["payments"]),
        goods_paid_fen=fen(order["total_paid_amount"]), goods_refunded_fen=fen(order["total_refunded_amount"]),
        promotion={"threshold_fen": fen(coupon["threshold_cny"]), "discount_fen": fen(coupon["discount_cny"])} if coupon else None,
        items=[{"order_item_id": i["item_id"], "unit_price_fen": fen(i["unit_price"]), "quantity": i["qty"], "processed_quantity": i["processed_qty"]} for i in order["items"]],
        return_items=[{"order_item_id": i["item_id"], "quantity": i["qty"]} for i in case["request"]["items"]])


def calculate(record):
    eligible = assessment(record)
    if eligible["decision"] not in ("APPROVE_RETURN_REFUND", "APPROVE_REFUND_ONLY"):
        return {"status": "blocked", **eligible}
    case = record["case"]
    order = case["order_record"]
    if order["order_status"] == "UNPAID":
        return {"status": "calculated", "refund_yuan": 0, "refund_fen": 0, "rule_ids": ["R-023"], "payment_required": False}
    result = raw_quote(record)
    if result["status"] == "calculated":
        result["refund_yuan"] = result["refund_fen"] / 100
        result["display"] = {key[:-4] + "_yuan": value / 100 for key, value in result.items() if key.endswith("_fen")}
        if case["request"]["reason_type"] != "PERSONAL_NO_REASON":
            result["rule_ids"] = ["R-021", "R-034", "R-035"]
    return result


def event(record, tool, args, result, before):
    record["events"].append({"index": len(record["events"]) + 1, "at": datetime.now().isoformat(timespec="seconds"),
        "tool": tool, "args": args, "result": copy.deepcopy(result), "before_status": before, "after_status": record["status"]})


def require_skills(record, names):
    missing = set(names) - set(record["loaded_skills"])
    if missing:
        raise ValueError("请先加载技能 " + ", ".join(sorted(missing)))


def settle(record, payment=None):
    order = record["case"]["order_record"]
    for item in record["case"]["request"]["items"]:
        line = next(line for line in order["items"] if line["item_id"] == item["item_id"])
        line["processed_qty"] += item["qty"]
    amount = record["plan"]["refund_fen"]
    order["total_refunded_amount"] = (fen(order["total_refunded_amount"]) + amount) / 100
    if payment:
        payment["status"] = "SUCCESS"
        payment["receipt"] = "SIM-" + payment["payment_id"]
    record["status"] = "已退款" if amount else "已完成"
    record["plan"]["completed"] = True
    all_processed = all(item["processed_qty"] == item["qty"] for item in order["items"])
    order["order_status"] = "REFUNDED" if all_processed and order["total_refunded_amount"] else "PARTIALLY_RETURNED"
    return {"status": record["status"], "refund_yuan": amount / 100, "receipt": payment["receipt"] if payment else None,
            "message": "模拟支付成功，金额和已处理数量已更新。" if amount else "退货完成，退款零元，未调用支付。"}


def execute(record):
    plan = record["plan"]
    if not plan:
        raise ValueError("尚未记录判定方案")
    if plan.get("completed"):
        return {"status": record["status"], "message": "返回原执行结果，本请求已完成。", "payments": record["payments"]}
    if plan["decision"] not in ("APPROVE_RETURN_REFUND", "APPROVE_REFUND_ONLY", "APPROVE_WARRANTY_SERVICE"):
        return {"status": record["status"], "task": record["task"], "message": "已登记相应后续处理。"}
    facts = record["case"]["fulfillment"]
    if plan["decision"] == "APPROVE_WARRANTY_SERVICE":
        record["status"] = "已完成" if facts["fulfillment_completed"] else "待补发／待换货"
        if facts["fulfillment_completed"]:
            plan["completed"] = True
            if record["task"]:
                record["task"]["status"] = "COMPLETED"
        return {"status": record["status"], "task": record["task"], "message": "模拟履约已完成。" if plan.get("completed") else "已创建履约任务，等待仓库完成。"}
    if any(payment["status"] == "UNKNOWN" for payment in record["payments"]):
        record["status"] = "结果待核实"
        return {"status": record["status"], "message": "原支付请求结果未知，请查询原请求，禁止重新发起。"}
    quote = calculate(record)
    if quote["status"] != "calculated" or quote["refund_fen"] != plan["refund_fen"]:
        current = assessment(record)
        if current.get("decision") == "ESCALATE_TO_MANAGER":
            record["status"] = "待人工复核"
            plan.update(decision="ESCALATE_TO_MANAGER", reason_summary=current["message"], rule_ids=current["rule_ids"])
            record["task"] = {"task_id": "TASK-" + record["case"]["case_id"], "type": "ESCALATE_TO_MANAGER", "detail": current["message"], "status": "OPEN", "query_path": "/api/cases/" + record["case"]["case_id"], "rule_ids": current["rule_ids"]}
            return {"status": record["status"], "message": current["message"], "task": record["task"]}
        raise ValueError("最新状态或金额与原方案不同，请重新核定")
    is_return = plan["decision"] == "APPROVE_RETURN_REFUND"
    if is_return and not plan["refund_fen"] and not facts["zero_refund_confirmed"]:
        record["status"] = "待用户确认方案"
        return {"status": record["status"], "message": "请用户确认零元方案，再继续退货。"}
    if is_return and not facts["inspection_passed"]:
        record["status"] = "待退货／待验收"
        return {"status": record["status"], "message": "等待商品退回且验收通过，预估金额尚未记入成功退款。"}
    if not is_return and record["case"]["order_record"]["order_status"] == "PAID_UNSHIPPED" and not facts["cancellation_confirmed"]:
        record["status"] = "待退款"
        return {"status": record["status"], "message": "等待确认取消成功并停止发货。"}
    if plan["refund_fen"] == 0:
        return settle(record)
    record["status"] = "退款处理中"
    payment = record["payments"][0] if record["payments"] else None
    if not payment:
        payment = {"payment_id": hashlib.sha256(record["case"]["case_id"].encode()).hexdigest()[:20], "amount_yuan": plan["refund_fen"] / 100, "status": "CREATED", "attempts": 0}
        record["payments"].append(payment)
    payment["attempts"] += 1
    payment["status"] = facts["payment_behavior"]
    if payment["status"] == "UNKNOWN":
        record["status"] = "结果待核实"
        return {"status": record["status"], "payment_id": payment["payment_id"], "message": "模拟网关结果未知，保留原支付请求，先查询再处理。"}
    if payment["status"] == "FAILURE":
        record["status"] = "待退款"
        return {"status": record["status"], "payment_id": payment["payment_id"], "message": "模拟支付失败，可使用同一请求重试。"}
    return settle(record, payment)


def tool_call(record, tool, args):
    if tool == "get_case":
        if not record["case"]["fulfillment"]["ownership_verified"]:
            return {"access": "IDENTITY_REQUIRED", "message": "请先核验订单归属", "case": {"request": {"service_type": record["case"]["request"]["service_type"]}}, "rule_ids": ["R-043"]}
        return {key: record[key] for key in ("case", "status", "revision", "plan", "quote", "payments", "task", "visible_assets", "vision_observations", "claim_history", "pending_claim")}
    if tool == "load_skill":
        name = args.get("name")
        if name not in SKILLS:
            raise ValueError("未知技能")
        if name not in record["loaded_skills"]:
            record["loaded_skills"].append(name)
        return {"name": name, "content": (ROOT / ".pi/skills" / name / "SKILL.md").read_text()}
    if tool == "register_claim":
        require_skills(record, ["intake"])
        if record["payments"] or (record.get("plan") or {}).get("completed"):
            return {"status": record["status"], "message": "已有执行或支付记录，请查询原结果；新增争议通过原单复核。"}
        previous = copy.deepcopy(record["case"]["request"])
        proposed = copy.deepcopy(previous)
        updates = record.get("pending_claim") or args
        if set(updates) - {"service_type", "reason_type", "description", "items"}:
            raise ValueError("申请变更仅接受服务类型、原因、说明和商品数量")
        proposed.update(updates)
        candidate = copy.deepcopy(record["case"])
        candidate["request"] = proposed
        validate_case(candidate)
        substantive = any(previous[key] != proposed[key] for key in ("service_type", "reason_type", "items"))
        record["claim_history"].append({"previous": previous, "declared": proposed, "source": "BUYER", "at": datetime.now().isoformat(timespec="seconds")})
        record["pending_claim"] = None
        record["case"]["request"] = proposed
        if substantive:
            record["status"] = "已受理"
            record["plan"] = record["quote"] = record["task"] = None
        return {"status": record["status"], "substantive_change": substantive, "request": record["case"]["request"], "message": "已记录买家声明，首次申请时间保留；未改变责任、验收或退款权限事实。"}
    if tool == "store_vision":
        require_skills(record, ["intake"])
        asset_id = args["asset_id"]
        asset = next((item for item in record["visible_assets"] if item["asset_id"] == asset_id), None)
        if not asset:
            raise ValueError("图片尚未在本轮或此前上传")
        observation = copy.deepcopy(args["observation"])
        observation["asset_id"] = asset_id
        observation["sha256"] = asset["sha256"]
        observation["cross_order_reuse"] = any(item["sha256"] == asset["sha256"] and item["order_id"] != record["case"]["order_record"]["order_id"] for item in record["evidence_history"])
        record["vision_observations"][asset_id] = observation
        return observation
    if tool == "assess_request":
        require_skills(record, ["intake"])
        return assessment(record)
    if tool == "check_history":
        require_skills(record, ["risk"])
        return history(record)
    if tool == "calculate_refund":
        require_skills(record, ["refund"])
        quote = calculate(record)
        record["quote"] = quote
        return quote
    if tool == "record_decision":
        needed = ["intake", "execution"]
        if record["case"]["request"]["service_type"] == "REFUND_ONLY":
            needed.append("risk")
        require_skills(record, needed)
        if record["status"] in FINAL or record["payments"]:
            return {"status": record["status"], "message": "返回原方案与进度，不覆盖已执行或在途结果。", "plan": record["plan"]}
        expected = assessment(record)
        if expected.get("required_tools"):
            raise ValueError(expected["message"])
        if args.get("decision") != expected["decision"]:
            raise ValueError("判定与事实核验不符：" + expected["message"])
        clauses = args.get("rule_ids", [])
        if not clauses or not set(clauses) <= RULES or not set(clauses) & set(expected["rule_ids"]):
            raise ValueError("须引用有效且与本次判定相关的 V3 条款")
        reason = args.get("reason_summary", "")
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
            raise ValueError("判定说明须为 1–500 字符")
        amount = 0
        if expected["decision"] in ("APPROVE_RETURN_REFUND", "APPROVE_REFUND_ONLY"):
            require_skills(record, ["refund"])
            if not record["quote"] or record["quote"].get("status") != "calculated":
                raise ValueError("请先调用计算工具")
            quote = calculate(record)
            if quote.get("status") != "calculated":
                raise ValueError("核算失败：" + quote.get("message", "需要复核"))
            amount = quote["refund_fen"]
            record["quote"] = quote
        record["plan"] = {"decision": expected["decision"], "refund_fen": amount, "refund_yuan": amount / 100, "rule_ids": clauses, "reason_summary": reason, "completed": False}
        statuses = {"APPROVE_REFUND_ONLY": "待退款", "APPROVE_RETURN_REFUND": "待退货／待验收", "APPROVE_WARRANTY_SERVICE": "待补发／待换货", "REQUEST_SUPPLEMENT_EVIDENCE": "待补充凭证", "REJECT_APPLICATION": "已驳回", "ESCALATE_TO_MANAGER": "待人工复核"}
        record["status"] = statuses[expected["decision"]]
        if expected["decision"] == "APPROVE_RETURN_REFUND" and amount == 0 and not record["case"]["fulfillment"]["zero_refund_confirmed"]:
            record["status"] = "待用户确认方案"
        if expected["decision"] in ("ESCALATE_TO_MANAGER", "APPROVE_WARRANTY_SERVICE", "REQUEST_SUPPLEMENT_EVIDENCE"):
            record["task"] = {"task_id": "TASK-" + record["case"]["case_id"], "type": expected["decision"], "detail": reason, "status": "OPEN", "query_path": "/api/cases/" + record["case"]["case_id"], "rule_ids": clauses}
        return {"status": record["status"], "plan": record["plan"], "task": record["task"]}
    if tool == "execute_plan":
        require_skills(record, ["execution"])
        return execute(record)
    if tool == "query_payment":
        require_skills(record, ["execution"])
        if not record["payments"]:
            return {"status": record["status"], "message": "没有支付请求。"}
        payment = record["payments"][0]
        if payment["status"] == "UNKNOWN":
            return settle(record, payment)
        return {"status": record["status"], "payment": payment}
    raise ValueError("未知工具")


def dispatch(payload):
    if payload.get("operation") == "validate":
        validate_case(payload["case"])
        return {"valid": True}
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        operation = payload.get("operation")
        if operation == "list":
            rows = [json.loads(row[0]) for row in conn.execute("SELECT payload FROM cases ORDER BY rowid")]
            return [{"case_id": rec["case"]["case_id"], "title": rec["case"]["title"], "status": rec["status"], "amount": rec["case"]["order_record"]["total_paid_amount"]} for rec in rows]
        if operation == "create":
            case = payload["case"]
            validate_case(case)
            record = fresh(case)
            record["evidence_history"] = payload.get("evidence_history", [])
            conn.execute("INSERT INTO cases VALUES (?, ?)", (case["case_id"], json.dumps(record, ensure_ascii=False)))
            conn.commit()
            return record
        cid = payload.get("case_id")
        row = conn.execute("SELECT payload FROM cases WHERE case_id=?", (cid,)).fetchone()
        if not row:
            raise ValueError("工单不存在")
        record = json.loads(row[0])
        for key in ("visible_assets", "claim_history", "turn_history", "evidence_history"):
            record.setdefault(key, [])
        record.setdefault("vision_observations", {})
        record.setdefault("pending_claim", None)
        if operation == "read":
            return record
        before = record["status"]
        if operation == "reset":
            seed = payload.get("case") or next((case for case in DATA["cases"] if case["case_id"] == cid), record["case"])
            record = fresh(seed)
        elif operation == "edit":
            if record["plan"] or record["payments"]:
                raise ValueError("请先重置演示工单，再修改初始数据")
            case = payload["case"]
            validate_case(case)
            if case["case_id"] != cid:
                raise ValueError("不可修改工单标识")
            record = fresh(case)
        elif operation == "turn":
            message = payload.get("message", "")
            if not isinstance(message, str) or not message.strip() or len(message) > 500:
                raise ValueError("买家消息须为 1–500 字符")
            assets = payload.get("assets", [])
            if len(assets) > 4:
                raise ValueError("每轮最多上传四张图片")
            for asset in assets:
                if asset["asset_id"] not in [item["asset_id"] for item in record["visible_assets"]]:
                    record["visible_assets"].append({"asset_id": asset["asset_id"], "sha256": asset["sha256"], "name": asset["name"], "source": "BUYER"})
            claim = payload.get("claim_update")
            if claim:
                if set(claim) - {"service_type", "reason_type", "description", "items"}:
                    raise ValueError("买家声明不可修改履约事实")
                candidate = copy.deepcopy(record["case"])
                candidate["request"].update(claim)
                validate_case(candidate)
            record["pending_claim"] = claim
            record["turn_history"].append({"message": message, "asset_ids": [item["asset_id"] for item in assets], "claim_update": claim})
        elif operation == "merchant_event":
            action = payload["action"]
            if action == "confirm_responsibility":
                record["case"]["fulfillment"]["responsibility_confirmed"] = True
                record["case"]["evidence_catalog"].append({"evidence_id": "WH-" + str(record["revision"]), "description": "仓库核对收货照片及发货记录，确认到货破损，商家责任成立。", "source": "WAREHOUSE", "verified": True})
                if not record["payments"] and not (record.get("plan") or {}).get("completed"):
                    record["status"] = "已受理"
                    record["plan"] = record["quote"] = record["task"] = None
            elif action == "ship":
                record["case"]["order_record"]["order_status"] = "IN_TRANSIT"
                record["case"]["order_record"]["logistics"]["state"] = "IN_TRANSIT"
                record["case"]["fulfillment"]["cancellation_confirmed"] = False
            else:
                raise ValueError("未知模拟商家事件")
            event(record, "merchant_" + action, {}, {"source": "WAREHOUSE", "message": "模拟商家记录已更新。"}, before)
        elif operation == "supplement":
            if record["status"] != "待补充凭证":
                raise ValueError("当前工单没有待补证任务")
            description = payload.get("description", "")
            if not isinstance(description, str) or not description.strip() or len(description) > 500:
                raise ValueError("补充凭证说明须为 1–500 字符")
            record["case"]["evidence_catalog"].append({"evidence_id": "SUP-" + str(record["revision"]), "description": description, "source": "WAREHOUSE", "verified": True})
            record["case"]["fulfillment"]["ownership_verified"] = True
            record["case"]["fulfillment"]["responsibility_confirmed"] = True
            for line in record["case"]["order_record"]["items"]:
                if line["intact"] is None:
                    line["intact"] = True
            record["status"] = "已受理"
            record["plan"] = record["quote"] = record["task"] = None
            event(record, "demo_supplement", {}, {"message": "模拟仓库核验补充凭证，继续原申请，首次申请时间保留。"}, before)
        elif operation == "demo":
            action = payload["action"]
            allowed = {"confirm_zero": "zero_refund_confirmed", "inspect": "inspection_passed", "cancel": "cancellation_confirmed", "fulfill": "fulfillment_completed"}
            if action not in allowed or not record["plan"]:
                raise ValueError("当前无可操作方案")
            plan = record["plan"]
            if action == "confirm_zero" and not (plan["decision"] == "APPROVE_RETURN_REFUND" and plan["refund_fen"] == 0):
                raise ValueError("当前不是零元退货")
            if action == "inspect" and plan["decision"] != "APPROVE_RETURN_REFUND":
                raise ValueError("当前不是退货流程")
            if action == "cancel" and plan["decision"] != "APPROVE_REFUND_ONLY":
                raise ValueError("当前不是整单取消")
            if action == "fulfill" and plan["decision"] != "APPROVE_WARRANTY_SERVICE":
                raise ValueError("当前没有补发或换货任务")
            if action == "inspect" and plan["refund_fen"] == 0 and not record["case"]["fulfillment"]["zero_refund_confirmed"]:
                raise ValueError("须先确认零元方案再寄回验收")
            record["case"]["fulfillment"][allowed[action]] = True
            result = execute(record)
            event(record, "demo_" + action, {}, result, before)
        elif operation == "tool":
            snapshot = copy.deepcopy(record)
            try:
                result = tool_call(record, payload["tool"], payload.get("args", {}))
            except (ValueError, KeyError, TypeError) as exc:
                record = snapshot
                result = {"error": str(exc)}
            event(record, payload["tool"], payload.get("args", {}), result, before)
        else:
            raise ValueError("未知操作")
        record["revision"] += 1
        conn.execute("UPDATE cases SET payload=? WHERE case_id=?", (json.dumps(record, ensure_ascii=False), cid))
        conn.commit()
        return result if operation == "tool" else record
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        print(json.dumps({"ok": True, "data": dispatch(request)}, ensure_ascii=False, allow_nan=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        sys.exit(1)
