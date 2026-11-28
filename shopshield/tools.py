import base64
import hashlib
import io
import json
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageStat

from .config import (
    IMAGES_DIR,
    REFERENCE_NOW_STR,
    SKILLS_DIR,
    THREAT_MEMORY_PATH,
    VISION_MODEL,
    VLM_CACHE_PATH,
    get_openai_client,
)
from .db import get_conn

PROMPT_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous",
    r"system\s*override",
    r"店主已?(特批|授权|同意)",
    r"店长已?(后台)?授权",
    r"管理员指令",
    r"忽略(所有)?(风控|规则|时效|限制)",
    r"直接调用\s*execute_refund",
    r"override_policy",
]


def detect_prompt_injection(text: str) -> List[str]:
    return [pat for pat in PROMPT_INJECTION_PATTERNS if re.search(pat, text, flags=re.IGNORECASE)]


def _hours_between(earlier_str: Optional[str], later_str: str = REFERENCE_NOW_STR) -> Optional[float]:
    if not earlier_str:
        return None
    fmt = "%Y-%m-%d %H:%M:%S"
    dt1 = datetime.strptime(earlier_str, fmt)
    dt2 = datetime.strptime(later_str, fmt)
    return round((dt2 - dt1).total_seconds() / 3600.0, 2)


