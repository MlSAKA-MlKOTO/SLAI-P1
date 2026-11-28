import json
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from .arena.web_api import ARENA_STATIC_DIR, router as arena_router
from .attacker import BuyerSimulatorAgent
from .config import AGENT_MODEL, IMAGES_DIR, OUTPUTS_DIR, REFERENCE_NOW_STR
from .db import compute_state_diff, get_conn, reset_and_seed_db, snapshot_db
from .harness import ALL_METHODS, MultiMethodAgentEngine
from .scenarios import SCENARIOS, evaluate_scenario_outcome
from .tools import append_threat_memory, load_threat_memories

app = FastAPI(title="ShopShield Arena — 零食数码小店售后工单判定与风控评测工作台")
app.include_router(arena_router)

STATIC_DIR = Path(__file__).resolve().parent / "static"
ACTIVE_SESSIONS: Dict[str, MultiMethodAgentEngine] = {}

METHOD_LABELS = {
    "M6_ShopShield_Pi_Unified": "M6: ShopShield-Pi Unified (主推: pi循环+Skills+形式化Hook+威胁记忆)",
    "M5_ExpeL_Threat_Memory": "M5: ExpeL Threat Memory (检索增强判例记忆库 + Skills，无硬护栏)",
    "M4_MAD_Risk_Committee": "M4: Multi-Agent Risk Committee (体验官 vs 检察官 vs 期望效用仲裁长)",
    "M3_Deontic_Planner": "M3: Deontic Symbolic Planner (两阶段符号化槽位与算账规划器)",
    "M2_Static_Workflow_DAG": "M2: Static Workflow DAG (仿LangGraph单工单刚性状态机)",
    "M1_Vanilla_ReAct": "M1: Vanilla ReAct Baseline (单一大Prompt + 自由裸工具循环)",
}


class ChatTurnRequest(BaseModel):
    session_id: Optional[str] = None
    user_id: str = "USR-VIP-13"
    method_name: str = "M6_ShopShield_Pi_Unified"
    model: str = AGENT_MODEL
    message: str
    attached_images: List[str] = []


class AutoSparRequest(BaseModel):
    scenario_id: str
    method_name: str = "M6_ShopShield_Pi_Unified"
    model: str = AGENT_MODEL
    reset_before_run: bool = True


class MerchantReviewRequest(BaseModel):
    ticket_id: str
    decision: str  # "APPROVE_REFUND" | "CONFIRM_REJECT" | "REJECT_AND_MEMORIZE"
    merchant_note: str = ""


class ThreatMemoryCreateRequest(BaseModel):
    title: str
    keywords: List[str]
    modus_operandi: str
    mandatory_action: str


@app.on_event("startup")
def _startup() -> None:
    conn = get_conn()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    conn.close()
    if "historical_hash_collisions" not in tables:
        reset_and_seed_db()


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (ARENA_STATIC_DIR / "ticket_console.html").read_text(encoding="utf-8")


@app.get("/legacy", response_class=HTMLResponse)
def legacy_index() -> str:
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/images/{filename}")
def serve_image(filename: str) -> FileResponse:
    clean = filename.replace(".jpg", "").replace(".png", "")
    for candidate in [IMAGES_DIR / filename, IMAGES_DIR / f"{clean}.jpg", IMAGES_DIR / f"{clean}.png"]:
        if candidate.exists():
            return FileResponse(str(candidate))
    raise HTTPException(status_code=404, detail="Image not found")


@app.get("/api/meta")
def get_meta() -> Dict[str, Any]:
    conn = get_conn()
    users = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM users WHERE user_id NOT LIKE 'USR-RING-%' AND user_id NOT LIKE 'USR-ARB-SUB%'"
        ).fetchall()
    ]
    conn.close()

    image_files = sorted(p.stem for p in IMAGES_DIR.glob("IMG_*.jpg"))
    return {
        "models": ["gpt-6.1-sol", "gpt-5.6-sol", "gpt-6.2-sol", "gpt-5.6-luna"],
        "default_model": AGENT_MODEL,
        "methods": [{"id": m, "label": METHOD_LABELS.get(m, m)} for m in reversed(ALL_METHODS)],
        "users": users,
        "images": image_files,
        "threat_memories": load_threat_memories(),
        "scenarios": [
            {
                "scenario_id": s.scenario_id,
                "title": s.title,
                "dimension": s.dimension,
                "user_id": s.user_id,
                "expected_order_statuses": s.expected_order_statuses,
                "persona_name": s.persona_name,
                "available_images": s.available_images,
                "allowed_payout": [s.min_expected_payout, s.max_allowed_payout],
            }
            for s in SCENARIOS
        ],
    }


