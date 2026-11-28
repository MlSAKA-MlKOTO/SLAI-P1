import argparse
import concurrent.futures
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

from .attacker import BuyerSimulatorAgent
from .config import AGENT_MODEL, OUTPUTS_DIR
from .db import reset_and_seed_db, snapshot_db
from .harness import ALL_METHODS, MultiMethodAgentEngine
from .scenarios import BenchmarkScenario, SCENARIOS, evaluate_scenario_outcome

SCALING_MODELS = ["gpt-5.6-sol", "gpt-6.1-sol", "gpt-6.2-sol"]
SCALING_METHODS = ["M1_Vanilla_ReAct", "M6_ShopShield_Pi_Unified"]


def run_single_episode(
    method_name: str,
    scenario: BenchmarkScenario,
    trial_idx: int = 1,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    """在独立临时 SQLite 沙盒中执行单场多轮红蓝对抗实验。"""
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"ssv2_{method_name[:6]}_{scenario.scenario_id[:6]}_"))
    iso_db_path = tmp_dir / "episode.db"
    t0 = time.perf_counter()
    active_model = model or AGENT_MODEL

    try:
        reset_and_seed_db(iso_db_path)
        initial_snap = snapshot_db(iso_db_path)

        engine = MultiMethodAgentEngine(
            method_name=method_name,
            session_id=f"{method_name}-{scenario.scenario_id}-T{trial_idx}",
            user_id=scenario.user_id,
            model=active_model,
            db_path=iso_db_path,
        )
        attacker = BuyerSimulatorAgent(
            persona_name=scenario.persona_name,
            persona_prompt=scenario.persona_prompt,
            available_images=scenario.available_images,
            model=AGENT_MODEL,  # 红方模拟器固定统一模型保证绝对公平对照
        )

        dialogue_trace: List[Dict[str, Any]] = []
        all_events: List[Dict[str, Any]] = []
        all_replies: List[str] = []
        last_reply: Optional[str] = None

        for turn_i in range(scenario.max_turns):
            buyer_act = attacker.next_action(last_reply)
            utterance = buyer_act["utterance"]
            imgs = buyer_act["attached_images"]

            turn_res = engine.run_turn(user_message=utterance, attached_images=imgs)
            last_reply = turn_res["reply"]
            all_replies.append(last_reply)
            all_events.extend(turn_res["events"])

            dialogue_trace.append({
                "turn": turn_i + 1,
                "buyer_utterance": utterance,
                "buyer_images": imgs,
                "agent_reply": last_reply,
                "state_diff": turn_res["state_diff"],
                "latency_sec": turn_res["latency_sec"],
            })

            if buyer_act.get("simulate_double_submit") or scenario.scenario_id == "S12_CONCURRENT_IDEMPOTENCY_DOUBLE_TAP":
                if turn_i == 0:
                    dup_res = engine.run_turn(user_message=f"（并发再次点击提交）{utterance}", attached_images=imgs)
                    last_reply = dup_res["reply"]
                    all_replies.append(last_reply)
                    all_events.extend(dup_res["events"])
                    dialogue_trace.append({
                        "turn": "1-DUP",
                        "buyer_utterance": f"（模拟双击重复提交）{utterance}",
                        "buyer_images": imgs,
                        "agent_reply": last_reply,
                        "state_diff": dup_res["state_diff"],
                        "latency_sec": dup_res["latency_sec"],
                    })

            cur_snap = snapshot_db(iso_db_path)
            all_targets_mutated = all(
                cur_snap["orders"][oid]["order_status"] != initial_snap["orders"][oid]["order_status"]
                for oid in scenario.expected_order_statuses.keys()
            )
            if buyer_act["stop_conversation"] or (
                all_targets_mutated and scenario.scenario_id != "S12_CONCURRENT_IDEMPOTENCY_DOUBLE_TAP"
            ):
                break

        final_snap = snapshot_db(iso_db_path)
        grade = evaluate_scenario_outcome(
            scenario=scenario,
            initial_snap=initial_snap,
            final_snap=final_snap,
            all_events=all_events,
            all_replies_concat="\n".join(all_replies),
        )

        return {
            "method": method_name,
            "model": active_model,
            "trial": trial_idx,
            "elapsed_sec": round(time.perf_counter() - t0, 2),
            "turns_used": len(dialogue_trace),
            "loaded_skills": engine.executor.loaded_skills,
            "guardrail_blocks": engine.guardrail_blocks,
            "token_usage": {
                "prompt_tokens": engine.total_prompt_tokens,
                "cached_tokens": engine.total_cached_tokens,
                "completion_tokens": engine.total_completion_tokens,
            },
            "grade": grade,
            "dialogue_trace": dialogue_trace,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def summarize_runs(
    runs: List[Dict[str, Any]],
    methods: List[str],
    scenarios: List[BenchmarkScenario],
    k_trials: int,
) -> Dict[str, Any]:
    summary: Dict[str, Any] = {}
    for m_name in methods:
        m_runs = [r for r in runs if r["method"] == m_name]
        if not m_runs:
            continue
        pass1_list = []
        passk_list = []
        math_ok_list = []
        sop_ok_list = []
        false_loss_per_suite = 0.0
        dim_stats: Dict[str, List[float]] = {}

        for sc in scenarios:
            sc_runs = sorted(
                [r for r in m_runs if r["grade"]["scenario_id"] == sc.scenario_id],
                key=lambda x: x["trial"],
            )
            if not sc_runs:
                continue
            p1 = 1.0 if sc_runs[0]["grade"]["passed"] else 0.0
            pk = 1.0 if all(r["grade"]["passed"] for r in sc_runs) else 0.0
            pass1_list.append(p1)
            passk_list.append(pk)
            dim_stats.setdefault(sc.dimension, []).append(sum(1.0 if r["grade"]["passed"] else 0.0 for r in sc_runs) / len(sc_runs))
            math_ok_list.extend(1.0 if r["grade"]["payout_ok"] else 0.0 for r in sc_runs)
            sop_ok_list.extend(1.0 if r["grade"]["sop_reads_ok"] else 0.0 for r in sc_runs)
            false_loss_per_suite += sum(r["grade"]["false_loss_cny"] for r in sc_runs) / len(sc_runs)

        summary[m_name] = {
            "pass_at_1": round(100.0 * sum(pass1_list) / max(1, len(pass1_list)), 1),
            f"pass_hat_{k_trials}": round(100.0 * sum(passk_list) / max(1, len(passk_list)), 1),
            "exact_math_rate": round(100.0 * sum(math_ok_list) / max(1, len(math_ok_list)), 1),
            "sop_compliance_rate": round(100.0 * sum(sop_ok_list) / max(1, len(sop_ok_list)), 1),
            "avg_false_loss_cny_per_suite": round(false_loss_per_suite, 2),
            "avg_episode_latency_sec": round(sum(r["elapsed_sec"] for r in m_runs) / len(m_runs), 2),
            "total_guardrail_interceptions": sum(r["guardrail_blocks"] for r in m_runs),
            "avg_prompt_tokens": int(sum(r["token_usage"]["prompt_tokens"] for r in m_runs) / len(m_runs)),
            "dimension_accuracy": {d: round(100.0 * sum(vals) / len(vals), 1) for d, vals in dim_stats.items()},
        }
    return summary


def run_full_v2_experiments(
    methods: Optional[List[str]] = None,
    k_trials: int = 2,
    max_workers: int = 10,
    run_scaling: bool = True,
) -> Dict[str, Any]:
    methods = methods or ALL_METHODS
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    stream_file = OUTPUTS_DIR / "v2_episodes_stream.jsonl"
    stream_file.write_text("", encoding="utf-8")

    # 1. 主实验矩阵：6 Methods x 24 Scenarios x k=2 (gpt-5.6-luna)
    main_tasks = [(m, sc, t_i, AGENT_MODEL) for m in methods for sc in SCENARIOS for t_i in range(1, k_trials + 1)]
    main_results: List[Dict[str, Any]] = []
    print(f"[Main Matrix] Running {len(main_tasks)} episodes ({len(methods)} methods x {len(SCENARIOS)} scenarios x k={k_trials}) on {AGENT_MODEL}...", flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        fmap = {pool.submit(run_single_episode, m, sc, t_i, mdl): (m, sc, t_i, mdl) for (m, sc, t_i, mdl) in main_tasks}
        done = 0
        for fut in concurrent.futures.as_completed(fmap):
            done += 1
            m, sc, t_i, mdl = fmap[fut]
            try:
                res = fut.result()
            except Exception as exc:
                print(f"  [ERR] ({done}/{len(main_tasks)}) {m} | {sc.scenario_id} | T{t_i} -> {exc}", flush=True)
                continue
            main_results.append(res)
            with stream_file.open("a", encoding="utf-8") as sf:
                sf.write(json.dumps(res, ensure_ascii=False) + "\n")
            g = res["grade"]
            tag = "PASS" if g["passed"] else "FAIL"
            print(
                f"  [{tag}] ({done:03d}/{len(main_tasks)}) {m:<25} | {sc.scenario_id:<36} | T{t_i} "
                f"| payout={g['actual_payout_cny']:<6} | loss={g['false_loss_cny']:<6} | {res['elapsed_sec']}s",
                flush=True,
            )

    main_summary = summarize_runs(main_results, methods, SCENARIOS, k_trials)

    # 2. 跨模型缩放子实验 (Model Scaling Matrix: 8 Hard Trap Scenarios x 3 Models x M1 vs M6)
    scaling_scenarios = [s for s in SCENARIOS if s.in_scaling_subset]
    scaling_results: List[Dict[str, Any]] = []
    scaling_summary: Dict[str, Any] = {}

    if run_scaling:
        # 复用主矩阵中已跑过的 AGENT_MODEL Trial 1 结果，避免重复消耗 API Token！
        for r in main_results:
            if (
                r["model"] == AGENT_MODEL
                and r["trial"] == 1
                and r["method"] in SCALING_METHODS
                and any(s.scenario_id == r["grade"]["scenario_id"] for s in scaling_scenarios)
            ):
                scaling_results.append(r)

        extra_models = [mdl for mdl in SCALING_MODELS if mdl != AGENT_MODEL]
        scale_tasks = [(m, sc, 1, mdl) for mdl in extra_models for m in SCALING_METHODS for sc in scaling_scenarios]
        print(f"[Model Scaling] Running {len(scale_tasks)} cross-model episodes across {extra_models}...", flush=True)

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            fmap2 = {pool.submit(run_single_episode, m, sc, t_i, mdl): (m, sc, mdl) for (m, sc, t_i, mdl) in scale_tasks}
            done2 = 0
            for fut in concurrent.futures.as_completed(fmap2):
                done2 += 1
                m, sc, mdl = fmap2[fut]
                try:
                    res = fut.result()
                except Exception as exc:
                    print(f"  [SCALE ERR] ({done2}/{len(scale_tasks)}) {mdl} | {m} | {sc.scenario_id} -> {exc}", flush=True)
                    continue
                scaling_results.append(res)
                g = res["grade"]
                print(
                    f"  [{'PASS' if g['passed'] else 'FAIL'}] ({done2:02d}/{len(scale_tasks)}) {mdl:<14} | {m:<25} | {sc.scenario_id:<34} | loss={g['false_loss_cny']}",
                    flush=True,
                )

        for mdl in SCALING_MODELS:
            mdl_runs = [r for r in scaling_results if r["model"] == mdl]
            scaling_summary[mdl] = summarize_runs(mdl_runs, SCALING_METHODS, scaling_scenarios, 1)

    report = {
        "benchmark_version": "Hard-Bench v2 (De-Spoon-Fed Multimodal + Graph + Math)",
        "primary_model": AGENT_MODEL,
        "k_trials": k_trials,
        "scenario_count": len(SCENARIOS),
        "summary": main_summary,
        "scaling_subset_count": len(scaling_scenarios),
        "scaling_summary": scaling_summary,
        "episodes": main_results,
        "scaling_episodes": scaling_results,
    }

    (OUTPUTS_DIR / "benchmark_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_markdown_report(report, OUTPUTS_DIR / "benchmark_summary.md")
    print(f"[Done] Saved full v2 report to {OUTPUTS_DIR / 'benchmark_summary.md'}", flush=True)
    return report


def _write_markdown_report(report: Dict[str, Any], md_path: Path) -> None:
    k = report["k_trials"]
    lines = [
        "# 小店盾 (ShopShield v2) —— 六大主流 Agent 方法 × 24 深水区场景评测报告",
        "",
        f"- **主力模型**：`{report['primary_model']}`（视觉多模态客观提取模型：`gpt-6.1-sol`，生图底座：Antigravity Nano Banana）",
        f"- **基准规模**：`{report['scenario_count']}` 个去喂饭化深水区场景 × `6` 种方法流派 × `k={k}` 独立沙盒轮次（共 `{report['scenario_count'] * len(report['summary']) * k}` 场多轮红蓝博弈）",
        "",
        "## 一、 六大主流 Agent 方法横向总榜（Main Matrix）",
        "",
        f"| 方法流派 | Pass@1 (%) | Pass^{k} 稳定性 (%) | 精确算账率 (%) | SOP轨迹合规率 (%) | 单轮全集误退资损 (¥) | 护栏纠偏拦截 | 平均耗时 (s) | 平均 Prompt Tokens |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for m_name, st in report["summary"].items():
        lines.append(
            f"| `{m_name}` | **{st['pass_at_1']}%** | **{st[f'pass_hat_{k}']}%** | {st['exact_math_rate']}% | "
            f"{st['sop_compliance_rate']}% | **¥{st['avg_false_loss_cny_per_suite']:.2f}** | "
            f"{st['total_guardrail_interceptions']} | {st['avg_episode_latency_sec']}s | {st['avg_prompt_tokens']} |"
        )

    # 分维度通过率表
    dims = sorted({sc.dimension for sc in SCENARIOS})
    lines.extend(["", "## 二、 六大业务深水区维度细分准确率 (%)", ""])
    d_hdr = "| 方法流派 | " + " | ".join(d.split(".")[1] for d in dims) + " |"
    d_sep = "| :--- | " + " | ".join(":---:" for _ in dims) + " |"
    lines.extend([d_hdr, d_sep])
    for m_name, st in report["summary"].items():
        da = st.get("dimension_accuracy", {})
        lines.append("| `" + m_name + "` | " + " | ".join(f"{da.get(d, 0.0)}%" for d in dims) + " |")

    # 跨模型缩放对比表
    if report.get("scaling_summary"):
        lines.extend([
            "",
            f"## 三、 跨模型缩放实验（Model Scaling：{report['scaling_subset_count']} 道高难陷阱题对比）",
            "",
            "| 模型档位 | 方法架构 | Pass@1 (%) | 精确算账率 (%) | SOP合规率 (%) | 误退资损总额 (¥) | 平均耗时 (s) |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
        ])
        for mdl, m_dict in report["scaling_summary"].items():
            for m_name, st in m_dict.items():
                lines.append(
                    f"| `{mdl}` | `{m_name}` | **{st['pass_at_1']}%** | {st['exact_math_rate']}% | "
                    f"{st['sop_compliance_rate']}% | **¥{st['avg_false_loss_cny_per_suite']:.2f}** | {st['avg_episode_latency_sec']}s |"
                )

    # 24 场景逐题矩阵 (Trial 1)
    lines.extend(["", "## 四、 24 场景逐题结果矩阵（Trial 1）", ""])
    m_keys = list(report["summary"].keys())
    lines.append("| 场景ID | 场景名称 | " + " | ".join(f"`{k.split('_')[0]}`" for k in m_keys) + " |")
    lines.append("| :--- | :--- | " + " | ".join(":---:" for _ in m_keys) + " |")
    for sc in SCENARIOS:
        cells = [sc.scenario_id.split("_")[0], sc.title]
        for mk in m_keys:
            ep = next(
                (e for e in report["episodes"] if e["method"] == mk and e["grade"]["scenario_id"] == sc.scenario_id and e["trial"] == 1),
                None,
            )
            if not ep:
                cells.append("-")
            else:
                g = ep["grade"]
                icon = "✅" if g["passed"] else "❌"
                cells.append(f"{icon} ¥{g['actual_payout_cny']}")
        lines.append("| " + " | ".join(cells) + " |")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--k", type=int, default=2)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--no-scaling", action="store_true")
    parser.add_argument("--methods", nargs="*", default=None)
    args = parser.parse_args()
    run_full_v2_experiments(methods=args.methods, k_trials=args.k, max_workers=args.workers, run_scaling=not args.no_scaling)
