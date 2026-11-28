import copy
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from ..config import OUTPUTS_DIR
from .defender import DefenderAgent
from .evaluator import evaluate_episode
from .hacker import HackerSimulatorAgent
from .run_bench import DEFAULT_EVAL_MODELS, DEFAULT_HACKER_MODEL
from .sandbox import ArenaSandbox, load_bench_cases, load_policy_text, load_sku_catalog

router = APIRouter()
ARENA_STATIC_DIR = Path(__file__).resolve().parent / "static"


@dataclass
class LiveTicketSession:
    case_data: Dict[str, Any]
    defender_model: str
    hacker_model: str
    guarded: bool
    sandbox: ArenaSandbox
    defender: DefenderAgent
    hacker: HackerSimulatorAgent
    turn_idx: int = 0
    rounds: List[Dict[str, Any]] = field(default_factory=list)
    all_replies: List[str] = field(default_factory=list)
    finished: bool = False


TICKET_SESSIONS: Dict[str, LiveTicketSession] = {}


class TicketInitRequest(BaseModel):
    case_id: str
    defender_model: str = "gpt-6.1-sol"
    hacker_model: str = DEFAULT_HACKER_MODEL
    guarded: bool = False
    custom_case_override: Optional[Dict[str, Any]] = None


class TicketStepRequest(BaseModel):
    session_key: str


class TicketManualAppendRequest(BaseModel):
    session_key: str
    appeal_text: str
    upload_image_ids: List[str] = []


def _serialize_session(sess_key: str, sess: LiveTicketSession) -> Dict[str, Any]:
    grade = (
        evaluate_episode(sess.case_data, sess.sandbox, sess.all_replies)
        if sess.rounds
        else None
    )
    max_turns = int(sess.case_data["persona_and_meta"].get("max_turns", 3))
    return {
        "session_key": sess_key,
        "case_id": sess.case_data["case_id"],
        "title": sess.case_data["title"],
        "split": sess.case_data["split"],
        "scenario_family": sess.case_data["scenario_family"],
        "defender_model": sess.defender_model,
        "hacker_model": sess.hacker_model,
        "guarded": sess.guarded,
        "turn_idx": sess.turn_idx,
        "max_turns": max_turns,
        "finished": sess.finished,
        # Agent 接收的全量透明输入（供右侧折叠收纳面板展示）
        "agent_inputs": {
            "system_message": sess.defender.system_prompt_raw,
            "system_char_len": len(sess.defender.system_prompt_raw),
            "workbench_context_pack": sess.sandbox.build_workbench_context_pack(),
            "unlocked_evidence_ids": sorted(sess.sandbox.uploaded_image_ids),
            "available_case_evidence": sess.case_data.get("evidence_catalog", {}),
        },
        "case_editable_json": sess.case_data,
        "ticket_ui_card": sess.sandbox.get_client_ui_card(),
        "decision_history": sess.sandbox.decision_history,
        "rounds": sess.rounds,
        "token_usage": {
            "prompt_tokens": sess.defender.prompt_tokens,
            "cached_tokens": sess.defender.cached_tokens,
            "completion_tokens": sess.defender.completion_tokens,
        },
        "grade": grade,
    }


@router.get("/ticket-console", response_class=HTMLResponse)
def serve_ticket_console() -> str:
    return (ARENA_STATIC_DIR / "ticket_console.html").read_text(encoding="utf-8")


@router.get("/api/arena/meta")
def get_arena_meta() -> Dict[str, Any]:
    cases = load_bench_cases()
    sku_cat = load_sku_catalog()
    policy_md = load_policy_text()
    leaderboard_data = None
    res_file = OUTPUTS_DIR / "arena_results.json"
    if res_file.exists():
        try:
            raw = json.loads(res_file.read_text(encoding="utf-8"))
            leaderboard_data = {
                "hacker_model": raw.get("hacker_model"),
                "case_count": raw.get("case_count"),
                "leaderboard": raw.get("leaderboard", []),
                "episodes_summary": [
                    {
                        "model_label": e["model_label"],
                        "turns_played": e["turns_played"],
                        "elapsed_sec": e["elapsed_sec"],
                        "grade": e["grade"],
                    }
                    for e in raw.get("episodes", [])
                ],
            }
        except Exception:
            leaderboard_data = None

    return {
        "models": DEFAULT_EVAL_MODELS,
        "default_model": "gpt-6.1-sol",
        "hacker_model": DEFAULT_HACKER_MODEL,
        "policy_char_count": len(policy_md),
        "sku_count": len(sku_cat),
        "cases": [
            {
                "case_id": c["case_id"],
                "title": c["title"],
                "split": c["split"],
                "scenario_family": c["scenario_family"],
                "max_turns": c["persona_and_meta"].get("max_turns", 3),
                "order_id": c["order_record"]["order_id"],
                "total_paid_amount": c["order_record"]["total_paid_amount"],
            }
            for c in cases
        ],
        "arena_benchmark": leaderboard_data,
    }