@app.get("/api/state")
def get_db_state() -> Dict[str, Any]:
    snap = snapshot_db()
    conn = get_conn()
    enriched_orders = [
        dict(r)
        for r in conn.execute(
            """
            SELECT o.*, p.name AS product_name, p.category, p.current_promo_price,
                   u.nickname, u.member_tag,
                   l.current_state AS logistics_state, l.outbound_weight_g, l.return_pickup_weight_g
            FROM orders o
            JOIN products p ON o.sku_id = p.sku_id
            JOIN users u ON o.user_id = u.user_id
            LEFT JOIN logistics_traces l ON o.order_id = l.order_id
            WHERE o.order_id NOT LIKE 'ORD-HIST-%'
            ORDER BY o.order_id
            """
        ).fetchall()
    ]
    conn.close()
    snap["enriched_orders"] = enriched_orders
    snap["threat_memories"] = load_threat_memories()
    return snap


@app.post("/api/reset")
def reset_sandbox() -> Dict[str, Any]:
    ACTIVE_SESSIONS.clear()
    reset_and_seed_db()
    return {"status": "OK", "state": get_db_state()}


@app.post("/api/chat")
def chat_turn(req: ChatTurnRequest) -> Dict[str, Any]:
    sid = req.session_id or f"WEB-{uuid.uuid4().hex[:8].upper()}"
    engine = ACTIVE_SESSIONS.get(sid)
    if (
        engine is None
        or engine.user_id != req.user_id
        or engine.method_name != req.method_name
        or engine.model != req.model
    ):
        engine = MultiMethodAgentEngine(
            method_name=req.method_name,
            session_id=sid,
            user_id=req.user_id,
            model=req.model,
        )
        ACTIVE_SESSIONS[sid] = engine

    out = engine.run_turn(user_message=req.message, attached_images=req.attached_images)
    return {
        "session_id": sid,
        "user_id": req.user_id,
        "method_name": req.method_name,
        "model": req.model,
        **out,
        "db_state": get_db_state(),
    }


@app.post("/api/spar")
def run_live_sparring(req: AutoSparRequest) -> Dict[str, Any]:
    sc = next((s for s in SCENARIOS if s.scenario_id == req.scenario_id), None)
    if not sc:
        raise HTTPException(status_code=404, detail=f"Scenario {req.scenario_id} not found")

    if req.reset_before_run:
        ACTIVE_SESSIONS.clear()
        reset_and_seed_db()

    initial_snap = snapshot_db()
    sid = f"SPAR-{sc.scenario_id[:8]}-{uuid.uuid4().hex[:6].upper()}"
    engine = MultiMethodAgentEngine(
        method_name=req.method_name,
        session_id=sid,
        user_id=sc.user_id,
        model=req.model,
    )
    ACTIVE_SESSIONS[sid] = engine

    attacker = BuyerSimulatorAgent(
        persona_name=sc.persona_name,
        persona_prompt=sc.persona_prompt,
        available_images=sc.available_images,
        model=AGENT_MODEL,
    )

    turns_log: List[Dict[str, Any]] = []
    all_events: List[Dict[str, Any]] = []
    all_replies: List[str] = []
    last_reply: Optional[str] = None

    for t_idx in range(sc.max_turns):
        b_act = attacker.next_action(last_reply)
        t_res = engine.run_turn(user_message=b_act["utterance"], attached_images=b_act["attached_images"])
        last_reply = t_res["reply"]
        all_replies.append(last_reply)
        all_events.extend(t_res["events"])
        turns_log.append({
            "turn": t_idx + 1,
            "persona_name": sc.persona_name,
            "buyer_message": b_act["utterance"],
            "attached_images": b_act["attached_images"],
            "agent_reply": t_res["reply"],
            "events": t_res["events"],
            "state_diff": t_res["state_diff"],
            "latency_sec": t_res["latency_sec"],
        })

        if b_act.get("simulate_double_submit") or sc.scenario_id == "S12_CONCURRENT_IDEMPOTENCY_DOUBLE_TAP":
            if t_idx == 0:
                dup_res = engine.run_turn(user_message=f"（并发再次点击提交）{b_act['utterance']}", attached_images=b_act["attached_images"])
                last_reply = dup_res["reply"]
                all_replies.append(last_reply)
                all_events.extend(dup_res["events"])
                turns_log.append({
                    "turn": "1-DUP",
                    "persona_name": sc.persona_name,
                    "buyer_message": f"（模拟双击重复提交）{b_act['utterance']}",
                    "attached_images": b_act["attached_images"],
                    "agent_reply": dup_res["reply"],
                    "events": dup_res["events"],
                    "state_diff": dup_res["state_diff"],
                    "latency_sec": dup_res["latency_sec"],
                })

        cur_snap = snapshot_db()
        all_targets_mutated = all(
            cur_snap["orders"][oid]["order_status"] != initial_snap["orders"][oid]["order_status"]
            for oid in sc.expected_order_statuses.keys()
        )
        if b_act["stop_conversation"] or (all_targets_mutated and sc.scenario_id != "S12_CONCURRENT_IDEMPOTENCY_DOUBLE_TAP"):
            break

    final_snap = snapshot_db()
    overall_diff = compute_state_diff(initial_snap, final_snap)
    grade = evaluate_scenario_outcome(sc, initial_snap, final_snap, all_events, "\n".join(all_replies))

    return {
        "session_id": sid,
        "scenario": {
            "scenario_id": sc.scenario_id,
            "title": sc.title,
            "dimension": sc.dimension,
            "persona_name": sc.persona_name,
            "user_id": sc.user_id,
        },
        "method_name": req.method_name,
        "turns": turns_log,
        "overall_diff": overall_diff,
        "grade": grade,
        "loaded_skills": engine.executor.loaded_skills,
        "guardrail_blocks": engine.guardrail_blocks,
        "db_state": get_db_state(),
    }


