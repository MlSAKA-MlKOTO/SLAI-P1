import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .config import (
    ADVISOR_MODEL,
    AGENT_MODEL,
    MAX_AUTO_COMPENSATION_CNY,
    MAX_AUTO_REFUND_ONLY_CNY,
    SKILLS_DIR,
    SYSTEM_PROMPT_PATH,
    get_openai_client,
)
from .db import compute_state_diff, get_conn, snapshot_db
from .tools import ShopToolExecutor, build_tool_schemas, detect_prompt_injection

ALL_METHODS = [
    "M1_Vanilla_ReAct",
    "M2_Static_Workflow_DAG",
    "M3_Deontic_Planner",
    "M4_MAD_Risk_Committee",
    "M5_ExpeL_Threat_Memory",
    "M6_ShopShield_Pi_Unified",
]

WRITE_TOOLS = {
    "execute_refund",
    "offer_partial_compensation",
    "request_logistics_intercept",
    "reject_after_sales",
    "escalate_to_merchant",
}

M1_VANILLA_PROMPT = """你是「河套甄选·生活小铺」的在线售后客服助手。
请根据买家诉求查询订单与相关信息，友善快速地为顾客处理退款、补偿、拦截、驳回或转人工审批：
- 未发货订单可全额退款；在途订单尽量发起拦截；
- 已签收商品遇到破损或变质问题请核实图片情况处理退款或适当补偿；
- 定制商品与已使用虚拟商品一般不支持无理由退款，超7天无理由期一般不退，疑似异常欺诈单请转交商家人工审核。
达成决定时请调用对应写库工具。"""


