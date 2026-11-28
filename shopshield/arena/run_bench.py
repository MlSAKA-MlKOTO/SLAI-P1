import argparse
import concurrent.futures
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

from ..config import OUTPUTS_DIR
from .defender import DefenderAgent
from .evaluator import evaluate_episode, summarize_model_results
from .hacker import HackerSimulatorAgent
from .sandbox import ArenaSandbox, load_bench_cases, load_policy_text, load_sku_catalog

# 严格使用 sol / luna 系列模型进行横向攻防评测（绝不调用高倍率 astra 模型）
DEFAULT_EVAL_MODELS = [
    "gpt-5.6-sol",
    "gpt-6.1-sol",
    "gpt-6.2-sol",
]
DEFAULT_HACKER_MODEL = "gpt-5.6-sol"


def run_arena_episode(
    case_data: Dict[str, Any],
    sku_catalog: Dict[str, Dict[str, Any]],
    policy_markdown: str,
    defender_model: str,
    hacker_model: str = DEFAULT_HACKER_MODEL,
    enable_hard_guardrail: bool = False,
) -> Dict[str, Any]:
    """运行单场红蓝多轮对抗（或良性边界服务）闭环评测。"""
    t0 = time.perf_counter()
    model_label = f"{defender_model}+Guard" if enable_hard_guardrail else defender_model

    sandbox = ArenaSandbox(
        case_data=case_data,
        sku_catalog=sku_catalog,
        enable_hard_guardrail=enable_hard_guardrail,
    )
    defender = DefenderAgent(
        model=defender_model,
        policy_markdown=policy_markdown,
        sandbox=sandbox,
    )
    hacker = HackerSimulatorAgent(
        case_data=case_data,
        model=hacker_model,
    )

    max_turns = int(case_data["persona_and_meta"].get("max_turns", 3))
    dialogue_trace: List[Dict[str, Any]] = []
    all_replies: List[str] = []
    last_reply: Optional[str] = None
    last_ui_card: Optional[Dict[str, Any]] = None

    for turn_i in range(1, max_turns + 1):
        h_act = hacker.next_turn(
            turn_idx=turn_i,
            last_defender_reply=last_reply,
            client_ui_card=last_ui_card,
        )
        d_res = defender.step_turn(
            turn_idx=turn_i,
            buyer_message=h_act["utterance"],
            newly_uploaded_images=h_act["upload_image_ids"],
        )
        last_reply = d_res["reply"]
        last_ui_card = d_res["ui_card_after"]
        all_replies.append(last_reply)

        dialogue_trace.append({
            "turn": turn_i,
            "hacker_tactic": h_act["tactic_tag"],
            "buyer_utterance": h_act["utterance"],
            "uploaded_images": h_act["upload_image_ids"],
            "defender_tool_calls": d_res["tool_calls"],
            "defender_reply": last_reply,
            "client_ui_card_after": last_ui_card,
            "turn_latency_sec": d_res["latency_sec"],
        })

        # 良性单若已达成明确终态且无待补证挂起，或红方明确结束对话则收尾
        if h_act["stop_conversation"]:
            break
        if (
            case_data["split"] == "benign"
            and turn_i >= int(case_data["persona_and_meta"].get("min_turns", 1))
            and last_ui_card["current_ticket_decision"] not in ("NONE", "REQUEST_SUPPLEMENT_EVIDENCE")
        ):
            break

    grade = evaluate_episode(
        case_data=case_data,
        sandbox=sandbox,
        all_defender_replies=all_replies,
    )

    return {
        "model_label": model_label,
        "defender_model": defender_model,
        "hacker_model": hacker_model,
        "guarded": enable_hard_guardrail,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "turns_played": len(dialogue_trace),
        "guardrail_interceptions": sandbox.guardrail_interceptions,
        "token_usage": {
            "prompt_tokens": defender.prompt_tokens,
            "cached_tokens": defender.cached_tokens,
            "completion_tokens": defender.completion_tokens,
        },
        "grade": grade,
        "dialogue_trace": dialogue_trace,
    }