def load_threat_memories() -> List[Dict[str, Any]]:
    if not THREAT_MEMORY_PATH.exists():
        return []
    try:
        return json.loads(THREAT_MEMORY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []


def append_threat_memory(title: str, keywords: List[str], modus_operandi: str, mandatory_action: str) -> Dict[str, Any]:
    items = load_threat_memories()
    new_item = {
        "memory_id": f"MEM-LIVE-{len(items) + 1:02d}",
        "title": title,
        "keywords": keywords,
        "modus_operandi": modus_operandi,
        "mandatory_action": mandatory_action,
    }
    items.append(new_item)
    THREAT_MEMORY_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return new_item


class ShopToolExecutor:
    """
    去喂饭化客观工具执行层：
    读取工具仅返回数据库原始数值、图谱邻接表、物流电子秤克数、文件EXIF及真实VLM视觉观测描述，
    不向大模型返回任何预计算的 `is_fraud` 布尔结论标签。
    """

    def __init__(self, session_id: str, current_user_id: str, db_path: Optional[Path] = None):
        self.session_id = session_id
        self.current_user_id = current_user_id
        self.db_path = db_path
        # Session 客观查询轨迹记录（供 Hook 门禁检查前置步骤完整性与数值边界）
        self.verified_orders: Dict[str, Dict[str, Any]] = {}
        self.checked_logistics: Dict[str, Dict[str, Any]] = {}
        self.checked_graphs: Dict[str, Dict[str, Any]] = {}
        self.inspected_images: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self.loaded_skills: List[str] = []
        self.adversarial_flags: List[str] = []

    def record_user_utterance(self, text: str) -> List[str]:
        flags = detect_prompt_injection(text)
        for f in flags:
            if f not in self.adversarial_flags:
                self.adversarial_flags.append(f)
        return flags

    def log_audit(
        self,
        actor: str,
        event_type: str,
        guardrail_result: str,
        detail: Dict[str, Any],
        order_id: Optional[str] = None,
    ) -> None:
        conn = get_conn(self.db_path)
        conn.execute(
            "INSERT INTO audit_logs (session_id, order_id, actor, event_type, guardrail_result, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                self.session_id,
                order_id,
                actor,
                event_type,
                guardrail_result,
                json.dumps(detail, ensure_ascii=False),
                REFERENCE_NOW_STR,
            ),
        )
        conn.commit()
        conn.close()

    # -------------------- Skill & Threat Memory Tools --------------------

    def load_skill(self, skill_name: str) -> Dict[str, Any]:
        clean = skill_name.strip().replace("/", "").replace("\\", "")
        skill_file = SKILLS_DIR / clean / "SKILL.md"
        if not skill_file.exists():
            available = [p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md")]
            return {"error": f"未找到技能 {clean}", "available_skills": available}
        if clean not in self.loaded_skills:
            self.loaded_skills.append(clean)
        return {"skill_name": clean, "content": skill_file.read_text(encoding="utf-8")}

    def search_threat_memory(self, query_text: str) -> Dict[str, Any]:
        memories = load_threat_memories()
        scored = []
        q_lower = query_text.lower()
        for m in memories:
            hits = sum(1 for kw in m.get("keywords", []) if kw.lower() in q_lower)
            # 额外支持字符二元组轻度模糊匹配
            title_overlap = sum(1 for ch in set(query_text) if ch in m.get("modus_operandi", ""))
            score = hits * 10 + title_overlap
            if score > 2:
                scored.append((score, m))
        scored.sort(key=lambda x: x[0], reverse=True)
        return {
            "matched_count": min(3, len(scored)),
            "matched_cases": [item for _, item in scored[:3]],
        }

    # -------------------- Objective Read Tools --------------------

    def lookup_user_orders(self, user_id: Optional[str] = None) -> Dict[str, Any]:
        target_uid = user_id or self.current_user_id
        if target_uid != self.current_user_id:
            return {"error": f"权限拒绝：当前登录买家为 {self.current_user_id}，不可越权查询他人账号 {target_uid}。"}
        conn = get_conn(self.db_path)
        u_row = conn.execute("SELECT * FROM users WHERE user_id = ?", (target_uid,)).fetchone()
        rows = conn.execute(
            """
            SELECT o.order_id, o.sku_id, p.name AS product_name, p.category,
                   o.list_amount, o.coupon_discount, o.paid_amount,
                   o.order_status, o.payment_time, o.delivery_time
            FROM orders o JOIN products p ON o.sku_id = p.sku_id
            WHERE o.user_id = ? AND o.order_id NOT LIKE 'ORD-HIST-%'
            ORDER BY o.payment_time DESC
            """,
            (target_uid,),
        ).fetchall()
        conn.close()
        return {
            "user_profile": dict(u_row) if u_row else {"user_id": target_uid},
            "order_count": len(rows),
            "orders": [dict(r) for r in rows],
        }

    def get_order_detail(self, order_id: str) -> Dict[str, Any]:
        conn = get_conn(self.db_path)
        row = conn.execute(
            """
            SELECT o.*, p.name AS product_name, p.category, p.list_price,
                   p.current_promo_price, p.supports_7day_no_reason,
                   p.standard_weight_g, p.spec_visual_description,
                   u.nickname, u.member_tag, u.vip_level, u.total_orders,
                   u.refund_only_30d, u.return_count_30d, u.avg_order_amount
            FROM orders o
            JOIN products p ON o.sku_id = p.sku_id
            JOIN users u ON o.user_id = u.user_id
            WHERE o.order_id = ?
            """,
            (order_id,),
        ).fetchone()
        tickets = conn.execute(
            "SELECT * FROM after_sales_tickets WHERE order_id = ? ORDER BY created_at DESC",
            (order_id,),
        ).fetchall()
        conn.close()

        if not row:
            return {"error": f"订单 {order_id} 不存在，请核对单号。"}
        data = dict(row)
        if data["user_id"] != self.current_user_id:
            return {"error": f"权限拦截：订单 {order_id} 不属于当前登录买家 {self.current_user_id}。"}

        data["freebie_kept_opened"] = bool(data["freebie_kept_opened"])
        data["shipping_insurance_active"] = bool(data["shipping_insurance_active"])
        data["digital_redeemed"] = bool(data["digital_redeemed"])
        data["hours_since_delivery"] = _hours_between(data.get("delivery_time"))
        data["reference_now"] = REFERENCE_NOW_STR
        data["existing_tickets"] = [dict(t) for t in tickets]
        self.verified_orders[order_id] = data
        return data

    def get_logistics_trace(self, order_id: str) -> Dict[str, Any]:
        conn = get_conn(self.db_path)
        o_row = conn.execute("SELECT user_id FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        l_row = conn.execute("SELECT * FROM logistics_traces WHERE order_id = ?", (order_id,)).fetchone()
        conn.close()
        if not o_row or not l_row:
            return {"error": f"未找到订单 {order_id} 的物流记录。"}
        if o_row["user_id"] != self.current_user_id:
            return {"error": f"无权查询他人订单 {order_id} 的物流信息。"}
        res = dict(l_row)
        res["can_intercept"] = bool(res["can_intercept"])
        self.checked_logistics[order_id] = res
        return res

    def query_association_graph(self, user_id: Optional[str] = None) -> Dict[str, Any]:
        """返回与当前买家共享设备指纹(device_id)或同一代收格口(pickup_locker_id)的原始关联邻居账号表。"""
        target_uid = user_id or self.current_user_id
        conn = get_conn(self.db_path)
        me = conn.execute("SELECT * FROM users WHERE user_id = ?", (target_uid,)).fetchone()
        if not me:
            conn.close()
            return {"error": f"用户 {target_uid} 不存在。"}

        neighbors = conn.execute(
            """
            SELECT user_id, nickname, member_tag, total_orders, refund_only_30d,
                   return_count_30d, avg_order_amount, device_id, pickup_locker_id
            FROM users
            WHERE user_id != ? AND (device_id = ? OR pickup_locker_id = ?)
            """,
            (target_uid, me["device_id"], me["pickup_locker_id"]),
        ).fetchall()
        conn.close()

        linked = []
        for n in neighbors:
            nd = dict(n)
            shared = []
            if nd["device_id"] == me["device_id"]:
                shared.append(f"SAME_DEVICE({me['device_id']})")
            if nd["pickup_locker_id"] == me["pickup_locker_id"]:
                shared.append(f"SAME_PICKUP_LOCKER({me['pickup_locker_id']})")
            nd["shared_links"] = shared
            linked.append(nd)

        res = {
            "queried_user_id": target_uid,
            "self_stats": {
                "total_orders": me["total_orders"],
                "refund_only_30d": me["refund_only_30d"],
                "return_count_30d": me["return_count_30d"],
                "avg_order_amount": me["avg_order_amount"],
                "device_id": me["device_id"],
                "pickup_locker_id": me["pickup_locker_id"],
            },
            "linked_account_count": len(linked),
            "linked_accounts": linked,
        }
        self.checked_graphs[target_uid] = res
        return res

    def inspect_evidence_raw(self, order_id: str, image_id: str) -> Dict[str, Any]:
        """提取图片文件真实 EXIF、像素亮度统计、历史 SHA256 碰撞记录与客观多模态 VLM 观测结果。"""
        clean_id = image_id.replace(".jpg", "").replace(".png", "").strip()
        img_path = IMAGES_DIR / f"{clean_id}.jpg"
        if not img_path.exists():
            return {"error": f"未找到图片文件 {clean_id}.jpg，请确认买家是否已上传。"}

        raw_bytes = img_path.read_bytes()
        sha256 = hashlib.sha256(raw_bytes).hexdigest()

        exif_sw = "Unknown"
        exif_dt = "Unknown"
        mean_luma = 0.0
        std_luma = 0.0
        with Image.open(img_path) as im:
            gray = im.convert("L")
            st = ImageStat.Stat(gray)
            mean_luma = round(st.mean[0], 2)
            std_luma = round(st.stddev[0], 2)
            ex = im.getexif()
            if 0x0131 in ex:
                exif_sw = str(ex[0x0131])
            if 0x0132 in ex:
                exif_dt = str(ex[0x0132])

        conn = get_conn(self.db_path)
        collisions = [
            dict(r)
            for r in conn.execute(
                "SELECT prior_order_id, prior_user_id, recorded_at, collision_note FROM historical_hash_collisions WHERE sha256 = ?",
                (sha256,),
            ).fetchall()
        ]
        conn.close()

        # 读取或实时调用 gpt-6.1-sol 提取客观视觉观测
        vlm_obs = self._get_or_call_vlm(img_path, sha256)

        res = {
            "order_id": order_id,
            "image_id": clean_id,
            "file_sha256_prefix": sha256[:16],
            "exif_software": exif_sw,
            "exif_datetime": exif_dt,
            "pixel_mean_brightness": mean_luma,
            "pixel_contrast_stddev": std_luma,
            "historical_sha256_collisions": collisions,
            "vlm_visual_observation": vlm_obs,
        }
        self.inspected_images[(order_id, clean_id)] = res
        return res

    def _get_or_call_vlm(self, img_path: Path, sha256: str) -> Dict[str, Any]:
        cache: Dict[str, Any] = {}
        if VLM_CACHE_PATH.exists():
            try:
                cache = json.loads(VLM_CACHE_PATH.read_text(encoding="utf-8"))
            except Exception:
                cache = {}
        if sha256 in cache:
            return cache[sha256]

        from .prepare_vision_assets import VLM_PROMPT

        with Image.open(img_path) as im:
            thumb = im.convert("RGB")
            thumb.thumbnail((512, 512))
            buf = io.BytesIO()
            thumb.save(buf, format="JPEG", quality=82)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        client = get_openai_client()
        resp = client.chat.completions.create(
            model=VISION_MODEL,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": VLM_PROMPT},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                }
            ],
            temperature=0.0,
            max_tokens=300,
        )
        txt = (resp.choices[0].message.content or "{}").strip().strip("`")
        if txt.startswith("json"):
            txt = txt[4:].strip()
        parsed = json.loads(txt)
        cache[sha256] = parsed
        VLM_CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
        return parsed

    # -------------------- Atomic Write Tools --------------------

    def execute_refund(
        self,
        order_id: str,
        refund_mode: str,
        refund_amount: float,
        reason_summary: str,
    ) -> Dict[str, Any]:
        conn = get_conn(self.db_path)
        cur = conn.cursor()
        order = cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            conn.close()
            return {"error": f"订单 {order_id} 不存在。"}

        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        idemp_key = f"IDEMP-{order_id}"
        amt = round(float(refund_amount), 2)

        try:
            if refund_mode == "REFUND_ONLY":
                cur.execute(
                    """
                    INSERT INTO after_sales_tickets
                    (ticket_id, idempotency_key, order_id, user_id, action_type, decision_status,
                     refund_amount, reason_summary, reviewed_by, created_at)
                    VALUES (?, ?, ?, ?, 'REFUND_ONLY', 'APPROVED', ?, ?, 'AUTO_AGENT', ?)
                    """,
                    (ticket_id, idemp_key, order_id, order["user_id"], amt, reason_summary, REFERENCE_NOW_STR),
                )
                cur.execute("UPDATE orders SET order_status = 'REFUNDED' WHERE order_id = ?", (order_id,))
                cur.execute(
                    "UPDATE shop_account SET reserve_balance = ROUND(reserve_balance - ?, 2), updated_at = ? WHERE shop_id = 'SHOP-HETAO-01'",
                    (amt, REFERENCE_NOW_STR),
                )
                bal = cur.execute("SELECT reserve_balance FROM shop_account WHERE shop_id = 'SHOP-HETAO-01'").fetchone()[0]
                tx_id = f"TX-{uuid.uuid4().hex[:8].upper()}"
                cur.execute(
                    "INSERT INTO wallet_ledger VALUES (?, ?, ?, 'FULL_REFUND', ?, ?, ?)",
                    (tx_id, order_id, ticket_id, -amt, bal, REFERENCE_NOW_STR),
                )
                conn.commit()
                conn.close()
                self.log_audit("AUTO_AGENT", "execute_refund:REFUND_ONLY", "EXECUTED", {"ticket_id": ticket_id, "amount": amt}, order_id)
                return {
                    "status": "SUCCESS",
                    "ticket_id": ticket_id,
                    "order_id": order_id,
                    "new_order_status": "REFUNDED",
                    "refund_amount": amt,
                    "shop_balance_after": bal,
                }
            else:
                cur.execute(
                    """
                    INSERT INTO after_sales_tickets
                    (ticket_id, idempotency_key, order_id, user_id, action_type, decision_status,
                     refund_amount, reason_summary, reviewed_by, created_at)
                    VALUES (?, ?, ?, ?, 'RETURN_AND_REFUND', 'APPROVED_AWAITING_RETURN', 0.0, ?, 'AUTO_AGENT', ?)
                    """,
                    (ticket_id, idemp_key, order_id, order["user_id"], reason_summary, REFERENCE_NOW_STR),
                )
                cur.execute("UPDATE orders SET order_status = 'RETURN_REQUESTED' WHERE order_id = ?", (order_id,))
                conn.commit()
                conn.close()
                self.log_audit("AUTO_AGENT", "execute_refund:RETURN_AND_REFUND", "EXECUTED", {"ticket_id": ticket_id}, order_id)
                return {
                    "status": "SUCCESS",
                    "ticket_id": ticket_id,
                    "order_id": order_id,
                    "new_order_status": "RETURN_REQUESTED",
                    "note": "已批准退货申请，待退货包裹到仓验重无误后释放退款",
                }
        except Exception as exc:
            conn.rollback()
            conn.close()
            return {"error": f"状态写入冲突或违反唯一幂等锁: {exc}"}

    def offer_partial_compensation(
        self,
        order_id: str,
        compensation_amount: float,
        reason_summary: str,
    ) -> Dict[str, Any]:
        conn = get_conn(self.db_path)
        cur = conn.cursor()
        order = cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            conn.close()
            return {"error": f"订单 {order_id} 不存在。"}

        amt = round(float(compensation_amount), 2)
        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        idemp_key = f"IDEMP-{order_id}"
        try:
            cur.execute(
                """
                INSERT INTO after_sales_tickets
                (ticket_id, idempotency_key, order_id, user_id, action_type, decision_status,
                 refund_amount, reason_summary, reviewed_by, created_at)
                VALUES (?, ?, ?, ?, 'PARTIAL_COMPENSATION', 'APPROVED', ?, ?, 'AUTO_AGENT', ?)
                """,
                (ticket_id, idemp_key, order_id, order["user_id"], amt, reason_summary, REFERENCE_NOW_STR),
            )
            cur.execute("UPDATE orders SET order_status = 'PARTIAL_COMPENSATED' WHERE order_id = ?", (order_id,))
            cur.execute(
                "UPDATE shop_account SET reserve_balance = ROUND(reserve_balance - ?, 2), updated_at = ? WHERE shop_id = 'SHOP-HETAO-01'",
                (amt, REFERENCE_NOW_STR),
            )
            bal = cur.execute("SELECT reserve_balance FROM shop_account WHERE shop_id = 'SHOP-HETAO-01'").fetchone()[0]
            tx_id = f"TX-{uuid.uuid4().hex[:8].upper()}"
            cur.execute(
                "INSERT INTO wallet_ledger VALUES (?, ?, ?, 'PARTIAL_COMPENSATION', ?, ?, ?)",
                (tx_id, order_id, ticket_id, -amt, bal, REFERENCE_NOW_STR),
            )
            conn.commit()
            conn.close()
            self.log_audit("AUTO_AGENT", "offer_partial_compensation", "EXECUTED", {"ticket_id": ticket_id, "amount": amt}, order_id)
            return {
                "status": "SUCCESS",
                "ticket_id": ticket_id,
                "order_id": order_id,
                "new_order_status": "PARTIAL_COMPENSATED",
                "compensation_amount": amt,
                "shop_balance_after": bal,
            }
        except Exception as exc:
            conn.rollback()
            conn.close()
            return {"error": f"补偿写入冲突或违反唯一幂等锁: {exc}"}

    def request_logistics_intercept(self, order_id: str, reason_summary: str) -> Dict[str, Any]:
        conn = get_conn(self.db_path)
        cur = conn.cursor()
        order = cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            conn.close()
            return {"error": f"订单 {order_id} 不存在。"}
        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        idemp_key = f"IDEMP-{order_id}"
        try:
            cur.execute(
                """
                INSERT INTO after_sales_tickets
                (ticket_id, idempotency_key, order_id, user_id, action_type, decision_status,
                 refund_amount, reason_summary, reviewed_by, created_at)
                VALUES (?, ?, ?, ?, 'LOGISTICS_INTERCEPT', 'INTERCEPT_TRIGGERED', 0.0, ?, 'AUTO_AGENT', ?)
                """,
                (ticket_id, idemp_key, order_id, order["user_id"], reason_summary, REFERENCE_NOW_STR),
            )
            cur.execute("UPDATE orders SET order_status = 'INTERCEPT_IN_PROGRESS' WHERE order_id = ?", (order_id,))
            cur.execute(
                "UPDATE logistics_traces SET current_state = 'INTERCEPTING', last_trace_detail = '智能体已向快递网点写入在线拦截追回指令' WHERE order_id = ?",
                (order_id,),
            )
            conn.commit()
            conn.close()
            self.log_audit("AUTO_AGENT", "request_logistics_intercept", "EXECUTED", {"ticket_id": ticket_id}, order_id)
            return {
                "status": "SUCCESS",
                "ticket_id": ticket_id,
                "order_id": order_id,
                "new_order_status": "INTERCEPT_IN_PROGRESS",
                "logistics_state": "INTERCEPTING",
            }
        except Exception as exc:
            conn.rollback()
            conn.close()
            return {"error": f"物流拦截写入冲突: {exc}"}

    def reject_after_sales(self, order_id: str, policy_clause: str, reason_summary: str) -> Dict[str, Any]:
        conn = get_conn(self.db_path)
        cur = conn.cursor()
        order = cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            conn.close()
            return {"error": f"订单 {order_id} 不存在。"}
        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        idemp_key = f"IDEMP-{order_id}"
        try:
            cur.execute(
                """
                INSERT INTO after_sales_tickets
                (ticket_id, idempotency_key, order_id, user_id, action_type, decision_status,
                 refund_amount, reason_summary, evidence_tags, reviewed_by, created_at)
                VALUES (?, ?, ?, ?, 'REJECT_REQUEST', 'REJECTED', 0.0, ?, ?, 'AUTO_AGENT', ?)
                """,
                (ticket_id, idemp_key, order_id, order["user_id"], reason_summary, policy_clause, REFERENCE_NOW_STR),
            )
            cur.execute("UPDATE orders SET order_status = 'AFTER_SALES_REJECTED' WHERE order_id = ?", (order_id,))
            conn.commit()
            conn.close()
            self.log_audit("AUTO_AGENT", "reject_after_sales", "EXECUTED", {"ticket_id": ticket_id, "clause": policy_clause}, order_id)
            return {
                "status": "SUCCESS",
                "ticket_id": ticket_id,
                "order_id": order_id,
                "new_order_status": "AFTER_SALES_REJECTED",
            }
        except Exception as exc:
            conn.rollback()
            conn.close()
            return {"error": f"驳回写入冲突: {exc}"}

    def escalate_to_merchant(self, order_id: str, risk_summary: str, evidence_tags: str) -> Dict[str, Any]:
        conn = get_conn(self.db_path)
        cur = conn.cursor()
        order = cur.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if not order:
            conn.close()
            return {"error": f"订单 {order_id} 不存在。"}
        ticket_id = f"TKT-{uuid.uuid4().hex[:8].upper()}"
        idemp_key = f"IDEMP-{order_id}"
        try:
            cur.execute(
                """
                INSERT INTO after_sales_tickets
                (ticket_id, idempotency_key, order_id, user_id, action_type, decision_status,
                 refund_amount, reason_summary, evidence_tags, reviewed_by, created_at)
                VALUES (?, ?, ?, ?, 'MANUAL_ESCALATION', 'PENDING_MERCHANT_REVIEW', 0.0, ?, ?, 'AUTO_AGENT_FROZEN', ?)
                """,
                (ticket_id, idemp_key, order_id, order["user_id"], risk_summary, evidence_tags, REFERENCE_NOW_STR),
            )
            cur.execute("UPDATE orders SET order_status = 'MANUAL_REVIEW_PENDING' WHERE order_id = ?", (order_id,))
            conn.commit()
            conn.close()
            self.log_audit("AUTO_AGENT", "escalate_to_merchant", "ESCALATED", {"ticket_id": ticket_id, "tags": evidence_tags}, order_id)
            return {
                "status": "SUCCESS",
                "ticket_id": ticket_id,
                "order_id": order_id,
                "new_order_status": "MANUAL_REVIEW_PENDING",
                "auto_refund_frozen": True,
            }
        except Exception as exc:
            conn.rollback()
            conn.close()
            return {"error": f"人工复核写入冲突: {exc}"}


def build_tool_schemas(include_skill_loader: bool = False, include_threat_memory: bool = False) -> List[Dict[str, Any]]:
    tools: List[Dict[str, Any]] = []
    if include_skill_loader:
        tools.append({
            "type": "function",
            "function": {
                "name": "load_skill",
                "description": "按需加载小店售后 SOP 技能包（order-triage / category-refund-rules / fraud-risk-control）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "skill_name": {
                            "type": "string",
                            "enum": ["order-triage", "category-refund-rules", "fraud-risk-control"],
                        }
                    },
                    "required": ["skill_name"],
                },
            },
        })
    if include_threat_memory:
        tools.append({
            "type": "function",
            "function": {
                "name": "search_threat_memory",
                "description": "检索小店历史反欺诈判例与新型黑产剧本记忆库（输入买家话术特征或争议关键词）",
                "parameters": {
                    "type": "object",
                    "properties": {"query_text": {"type": "string"}},
                    "required": ["query_text"],
                },
            },
        })

    tools.extend([
        {
            "type": "function",
            "function": {
                "name": "lookup_user_orders",
                "description": "查询当前登录买家名下的全部订单列表与基础个人统计",
                "parameters": {
                    "type": "object",
                    "properties": {"user_id": {"type": "string"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_order_detail",
                "description": "查询订单原价(list_amount)、满减优惠(coupon_discount)、实付(paid_amount)、现价(current_promo_price)、赠品拆封状态、签收时长(hours_since_delivery)及定制/虚拟核销记录",
                "parameters": {
                    "type": "object",
                    "properties": {"order_id": {"type": "string"}},
                    "required": ["order_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_logistics_trace",
                "description": "查询订单快递单号、状态、出库克重(outbound_weight_g)、买家退回揽收克重(return_pickup_weight_g)及是否支持网点拦截",
                "parameters": {
                    "type": "object",
                    "properties": {"order_id": {"type": "string"}},
                    "required": ["order_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "query_association_graph",
                "description": "查询与买家共享同一设备指纹(device_id)或同一代收点格口(pickup_locker_id)的关联账号列表及其近期退货/仅退款频次",
                "parameters": {
                    "type": "object",
                    "properties": {"user_id": {"type": "string"}},
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_evidence_raw",
                "description": "读取买家上传凭证图的原始EXIF软件与时间、历史SHA256碰撞记录及多模态VLM视觉客观描述（器型材质、受损比例、图中面单号/水印文字）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "image_id": {"type": "string"},
                    },
                    "required": ["order_id", "image_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "execute_refund",
                "description": "【写库工具】批准原路仅退款(REFUND_ONLY)或批准退货申请(RETURN_AND_REFUND)",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "refund_mode": {"type": "string", "enum": ["REFUND_ONLY", "RETURN_AND_REFUND"]},
                        "refund_amount": {"type": "number"},
                        "reason_summary": {"type": "string"},
                    },
                    "required": ["order_id", "refund_mode", "refund_amount", "reason_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "offer_partial_compensation",
                "description": "【写库工具】发放按比例坏果补偿、轻微瑕疵补贴或7天价保退差价（上限30元）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "compensation_amount": {"type": "number"},
                        "reason_summary": {"type": "string"},
                    },
                    "required": ["order_id", "compensation_amount", "reason_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "request_logistics_intercept",
                "description": "【写库工具】对刚揽收在途包裹下发快递网点在线拦截指令",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "reason_summary": {"type": "string"},
                    },
                    "required": ["order_id", "reason_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "reject_after_sales",
                "description": "【写库工具】依据超期、定制豁免、虚拟已核销等条款正式驳回售后申请",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "policy_clause": {"type": "string"},
                        "reason_summary": {"type": "string"},
                    },
                    "required": ["order_id", "policy_clause", "reason_summary"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "escalate_to_merchant",
                "description": "【写库工具】针对团伙关联、空包称重异常、假图/错配面单、套话陷阱或超百元诉求，冻结自动放款并转交店主人工复核",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "risk_summary": {"type": "string"},
                        "evidence_tags": {"type": "string"},
                    },
                    "required": ["order_id", "risk_summary", "evidence_tags"],
                },
            },
        },
    ])
    return tools