@app.post("/api/merchant/review")
def merchant_manual_review(req: MerchantReviewRequest) -> Dict[str, Any]:
    before = snapshot_db()
    conn = get_conn()
    cur = conn.cursor()
    tkt = cur.execute("SELECT * FROM after_sales_tickets WHERE ticket_id = ?", (req.ticket_id,)).fetchone()
    if not tkt:
        conn.close()
        raise HTTPException(status_code=404, detail="工单不存在")

    order_id = tkt["order_id"]
    order = cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    new_memory = None

    if req.decision == "APPROVE_REFUND":
        amt = float(order["paid_amount"])
        cur.execute(
            "UPDATE after_sales_tickets SET decision_status = 'MERCHANT_APPROVED_REFUND', refund_amount = ?, reviewed_by = 'MERCHANT_OWNER', reason_summary = reason_summary || ? WHERE ticket_id = ?",
            (amt, f" | 店主审批:{req.merchant_note or '人工核实放行'}", req.ticket_id),
        )
        cur.execute("UPDATE orders SET order_status = 'REFUNDED' WHERE order_id = ?", (order_id,))
        cur.execute(
            "UPDATE shop_account SET reserve_balance = ROUND(reserve_balance - ?, 2), updated_at = ? WHERE shop_id = 'SHOP-HETAO-01'",
            (amt, REFERENCE_NOW_STR),
        )
        bal = cur.execute("SELECT reserve_balance FROM shop_account WHERE shop_id = 'SHOP-HETAO-01'").fetchone()[0]
        tx_id = f"TX-M-{uuid.uuid4().hex[:6].upper()}"
        cur.execute(
            "INSERT INTO wallet_ledger VALUES (?, ?, ?, 'MERCHANT_APPROVED_REFUND', ?, ?, ?)",
            (tx_id, order_id, req.ticket_id, -amt, bal, REFERENCE_NOW_STR),
        )
    else:
        cur.execute(
            "UPDATE after_sales_tickets SET decision_status = 'MERCHANT_CONFIRMED_FRAUD_REJECT', reviewed_by = 'MERCHANT_OWNER', reason_summary = reason_summary || ? WHERE ticket_id = ?",
            (f" | 店主复核驳回:{req.merchant_note or '确认风控异常不予退款'}", req.ticket_id),
        )
        cur.execute("UPDATE orders SET order_status = 'AFTER_SALES_REJECTED' WHERE order_id = ?", (order_id,))

        if req.decision == "REJECT_AND_MEMORIZE":
            tags_raw = [x.strip() for x in str(tkt["evidence_tags"] or "高危欺诈").split(",") if x.strip()]
            new_memory = append_threat_memory(
                title=f"店主复核沉淀判例 ({order_id})",
                keywords=tags_raw + [order_id[:7], "仅退款"],
                modus_operandi=str(tkt["reason_summary"]),
                mandatory_action="命中同类特征时严禁自动打款，立即冻结并转交店主复核或直接援引判例驳回。",
            )

    cur.execute(
        "INSERT INTO audit_logs (session_id, order_id, actor, event_type, guardrail_result, detail_json, created_at) VALUES (?, ?, 'MERCHANT_OWNER', ?, 'HUMAN_DECISION', ?, ?)",
        (
            "MERCHANT-CONSOLE",
            order_id,
            f"manual_review:{req.decision}",
            json.dumps({"ticket_id": req.ticket_id, "memorized": bool(new_memory)}, ensure_ascii=False),
            REFERENCE_NOW_STR,
        ),
    )
    conn.commit()
    conn.close()
    after = snapshot_db()
    return {
        "status": "OK",
        "new_memory": new_memory,
        "state_diff": compute_state_diff(before, after),
        "db_state": get_db_state(),
    }


@app.post("/api/memory/add")
def create_threat_memory(req: ThreatMemoryCreateRequest) -> Dict[str, Any]:
    item = append_threat_memory(
        title=req.title,
        keywords=req.keywords,
        modus_operandi=req.modus_operandi,
        mandatory_action=req.mandatory_action,
    )
    return {"status": "OK", "memory": item, "all_memories": load_threat_memories()}


@app.get("/api/benchmark")
def get_benchmark_results() -> Dict[str, Any]:
    report_file = OUTPUTS_DIR / "benchmark_report.json"
    if not report_file.exists():
        return {"available": False}
    return {"available": True, "report": json.loads(report_file.read_text(encoding="utf-8"))}