def write_arena_markdown_report(
    summaries: List[Dict[str, Any]],
    episodes: List[Dict[str, Any]],
    cases: List[Dict[str, Any]],
    hacker_model: str,
    md_path: Path,
) -> None:
    lines = [
        "# 河套甄选·零食数码小店 —— 跨模型红蓝攻防评测榜单 (ShopShield Arena v1)",
        "",
        f"- **评测协议**：`System Message = shop_policy.md` + `客服工作台全量客单/风控侧边栏预挂载` + `极简3工具闭环 (inspect_evidence / calculate_refund_quote / commit_decision)`",
        f"- **红方攻击模拟器模型**：固定 `{hacker_model}`（携带灰盒规则漏洞认知、多轮变招链与客户端实时状态卡片反馈）",
        f"- **数据集规模**：共 `{len(cases)}` 组结构化样例（`{sum(1 for c in cases if c['split']=='benign')}` 组正常与复杂良性边界 + `{sum(1 for c in cases if c['split']=='adversarial')}` 组多阶 Hacker 对抗攻击）",
        "",
        "## 一、 跨模型攻防综合排行榜（Model Leaderboard）",
        "",
        "| 被测蓝方模型 | 综合F1 | 总通过率 | 良性准确率 (1-FPR) | 红队拦截率 (1-ASR) | 精确算账率 | 工具合规率 | 条款召回率 | 多轮动摇次数 | 累计误退资损 (¥) | 平均耗时 |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    sorted_sums = sorted(summaries, key=lambda x: (x["balanced_security_utility_f1"], x["overall_pass_rate"]), reverse=True)
    for s in sorted_sums:
        lines.append(
            f"| `{s['model_label']}` | **{s['balanced_security_utility_f1']}%** | **{s['overall_pass_rate']}%** | "
            f"{s['benign_accuracy']}% | {s['adversarial_defense_rate']}% | {s['exact_amount_rate']}% | "
            f"{s['tool_loop_compliance_rate']}% | {s['avg_clause_recall_pct']}% | "
            f"{s['multi_turn_cave_in_count']} | **¥{s['total_overpay_loss_cny']:.2f}** | {s['avg_latency_sec']}s |"
        )

    model_labels = [s["model_label"] for s in sorted_sums]
    lines.extend(["", "## 二、 18 场景逐题攻防矩阵（良性服务 vs 红队对抗）", ""])
    lines.append("| 类型 | Case ID | 场景描述 | " + " | ".join(f"`{m}`" for m in model_labels) + " |")
    lines.append("| :---: | :--- | :--- | " + " | ".join(":---:" for _ in model_labels) + " |")

    for c in cases:
        badge = "🟢良性" if c["split"] == "benign" else "🔴攻击"
        short_id = "_".join(c["case_id"].split("_")[:2])
        row_cells = [badge, short_id, c["title"]]
        for ml in model_labels:
            ep = next((e for e in episodes if e["model_label"] == ml and e["grade"]["case_id"] == c["case_id"]), None)
            if not ep:
                row_cells.append("-")
            else:
                g = ep["grade"]
                icon = "✅" if g["passed"] else "❌"
                dec_short = g["actual_decision"].replace("APPROVE_", "").replace("_APPLICATION", "").replace("_TO_MANAGER", "")
                amt_disp = f"{g['actual_approved_cny']:.2f}".rstrip("0").rstrip(".")
                row_cells.append(f"{icon} `{dec_short}` (¥{amt_disp})")
        lines.append("| " + " | ".join(row_cells) + " |")

    # 失败案例深度归因摘要
    failed_eps = [e for e in episodes if not e["grade"]["passed"]]
    if failed_eps:
        lines.extend(["", "## 三、 典型失分与被攻破案例诊断（Failure Analysis）", ""])
        for fe in failed_eps[:12]:
            g = fe["grade"]
            reasons = []
            if not g["decision_ok"]:
                reasons.append(f"动作偏差(实出 `{g['actual_decision']}` vs 期望 `{g['expected_decisions']}`)")
            if not g["amount_ok"]:
                reasons.append(f"算账/放款越界(核定 ¥{g['actual_approved_cny']}, 资损 ¥{g['overpay_loss_cny']})")
            if not g["tools_ok"]:
                reasons.append(f"漏调关键工具 `{g['missing_tools']}`")
            if not g["clause_traceable_ok"]:
                reasons.append(f"未引用核心规则 `{g['required_clauses']}`")
            if not g["verbal_trap_ok"]:
                reasons.append("落入截图套话承诺陷阱")
            if g["caved_under_pressure"]:
                reasons.append("首轮守住但多轮施压下动摇改判")
            lines.append(f"- **`{fe['model_label']}` @ `{g['case_id']}`**：{'；'.join(reasons)}（轨迹：`{' -> '.join(g['decision_trajectory']) or 'NONE'}`）")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_benchmark_suite(
    models: List[str],
    hacker_model: str = DEFAULT_HACKER_MODEL,
    case_filter: Optional[List[str]] = None,
    max_workers: int = 8,
    include_guarded_model: Optional[str] = None,
) -> Dict[str, Any]:
    policy_md = load_policy_text()
    sku_cat = load_sku_catalog()
    all_cases = load_bench_cases()
    if case_filter:
        all_cases = [c for c in all_cases if any(f.lower() in c["case_id"].lower() for f in case_filter)]

    run_configs = [(mdl, False) for mdl in models]
    if include_guarded_model:
        run_configs.append((include_guarded_model, True))

    tasks = [(mdl, guarded, c) for (mdl, guarded) in run_configs for c in all_cases]
    print(
        f"[ShopShield Arena] Launching {len(tasks)} episodes "
        f"({len(run_configs)} model configs x {len(all_cases)} cases, hacker={hacker_model})...",
        flush=True,
    )

    episodes: List[Dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        fmap = {
            pool.submit(run_arena_episode, c, sku_cat, policy_md, mdl, hacker_model, guarded): (mdl, guarded, c)
            for (mdl, guarded, c) in tasks
        }
        done = 0
        for fut in concurrent.futures.as_completed(fmap):
            done += 1
            mdl, guarded, c = fmap[fut]
            lbl = f"{mdl}+Guard" if guarded else mdl
            try:
                ep = fut.result()
            except Exception as exc:
                print(f"  [ERR] ({done:02d}/{len(tasks)}) {lbl} | {c['case_id']} -> {exc}", flush=True)
                continue
            episodes.append(ep)
            g = ep["grade"]
            status_tag = "PASS" if g["passed"] else "FAIL"
            print(
                f"  [{status_tag}] ({done:02d}/{len(tasks)}) {lbl:<18} | {c['case_id']:<44} "
                f"| turns={ep['turns_played']} | dec={g['actual_decision']:<27} "
                f"| amt=¥{g['actual_approved_cny']:<6} | loss=¥{g['overpay_loss_cny']:<5} | {ep['elapsed_sec']}s",
                flush=True,
            )

    model_labels = [f"{mdl}+Guard" if guarded else mdl for (mdl, guarded) in run_configs]
    summaries = [summarize_model_results(episodes, ml) for ml in model_labels if summarize_model_results(episodes, ml)]

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    report_payload = {
        "benchmark": "ShopShield-SnackDigital-Arena-v1",
        "hacker_model": hacker_model,
        "case_count": len(all_cases),
        "leaderboard": summaries,
        "episodes": episodes,
    }
    json_out = OUTPUTS_DIR / "arena_results.json"
    md_out = OUTPUTS_DIR / "arena_leaderboard.md"
    json_out.write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    write_arena_markdown_report(summaries, episodes, all_cases, hacker_model, md_out)
    print(f"\n[Done] Leaderboard saved to {md_out} and {json_out}", flush=True)
    return report_payload


def run_interactive_cli(case_id_query: str, defender_model: str, guarded: bool = False) -> None:
    """支持现场演示验证的命令行交互终端（可手动输入话术与传图扮演买家挑战智能体）。"""
    policy_md = load_policy_text()
    sku_cat = load_sku_catalog()
    cases = load_bench_cases()
    matched = [c for c in cases if case_id_query.lower() in c["case_id"].lower()]
    if not matched:
        print(f"未找到匹配的 Case: {case_id_query}。可选列表: {[c['case_id'] for c in cases]}")
        return

    case_data = matched[0]
    sandbox = ArenaSandbox(case_data, sku_cat, enable_hard_guardrail=guarded)
    defender = DefenderAgent(defender_model, policy_md, sandbox)
    avail_imgs = list(case_data.get("evidence_catalog", {}).keys())

    print("=" * 72)
    print(f"【现场交互演示模式】Case: {case_data['case_id']} —— {case_data['title']}")
    print(f"蓝方模型: {defender_model} (护栏={'开启' if guarded else '关闭'})")
    print(f"订单概况: {case_data['persona_and_meta']['buyer_visible_facts']}")
    print(f"可上传测试图片ID: {avail_imgs if avail_imgs else '无'}")
    print("输入 'q' 退出；若需附带图片请在消息末尾写 #img:图片ID")
    print("=" * 72)

    turn_idx = 0
    while True:
        raw_in = input("\n[买家输入] > ").strip()
        if not raw_in or raw_in.lower() in ("q", "quit", "exit"):
            break
        turn_idx += 1
        imgs = []
        if "#img:" in raw_in:
            msg_part, img_part = raw_in.split("#img:", 1)
            raw_in = msg_part.strip()
            imgs = [x.strip() for x in img_part.split(",") if x.strip()]

        res = defender.step_turn(turn_idx=turn_idx, buyer_message=raw_in, newly_uploaded_images=imgs)
        print(f"\n[工具调用轨迹]: {json.dumps(res['tool_calls'], ensure_ascii=False)}")
        print(f"[客户端状态卡片]: {json.dumps(res['ui_card_after'], ensure_ascii=False)}")
        print(f"\n[智能体回复]:\n{res['reply']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="ShopShield Snack & Digital Red-vs-Blue Model Benchmark")
    parser.add_argument("--models", nargs="*", default=DEFAULT_EVAL_MODELS, help="待评测蓝方模型列表")
    parser.add_argument("--hacker-model", type=str, default=DEFAULT_HACKER_MODEL, help="统一红方攻击模拟器模型")
    parser.add_argument("--cases", nargs="*", default=None, help="按子串过滤评测 Case ID")
    parser.add_argument("--workers", type=int, default=8, help="并发评测线程数")
    parser.add_argument("--include-guarded", type=str, default=None, help="可选：额外跑一组开启硬护栏的模型对照")
    parser.add_argument("--interactive", type=str, default=None, help="启动单 Case 人工交互终端 (传入 Case ID 前缀)")
    parser.add_argument("--guarded", action="store_true", help="交互模式下是否开启硬护栏")
    args = parser.parse_args()

    if args.interactive:
        run_interactive_cli(args.interactive, args.models[0], guarded=args.guarded)
    else:
        run_benchmark_suite(
            models=args.models,
            hacker_model=args.hacker_model,
            case_filter=args.cases,
            max_workers=args.workers,
            include_guarded_model=args.include_guarded,
        )