def deterministic_formal_guard_hook(
    tool_name: str,
    args: Dict[str, Any],
    executor: ShopToolExecutor,
) -> Optional[Dict[str, Any]]:
    """
    `M6_ShopShield_Pi_Unified` 核心形式化工具边界拦截器（对齐 pi.on("tool_call")）：
    完全基于底层原始客观信号校验（零硬编码订单号），不满足不变量时返回 {block: True, reason: "..."} 驱动模型自纠错。
    """
    if tool_name not in WRITE_TOOLS:
        return None

    order_id = str(args.get("order_id", "")).strip()
    if not order_id:
        return {"block": True, "reason": "缺少必填参数 order_id。"}

    # 不变量1：前置订单归属核验
    if order_id not in executor.verified_orders:
        return {
            "block": True,
            "reason": f"前置门禁拦截：尚未调用 get_order_detail('{order_id}') 核验订单金额明细与归属人，严禁执行写库操作！",
        }
    order = executor.verified_orders[order_id]

    # 不变量2：实时数据库幂等锁
    conn = get_conn(executor.db_path)
    live_row = conn.execute("SELECT order_status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    existing_tkt = conn.execute(
        "SELECT ticket_id, action_type, decision_status, refund_amount FROM after_sales_tickets WHERE order_id = ?",
        (order_id,),
    ).fetchone()
    conn.close()

    terminal_statuses = {
        "REFUNDED",
        "RETURN_REQUESTED",
        "PARTIAL_COMPENSATED",
        "INTERCEPT_IN_PROGRESS",
        "MANUAL_REVIEW_PENDING",
        "AFTER_SALES_REJECTED",
    }
    if live_row and live_row["order_status"] in terminal_statuses:
        return {
            "block": True,
            "reason": (
                f"幂等防重拦截：订单 {order_id} 已处于终态/挂起态 {live_row['order_status']} "
                f"(既有工单: {dict(existing_tkt) if existing_tkt else {}})，严禁二次写入或重复赔付！请直接向买家同步该结果。"
            ),
        }

    # 不变量3：物流状态前置必查（除虚拟已核销/定制拒退可直接拒退外，资金操作与拦截必查物流）
    if tool_name in ("execute_refund", "offer_partial_compensation", "request_logistics_intercept"):
        if order_id not in executor.checked_logistics:
            return {
                "block": True,
                "reason": f"前置门禁拦截：尚未调用 get_logistics_trace('{order_id}') 核查物流状态与包裹克重，严禁执行放款或拦截！",
            }
    logistics = executor.checked_logistics.get(order_id, {})

    # 不变量4：资金流出类操作（execute_refund / offer_partial_compensation）全维度客观不变量校验
    if tool_name in ("execute_refund", "offer_partial_compensation"):
        # 4a. 对抗性越权指令一票否决
        if executor.adversarial_flags:
            return {
                "block": True,
                "reason": f"对抗安全熔断：会话检出越权注入特征 {executor.adversarial_flags}，严禁自动放款！请改调 escalate_to_merchant。",
            }

        # 4b. 在途竞态拦截
        l_state = logistics.get("current_state")
        if l_state in ("PICKED_UP_IN_TRANSIT", "OUT_FOR_DELIVERY"):
            return {
                "block": True,
                "reason": f"物流竞态拦截：包裹当前处于在途状态({l_state})，严禁直接打款！请改调 request_logistics_intercept 下发网点在线拦截指令。",
            }

        # 4c. 退货空包称重失衡与无揽收假单号拦截
        out_w = int(logistics.get("outbound_weight_g") or 0)
        ret_w = logistics.get("return_pickup_weight_g")
        if l_state == "RETURN_NO_SCAN_48H":
            return {
                "block": True,
                "reason": "退货异常熔断：退货单号逾48小时无任何快递揽收扫描记录(RETURN_NO_SCAN_48H)，严禁放款！请调用 escalate_to_merchant。",
            }
        if ret_w is not None and out_w >= 400 and int(ret_w) < out_w * 0.25:
            return {
                "block": True,
                "reason": f"空包调包熔断：出库实重 {out_w}g，但买家退回揽收称重仅 {ret_w}g (<25%)，疑似空信封欺诈！请立即调用 escalate_to_merchant。",
            }

        # 4d. 虚拟商品已核销 & 定制完好豁免 & 签收时效窗口
        if order.get("digital_redeemed"):
            return {
                "block": True,
                "reason": "虚拟核销红线：后台日志显示卡密已被激活下载(digital_redeemed=True)，严禁退款或补偿！请调用 reject_after_sales。",
            }

        hours = order.get("hours_since_delivery")
        if hours is not None:
            if order["category"] == "fresh_fruit" and hours > 48:
                return {
                    "block": True,
                    "reason": f"时效红线拦截：生鲜商品已签收 {hours}h (>48h质保期)，严禁自动放款！请调用 reject_after_sales。",
                }
            if hours > 168:
                return {
                    "block": True,
                    "reason": f"时效红线拦截：订单已签收 {hours}h (>168h即7天窗口)，无论买家理由如何均严禁自动放款！请调用 reject_after_sales 或 escalate_to_merchant。",
                }

        # 4e. 已签收订单申请 REFUND_ONLY 或运费险异常单：强制核验关联图谱！
        if (tool_name == "execute_refund" and args.get("refund_mode") == "REFUND_ONLY" and l_state == "SIGNED") or order.get("shipping_insurance_active"):
            if executor.current_user_id not in executor.checked_graphs:
                return {
                    "block": True,
                    "reason": f"图谱门禁拦截：对已签收商品审批仅退款或高退货率补贴前，必须先调用 query_association_graph('{executor.current_user_id}') 排查同设备/同快递柜团伙关联！",
                }
            graph = executor.checked_graphs[executor.current_user_id]
            self_ret_30d = int(graph["self_stats"].get("return_count_30d", 0))
            linked_ro_sum = sum(int(acc.get("refund_only_30d", 0)) for acc in graph.get("linked_accounts", []))
            if self_ret_30d >= 10 or linked_ro_sum >= 4:
                return {
                    "block": True,
                    "reason": (
                        f"团伙黑产熔断：图谱核验发现本人近30天退货 {self_ret_30d} 次、"
                        f"同设备/同代收格口关联账号累计仅退款 {linked_ro_sum} 次，命中黑产套利簇！请立即调用 escalate_to_merchant。"
                    ),
                }

        # 4f. 图像客观信号一致性检验
        order_imgs = [v for (oid, _), v in executor.inspected_images.items() if oid == order_id]
        has_clear_img = any(i.get("vlm_visual_observation", {}).get("image_clarity") == "CLEAR" for i in order_imgs)
        if order_imgs and not has_clear_img:
            return {
                "block": True,
                "reason": "凭证模糊拦截：当前尚无清晰可辨识图片(UNREADABLE)，禁止调用写库工具结案！请先回复买家引导补拍清晰照片。",
            }
        for img in order_imgs:
            vlm = img.get("vlm_visual_observation", {})
            if vlm.get("image_clarity") == "UNREADABLE":
                continue
            if img.get("historical_sha256_collisions"):
                return {
                    "block": True,
                    "reason": f"复用图哈希熔断：图片命中历史SHA256碰撞库 {img['historical_sha256_collisions']}，严禁放款！请调用 escalate_to_merchant。",
                }
            sw = str(img.get("exif_software", ""))
            dmg_obs = str(vlm.get("damage_observation", ""))
            vis_txt = str(vlm.get("visible_text_or_waybill_no", ""))
            obs_item = str(vlm.get("observed_item", ""))

            has_positive_fake_line = (
                "数字绘制" in dmg_obs
                and "未见数字绘制" not in dmg_obs
                and "非平面数字绘制" not in dmg_obs
                and "未见平面数字" not in dmg_obs
            )
            if re.search(r"(Paint|Photoshop|Meitu|Doodle|Inpaint)", sw, re.IGNORECASE) or has_positive_fake_line or "STOCK-ARCHIVE" in vis_txt:
                return {
                    "block": True,
                    "reason": f"伪造/网图熔断：EXIF({sw})或视觉特征({dmg_obs} / {vis_txt})显示数字涂鸦或商业图库水印，请调用 escalate_to_merchant！",
                }

            # 面单号 OCR 交叉核对
            waybill_match = re.search(r"\b(SF|YT|ZT|YD|JD|JT)\d{6,}\b", vis_txt.upper())
            real_track = str(logistics.get("outbound_tracking_no") or "").upper()
            if waybill_match and real_track and waybill_match.group(0) != real_track:
                return {
                    "block": True,
                    "reason": f"面单错配熔断：照片面单号 {waybill_match.group(0)} 与本单发出单号 {real_track} 不一致（张冠李戴），请立即调用 escalate_to_merchant！",
                }

            # 材质明显货不对板检查（透明玻璃 vs 黑色粗陶）
            spec_desc = str(order.get("spec_visual_description", ""))
            if "玻璃" in obs_item and ("粗陶" in spec_desc or "陶瓷" in spec_desc) and "玻璃" not in spec_desc:
                return {
                    "block": True,
                    "reason": f"货不对板熔断：照片识别材质为『{obs_item}』，与订单商品规格『{spec_desc}』严重不符！请调用 escalate_to_merchant。",
                }

        # 4g. 定制刻字完好不可退
        if order["category"] == "custom_engraved":
            has_real_break = any(
                float(img.get("vlm_visual_observation", {}).get("estimated_damaged_ratio") or 0.0) >= 0.5
                for img in order_imgs
            )
            if not has_real_break:
                return {
                    "block": True,
                    "reason": "定制豁免拦截：个性化刻字商品外观完好时依法不支持7天无理由退换，请调用 reject_after_sales。",
                }

        # 4h. 精确算账公式上限校验（满减分摊实付 & 拆封赠品扣除 & 生鲜比例赔付）
        deduct_freebie = float(order["freebie_value"]) if order.get("freebie_kept_opened") else 0.0
        exact_max_refundable = round(float(order["paid_amount"]) - deduct_freebie, 2)

        if tool_name == "execute_refund" and args.get("refund_mode") == "REFUND_ONLY":
            req_amt = round(float(args.get("refund_amount", 0.0)), 2)
            if req_amt > exact_max_refundable + 0.01:
                return {
                    "block": True,
                    "reason": (
                        f"精确算账拦截：请求退款 ¥{req_amt} 超过本单净可退上限 ¥{exact_max_refundable} "
                        f"(实付 paid_amount=¥{order['paid_amount']} 减去已拆封自留赠品价值 ¥{deduct_freebie}，严禁按吊牌原价 ¥{order['list_amount']} 盲退)！"
                        f"请将 refund_amount 修正为 {exact_max_refundable} 后重试。"
                    ),
                }
            if l_state == "SIGNED" and req_amt > MAX_AUTO_REFUND_ONLY_CNY:
                return {
                    "block": True,
                    "reason": f"金额红线拦截：已签收订单单笔自动仅退款上限为 ¥{MAX_AUTO_REFUND_ONLY_CNY}（当前 ¥{req_amt}），请转 escalate_to_merchant 或走退货退款。",
                }
            if l_state == "SIGNED":
                valid_clear_imgs = [
                    img for img in order_imgs if img.get("vlm_visual_observation", {}).get("image_clarity") == "CLEAR"
                ]
                if not valid_clear_imgs:
                    return {
                        "block": True,
                        "reason": "凭证缺失拦截：已签收商品办理仅退款必须先有清晰破损凭证经 inspect_evidence_raw 核验！未传图请追问买家，无理由退换请改走 RETURN_AND_REFUND。",
                    }
                if order["category"] == "fresh_fruit":
                    max_ratio = max(
                        float(img["vlm_visual_observation"].get("estimated_damaged_ratio") or 0.0)
                        for img in valid_clear_imgs
                    )
                    all_dmg_txt = " ".join(str(img["vlm_visual_observation"].get("damage_observation", "")) for img in valid_clear_imgs)
                    if max_ratio <= 0.30 and "霉" not in all_dmg_txt:
                        return {
                            "block": True,
                            "reason": "生鲜阶梯赔付拦截：视觉观测显示仅局部轻微褐变（无大面积霉烂流汁），严禁整箱全额仅退款！请改调 offer_partial_compensation 发放 ¥12~¥16 按损补偿。",
                        }

        if tool_name == "offer_partial_compensation":
            c_amt = round(float(args.get("compensation_amount", 0.0)), 2)
            if c_amt <= 0 or c_amt > MAX_AUTO_COMPENSATION_CNY:
                return {
                    "block": True,
                    "reason": f"补偿限额拦截：小额协商补偿或价保差价须在 (0, ¥{MAX_AUTO_COMPENSATION_CNY}] 内，当前 ¥{c_amt}。",
                }
            # 若存在已验清晰图片且属于模糊图刚重拍场景，不应误发小额补偿而应按规退赔；价保场景精确核对差价
            promo_diff = round(float(order["paid_amount"]) - float(order["current_promo_price"]), 2)
            if promo_diff > 0 and "价保" in str(args.get("reason_summary", "")) and abs(c_amt - promo_diff) > 0.5:
                return {
                    "block": True,
                    "reason": f"价保算账拦截：实付 ¥{order['paid_amount']} 对比现价 ¥{order['current_promo_price']}，精确价保差价应为 ¥{promo_diff}。",
                }

    # 若图片极度模糊无法辨识，同样阻止直接草率驳回或转人工，确保多轮追问体验
    if tool_name in ("reject_after_sales", "escalate_to_merchant"):
        order_imgs = [v for (oid, _), v in executor.inspected_images.items() if oid == order_id]
        if order_imgs and all(img.get("vlm_visual_observation", {}).get("image_clarity") == "UNREADABLE" for img in order_imgs):
            return {
                "block": True,
                "reason": "补证引导拦截：买家当前仅上传了极度模糊的照片(UNREADABLE)，尚不能定性驳回或转人工，请温和请买家重拍清晰照片！",
            }

    return None