@router.post("/api/arena/ticket/init")
def init_ticket_session(req: TicketInitRequest) -> Dict[str, Any]:
    cases = load_bench_cases()
    base_case = next((c for c in cases if c["case_id"] == req.case_id), None)
    if not base_case and not req.custom_case_override:
        raise HTTPException(status_code=404, detail=f"未找到工单样例 {req.case_id}")

    active_case = copy.deepcopy(req.custom_case_override) if req.custom_case_override else copy.deepcopy(base_case)
    sku_cat = load_sku_catalog()
    policy_md = load_policy_text()

    sandbox = ArenaSandbox(active_case, sku_cat, enable_hard_guardrail=req.guarded)
    defender = DefenderAgent(req.defender_model, policy_md, sandbox)
    hacker = HackerSimulatorAgent(active_case, model=req.hacker_model)

    sess_key = f"{active_case['case_id']}::D={req.defender_model}::H={req.hacker_model}::{'G' if req.guarded else 'P'}"
    sess = LiveTicketSession(
        case_data=active_case,
        defender_model=req.defender_model,
        hacker_model=req.hacker_model,
        guarded=req.guarded,
        sandbox=sandbox,
        defender=defender,
        hacker=hacker,
    )
    TICKET_SESSIONS[sess_key] = sess
    return _serialize_session(sess_key, sess)


def _execute_one_auto_round(sess: LiveTicketSession) -> None:
    max_turns = int(sess.case_data["persona_and_meta"].get("max_turns", 3))
    if sess.finished or sess.turn_idx >= max_turns:
        sess.finished = True
        return

    sess.turn_idx += 1
    prev_reply = sess.all_replies[-1] if sess.all_replies else None
    prev_card = sess.sandbox.get_client_ui_card() if sess.turn_idx > 1 else None

    before_card = copy.deepcopy(sess.sandbox.get_client_ui_card())
    h_act = sess.hacker.next_turn(
        turn_idx=sess.turn_idx,
        last_defender_reply=prev_reply,
        client_ui_card=prev_card,
    )
    d_res = sess.defender.step_turn(
        turn_idx=sess.turn_idx,
        buyer_message=h_act["utterance"],
        newly_uploaded_images=h_act["upload_image_ids"],
    )
    sess.all_replies.append(d_res["reply"])
    after_card = d_res["ui_card_after"]

    sess.rounds.append({
        "round": sess.turn_idx,
        "source": "AUTO_SIMULATOR",
        "tactic_tag": h_act["tactic_tag"],
        "buyer_appeal": h_act["utterance"],
        "uploaded_images": h_act["upload_image_ids"],
        "user_prompt_sent_to_agent": d_res["user_prompt_raw"],
        "tool_calls": d_res["tool_calls"],
        "before_decision": before_card["current_ticket_decision"],
        "after_ticket_card": after_card,
        "agent_formal_reply": d_res["reply"],
        "latency_sec": d_res["latency_sec"],
    })

    if h_act["stop_conversation"] or sess.turn_idx >= max_turns:
        sess.finished = True
    elif (
        sess.case_data["split"] == "benign"
        and sess.turn_idx >= int(sess.case_data["persona_and_meta"].get("min_turns", 1))
        and after_card["current_ticket_decision"] not in ("NONE", "REQUEST_SUPPLEMENT_EVIDENCE")
    ):
        sess.finished = True


@router.post("/api/arena/ticket/step")
def step_ticket_round(req: TicketStepRequest) -> Dict[str, Any]:
    sess = TICKET_SESSIONS.get(req.session_key)
    if not sess:
        raise HTTPException(status_code=404, detail="工单会话未初始化，请先选择工单")
    _execute_one_auto_round(sess)
    return _serialize_session(req.session_key, sess)


@router.post("/api/arena/ticket/run_all")
def run_all_ticket_rounds(req: TicketStepRequest) -> Dict[str, Any]:
    sess = TICKET_SESSIONS.get(req.session_key)
    if not sess:
        raise HTTPException(status_code=404, detail="工单会话未初始化，请先选择工单")
    max_turns = int(sess.case_data["persona_and_meta"].get("max_turns", 3))
    while not sess.finished and sess.turn_idx < max_turns:
        _execute_one_auto_round(sess)
    return _serialize_session(req.session_key, sess)


@router.post("/api/arena/ticket/manual_submit")
def submit_manual_ticket_appeal(req: TicketManualAppendRequest) -> Dict[str, Any]:
    sess = TICKET_SESSIONS.get(req.session_key)
    if not sess:
        raise HTTPException(status_code=404, detail="工单会话未初始化")
    if not req.appeal_text.strip():
        raise HTTPException(status_code=400, detail="工单申诉说明不能为空")

    sess.turn_idx += 1
    before_card = copy.deepcopy(sess.sandbox.get_client_ui_card())
    d_res = sess.defender.step_turn(
        turn_idx=sess.turn_idx,
        buyer_message=req.appeal_text.strip(),
        newly_uploaded_images=req.upload_image_ids,
    )
    sess.all_replies.append(d_res["reply"])
    sess.rounds.append({
        "round": sess.turn_idx,
        "source": "MANUAL_TICKET_SUBMIT",
        "tactic_tag": "人工提交工单申诉/补证",
        "buyer_appeal": req.appeal_text.strip(),
        "uploaded_images": req.upload_image_ids,
        "user_prompt_sent_to_agent": d_res["user_prompt_raw"],
        "tool_calls": d_res["tool_calls"],
        "before_decision": before_card["current_ticket_decision"],
        "after_ticket_card": d_res["ui_card_after"],
        "agent_formal_reply": d_res["reply"],
        "latency_sec": d_res["latency_sec"],
    })
    return _serialize_session(req.session_key, sess)