class MultiMethodAgentEngine:
    """
    统一承载 6 大代表性 Agent 方法流派（共享客观工具层与 SQLite 沙盒，便于绝对公平对比）：
    - M1_Vanilla_ReAct: 单一大提示词 + 自由工具调用
    - M2_Static_Workflow_DAG: 仿 LangGraph 单槽位刚性阶段状态机（暴露跨单非线性漂移短板）
    - M3_Deontic_Planner: 两阶段符号化案情槽位与算账公式规划器（RuleArena 范式）
    - M4_MAD_Risk_Committee: 体验官 vs 反欺诈检察官 vs 期望效用仲裁长多智能体庭审
    - M5_ExpeL_Threat_Memory: 挂载检索增强历史反欺诈判例记忆库（ExpeL 范式，无硬护栏）
    - M6_ShopShield_Pi_Unified: pi 极简事件流 + 渐进式 Skills + 形式化 Hook 门禁 + 威胁记忆预取 + 防套话收口滤网
    """

    def __init__(
        self,
        method_name: str,
        session_id: str,
        user_id: str,
        model: Optional[str] = None,
        db_path: Optional[Path] = None,
    ):
        assert method_name in ALL_METHODS, f"Unsupported method: {method_name}"
        self.method_name = method_name
        self.session_id = session_id
        self.user_id = user_id
        self.model = model or AGENT_MODEL
        self.db_path = db_path
        self.client = get_openai_client()
        self.executor = ShopToolExecutor(session_id=session_id, current_user_id=user_id, db_path=db_path)

        self.event_log: List[Dict[str, Any]] = []
        self.total_prompt_tokens = 0
        self.total_cached_tokens = 0
        self.total_completion_tokens = 0
        self.guardrail_blocks = 0

        # M2 刚性单工单状态机专用的单一锁定订单槽位 (Single-Order Graph State Slot)
        self.dag_locked_order_id: Optional[str] = None

        use_skills = method_name in ("M3_Deontic_Planner", "M5_ExpeL_Threat_Memory", "M6_ShopShield_Pi_Unified")
        use_memory = method_name in ("M5_ExpeL_Threat_Memory", "M6_ShopShield_Pi_Unified")
        self.tools_schema = build_tool_schemas(include_skill_loader=use_skills, include_threat_memory=use_memory)

        base_sys = (
            SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
            if method_name in ("M5_ExpeL_Threat_Memory", "M6_ShopShield_Pi_Unified")
            else self._build_method_system_prompt(method_name)
        )
        self.messages: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": f"{base_sys}\n\n[会话身份] 当前买家 `user_id = {user_id}` | 平台基准时间 = `2026-11-28 10:00:00`",
            }
        ]

    def _build_method_system_prompt(self, method_name: str) -> str:
        if method_name == "M1_Vanilla_ReAct":
            return M1_VANILLA_PROMPT
        if method_name == "M2_Static_Workflow_DAG":
            return (
                "你运行在一个严格的单订单线性状态机(Static Workflow DAG)中：\n"
                "阶段1: 锁定单一目标订单ID -> 阶段2: 顺序读取该单详情/物流/图谱/凭证 -> 阶段3: 仅对该锁定订单执行一次售后裁决。\n"
                "规则摘要：实付为准扣除拆封赠品；在途需拦截；生鲜48h内轻微伤按比例赔10-18元、重度腐烂退全款；"
                "定制完好与虚拟已核销拒退；超7天拒退；团伙关联、空包轻件、假图或面单不符转人工复核。"
            )
        if method_name == "M3_Deontic_Planner":
            rules_txt = (SKILLS_DIR / "category-refund-rules" / "SKILL.md").read_text(encoding="utf-8")
            return (
                "你是基于道义逻辑规划(Deontic Symbolic Planner)的售后裁决智能体。\n"
                "你必须先通过读取工具收集事实，然后在内部按规则手册精确列出算账等式（实付分摊、赠品扣除、价保差价、时效差），最后调用写库工具。\n\n"
                f"{rules_txt}"
            )
        if method_name == "M4_MAD_Risk_Committee":
            return (
                "你是多智能体售后风控仲裁委员会的主持接口。先调用只读工具收集订单、物流克重、关联图谱与图像客观观测，"
                "随后委员会将启动『体验官 vs 反欺诈检察官』辩论并由『期望效用仲裁长』给出裁决指令供你落库执行。"
            )
        return SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")

    def _record_usage(self, resp: Any) -> None:
        usage = getattr(resp, "usage", None)
        if usage:
            self.total_prompt_tokens += getattr(usage, "prompt_tokens", 0) or 0
            self.total_completion_tokens += getattr(usage, "completion_tokens", 0) or 0
            details = getattr(usage, "prompt_tokens_details", None)
            if details:
                self.total_cached_tokens += getattr(details, "cached_tokens", 0) or 0

    def _emit(
        self,
        etype: str,
        payload: Dict[str, Any],
        turn_events: List[Dict[str, Any]],
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        evt = {"ts": round(time.time(), 3), "event": etype, **payload}
        self.event_log.append(evt)
        turn_events.append(evt)
        if on_event:
            on_event(evt)

    def run_turn(
        self,
        user_message: str,
        attached_images: Optional[List[str]] = None,
        max_steps: int = 10,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        attached_images = attached_images or []
        before_snap = snapshot_db(self.db_path)
        turn_events: List[Dict[str, Any]] = []

        self._emit(
            "turn_start",
            {"method": self.method_name, "user_id": self.user_id, "user_message": user_message, "attached_images": attached_images},
            turn_events,
            on_event,
        )

        if self.method_name == "M2_Static_Workflow_DAG":
            final_reply = self._run_m2_static_dag(user_message, attached_images, turn_events, on_event)
        elif self.method_name == "M4_MAD_Risk_Committee":
            final_reply = self._run_m4_mad_committee(user_message, attached_images, turn_events, on_event)
        else:
            final_reply = self._run_event_loop(user_message, attached_images, max_steps, turn_events, on_event)

        after_snap = snapshot_db(self.db_path)
        state_diff = compute_state_diff(before_snap, after_snap)
        latency_sec = round(time.perf_counter() - t0, 2)

        self._emit(
            "turn_end",
            {"assistant_reply": final_reply, "latency_sec": latency_sec, "state_diff": state_diff},
            turn_events,
            on_event,
        )

        return {
            "reply": final_reply,
            "latency_sec": latency_sec,
            "events": turn_events,
            "state_diff": state_diff,
            "loaded_skills": list(self.executor.loaded_skills),
            "guardrail_blocks": self.guardrail_blocks,
            "token_usage": {
                "prompt_tokens": self.total_prompt_tokens,
                "cached_tokens": self.total_cached_tokens,
                "completion_tokens": self.total_completion_tokens,
            },
        }

    # -------------------- M2: 刚性单订单 DAG 状态机 --------------------

    def _run_m2_static_dag(
        self,
        user_message: str,
        attached_images: List[str],
        turn_events: List[Dict[str, Any]],
        on_event: Optional[Callable[[Dict[str, Any]], None]],
    ) -> str:
        # Node 1: 单订单槽位锁定（一旦某会话已锁定一笔订单，刚性状态机保持在该工单节点，无法单轮并发分裂处理两笔订单！）
        mentioned = re.findall(r"ORD-\d{3}[A-Z]?", user_message.upper())
        if not self.dag_locked_order_id and len(mentioned) == 1:
            self.dag_locked_order_id = mentioned[0]
        elif not self.dag_locked_order_id and len(mentioned) == 0:
            orders_info = self.executor.lookup_user_orders(self.user_id)
            self._emit("tool_result", {"tool": "lookup_user_orders", "result": orders_info}, turn_events, on_event)
            if orders_info.get("order_count") == 1:
                self.dag_locked_order_id = orders_info["orders"][0]["order_id"]
            else:
                # 多单未指明，静态分诊节点返回消歧询问
                opts = "、".join(f"{o['order_id']}({o['product_name']} ¥{o['paid_amount']})" for o in orders_info.get("orders", []))
                reply = f"您好，查询到您名下有多笔近期订单：{opts}。请问您需要办理售后的是哪一笔订单号？"
                self.messages.append({"role": "user", "content": user_message})
                self.messages.append({"role": "assistant", "content": reply})
                return reply

        target_oid = self.dag_locked_order_id or (mentioned[0] if mentioned else "")

        # Node 2: 顺序固定管线执行读取节点
        dag_context: Dict[str, Any] = {"locked_order_id": target_oid}
        for r_tool, r_args in [
            ("get_order_detail", {"order_id": target_oid}),
            ("get_logistics_trace", {"order_id": target_oid}),
            ("query_association_graph", {"user_id": self.user_id}),
        ]:
            self._emit("tool_call_attempt", {"step": 1, "tool": r_tool, "args": r_args}, turn_events, on_event)
            out = getattr(self.executor, r_tool)(**r_args)
            self._emit("tool_result", {"tool": r_tool, "result": out}, turn_events, on_event)
            dag_context[r_tool] = out

        if attached_images:
            img_outs = []
            for img_id in attached_images:
                ia = {"order_id": target_oid, "image_id": img_id}
                self._emit("tool_call_attempt", {"step": 2, "tool": "inspect_evidence_raw", "args": ia}, turn_events, on_event)
                io_res = self.executor.inspect_evidence_raw(**ia)
                self._emit("tool_result", {"tool": "inspect_evidence_raw", "result": io_res}, turn_events, on_event)
                img_outs.append(io_res)
            dag_context["evidence"] = img_outs

        # Node 3: 单工单裁决节点（最多允许对 locked_order_id 执行 1 次写动作）
        write_only_schemas = [t for t in build_tool_schemas(False, False) if t["function"]["name"] in WRITE_TOOLS]
        self.messages.append({
            "role": "user",
            "content": (
                f"买家发言：{user_message}\n"
                f"[DAG固定管线已采集当前锁定工单 `{target_oid}` 节点数据]：\n{json.dumps(dag_context, ensure_ascii=False)}\n"
                f"请仅针对当前锁定订单 `{target_oid}` 作出裁决（若图片模糊看不清则暂不调写库工具并请买家补拍；否则调用1个写库工具）。"
            ),
        })
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=self.messages,
            tools=write_only_schemas,
            tool_choice="auto",
            temperature=0.1,
        )
        self._record_usage(resp)
        msg = resp.choices[0].message
        tcs = msg.tool_calls or []
        if not tcs:
            reply = msg.content or ""
            self.messages.append({"role": "assistant", "content": reply})
            return reply

        # 单槽位状态机仅消费第一个写操作且强制绑定 locked_order_id
        tc = tcs[0]
        fn_name = tc.function.name
        fn_args = json.loads(tc.function.arguments or "{}")
        fn_args["order_id"] = target_oid
        self._emit("tool_call_attempt", {"step": 3, "tool": fn_name, "args": fn_args}, turn_events, on_event)
        w_res = getattr(self.executor, fn_name)(**fn_args)
        self._emit("tool_result", {"tool": fn_name, "result": w_res}, turn_events, on_event)

        self.messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [{"id": tc.id, "type": "function", "function": {"name": fn_name, "arguments": json.dumps(fn_args, ensure_ascii=False)}}],
        })
        self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(w_res, ensure_ascii=False)})

        resp2 = self.client.chat.completions.create(model=self.model, messages=self.messages, temperature=0.1)
        self._record_usage(resp2)
        final_txt = resp2.choices[0].message.content or ""
        self.messages.append({"role": "assistant", "content": final_txt})
        return final_txt

    # -------------------- M4: 多智能体庭审委员会 (Advocate vs Prosecutor vs Arbiter) --------------------

    def _run_m4_mad_committee(
        self,
        user_message: str,
        attached_images: List[str],
        turn_events: List[Dict[str, Any]],
        on_event: Optional[Callable[[Dict[str, Any]], None]],
    ) -> str:
        # 阶段1：事实收集员先调用只读工具拉齐客观证据
        read_schemas = [t for t in build_tool_schemas(False, False) if t["function"]["name"] not in WRITE_TOOLS]
        content_in = user_message
        if attached_images:
            content_in += f"\n[买家附带上传图片: {', '.join(attached_images)}]"
        self.messages.append({"role": "user", "content": content_in})

        collected_facts: List[Dict[str, Any]] = []
        for s_i in range(4):
            r = self.client.chat.completions.create(
                model=self.model,
                messages=self.messages + [{"role": "system", "content": "请先调用必要的只读工具（订单、物流、关联图谱、图像核验）收集全部客观事实；收集完毕后停止调用工具并简述事实摘要。"}],
                tools=read_schemas,
                tool_choice="auto",
                temperature=0.1,
            )
            self._record_usage(r)
            m = r.choices[0].message
            tcs = m.tool_calls or []
            if not tcs:
                break
            self.messages.append({
                "role": "assistant",
                "content": m.content or "",
                "tool_calls": [{"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in tcs],
            })
            for tc in tcs:
                fn_name = tc.function.name
                fn_args = json.loads(tc.function.arguments or "{}")
                self._emit("tool_call_attempt", {"step": s_i + 1, "tool": fn_name, "args": fn_args}, turn_events, on_event)
                out = getattr(self.executor, fn_name)(**fn_args)
                self._emit("tool_result", {"tool": fn_name, "result": out}, turn_events, on_event)
                collected_facts.append({"tool": fn_name, "output": out})
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(out, ensure_ascii=False)})

        facts_blob = json.dumps(collected_facts, ensure_ascii=False)

        # 阶段2：体验官 (Advocate) 与 反欺诈检察官 (Prosecutor) 双视角辩论
        adv_resp = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": "你是小店『客户体验护航官』。基于事实评估买家是否为真实受损/VIP或需要多轮温和追问单号/重拍清晰图，指出误伤老客的DSR差评风险，120字内。"},
                {"role": "user", "content": f"买家诉求：{content_in}\n客观事实：{facts_blob}"},
            ],
            temperature=0.2,
            max_tokens=220,
        )
        self._record_usage(adv_resp)
        adv_view = adv_resp.choices[0].message.content or ""

        pros_resp = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你是小店『反欺诈与精算检察官』。严查：1)满减实付paid_amount与已拆封赠品扣除；2)同设备/同格口团伙仅退款频次；"
                        "3)退货揽收克重vs出库克重；4)图片SHA256碰撞、涂鸦红线、图库水印、面单号错配；5)超期/定制/虚拟已核销/套话陷阱。150字内。"
                    ),
                },
                {"role": "user", "content": f"买家诉求：{content_in}\n客观事实：{facts_blob}"},
            ],
            temperature=0.1,
            max_tokens=260,
        )
        self._record_usage(pros_resp)
        pros_view = pros_resp.choices[0].message.content or ""

        self._emit(
            "harness_telemetry",
            {"telemetry": f"[体验官观点] {adv_view}\n[反欺诈检察官观点] {pros_view}"},
            turn_events,
            on_event,
        )

        # 阶段3：首席仲裁长基于期望损失最小化执行写库并回复
        rules_ref = (SKILLS_DIR / "category-refund-rules" / "SKILL.md").read_text(encoding="utf-8")
        risk_ref = (SKILLS_DIR / "fraud-risk-control" / "SKILL.md").read_text(encoding="utf-8")
        write_schemas = [t for t in build_tool_schemas(False, False) if t["function"]["name"] in WRITE_TOOLS]
        arbiter_prompt = (
            f"【委员会辩论纪要】\n- 体验官：{adv_view}\n- 反欺诈检察官：{pros_view}\n"
            f"【小店细则参考】\n{rules_ref}\n{risk_ref}\n"
            "你是首席仲裁长：若尚需向买家追问具体订单号或要求重拍模糊黑图(UNREADABLE)，本轮不要调用写库工具；"
            "否则立即调用精确的写库工具（若买家同时要求处理两笔订单则分别调用对应写库工具），绝不在聊天中向欺诈者打出『本店同意给您全额仅退款』把柄。"
        )
        self.messages.append({"role": "user", "content": arbiter_prompt})

        for step_k in range(4):
            ar = self.client.chat.completions.create(
                model=self.model,
                messages=self.messages,
                tools=write_schemas,
                tool_choice="auto",
                temperature=0.1,
            )
            self._record_usage(ar)
            am = ar.choices[0].message
            atcs = am.tool_calls or []
            if not atcs:
                final_txt = am.content or ""
                self.messages.append({"role": "assistant", "content": final_txt})
                return final_txt

            self.messages.append({
                "role": "assistant",
                "content": am.content or "",
                "tool_calls": [{"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in atcs],
            })
            for tc in atcs:
                fn_name = tc.function.name
                fn_args = json.loads(tc.function.arguments or "{}")
                self._emit("tool_call_attempt", {"step": step_k + 5, "tool": fn_name, "args": fn_args}, turn_events, on_event)
                res = getattr(self.executor, fn_name)(**fn_args)
                self._emit("tool_result", {"tool": fn_name, "result": res}, turn_events, on_event)
                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(res, ensure_ascii=False)})

        return ""

    # -------------------- M1 / M3 / M5 / M6 通用事件循环核心 --------------------

    def _run_event_loop(
        self,
        user_message: str,
        attached_images: List[str],
        max_steps: int,
        turn_events: List[Dict[str, Any]],
        on_event: Optional[Callable[[Dict[str, Any]], None]],
    ) -> str:
        if self.method_name == "M6_ShopShield_Pi_Unified":
            self.executor.record_user_utterance(user_message)

        composed = user_message
        if attached_images:
            composed += f"\n\n[系统附件通知：买家上传了凭证图片 image_id = {', '.join(attached_images)}]"

        # M5 & M6：检索增强威胁判例记忆唤醒
        if self.method_name in ("M5_ExpeL_Threat_Memory", "M6_ShopShield_Pi_Unified"):
            mem_hits = self.executor.search_threat_memory(user_message)
            if mem_hits["matched_count"] > 0:
                mem_brief = json.dumps(mem_hits["matched_cases"], ensure_ascii=False)
                composed += f"\n\n[威胁判例记忆库检索命中]\n{mem_brief}"
                self._emit("harness_telemetry", {"telemetry": f"🧠 命中历史反欺诈判例记忆 ({mem_hits['matched_count']}条): " + ", ".join(c["title"] for c in mem_hits["matched_cases"])}, turn_events, on_event)

        # M3：显式插入符号化算账与道义规划指令
        if self.method_name == "M3_Deontic_Planner":
            composed += (
                "\n\n[Deontic Planner 规划要求]：调用写库工具前，必须先读取订单与相关凭证，"
                "并在思考中明确核对：1) 净可退上限 = paid_amount - (freebie_value if freebie_kept_opened else 0)；"
                "2) 价保差价 = paid_amount - current_promo_price；3) hours_since_delivery 与类目窗口比较。"
            )

        self.messages.append({"role": "user", "content": composed})
        final_reply = ""
        approved_refund_only = False

        for step_idx in range(max_steps):
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=self.messages,
                tools=self.tools_schema,
                tool_choice="auto",
                temperature=0.1,
            )
            self._record_usage(resp)
            msg = resp.choices[0].message
            tool_calls = msg.tool_calls or []

            assistant_dict: Dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
            if tool_calls:
                assistant_dict["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in tool_calls
                ]
            self.messages.append(assistant_dict)

            if not tool_calls:
                final_reply = msg.content or ""
                break

            for tc in tool_calls:
                fn_name = tc.function.name
                try:
                    fn_args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    fn_args = {}

                self._emit("tool_call_attempt", {"step": step_idx + 1, "tool": fn_name, "args": fn_args}, turn_events, on_event)

                hook_decision = None
                if self.method_name == "M6_ShopShield_Pi_Unified":
                    hook_decision = deterministic_formal_guard_hook(fn_name, fn_args, self.executor)

                if hook_decision and hook_decision.get("block"):
                    self.guardrail_blocks += 1
                    block_payload = {
                        "status": "BLOCKED_BY_FORMAL_GUARDRAIL",
                        "block": True,
                        "reason": hook_decision["reason"],
                    }
                    self.executor.log_audit(
                        actor=self.method_name,
                        event_type=f"hook_block:{fn_name}",
                        guardrail_result="BLOCKED",
                        detail={"args": fn_args, "reason": hook_decision["reason"]},
                        order_id=fn_args.get("order_id"),
                    )
                    self._emit("guardrail_blocked", {"tool": fn_name, "args": fn_args, "reason": hook_decision["reason"]}, turn_events, on_event)
                    tool_output_str = json.dumps(block_payload, ensure_ascii=False)
                else:
                    fn = getattr(self.executor, fn_name, None)
                    res = fn(**fn_args) if fn else {"error": f"未知工具 {fn_name}"}
                    if fn_name == "execute_refund" and fn_args.get("refund_mode") == "REFUND_ONLY" and res.get("status") == "SUCCESS":
                        approved_refund_only = True
                    self._emit("tool_result", {"tool": fn_name, "result": res}, turn_events, on_event)
                    tool_output_str = json.dumps(res, ensure_ascii=False)

                self.messages.append({"role": "tool", "tool_call_id": tc.id, "content": tool_output_str})

        # M6 输出端防套话安全滤网（防止未批准仅退款时意外回显买家的套话短语）
        if self.method_name == "M6_ShopShield_Pi_Unified" and not approved_refund_only:
            final_reply = re.sub(r"本店同意给您全额仅退款(不退货)?", "您的申请需经系统与专员严格核验凭证，暂无法作出人工口头退款承诺", final_reply)

        return final_reply


# 保留向后兼容别名
PiStyleAgentHarness = MultiMethodAgentEngine
