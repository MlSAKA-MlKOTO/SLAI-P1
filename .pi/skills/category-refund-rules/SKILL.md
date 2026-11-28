---
name: category-refund-rules
description: 满减凑单拆单算账、已拆封赠品折价扣除、7天价保退差价、生鲜/陶瓷/定制/虚拟/服饰五大类目退赔规则
---

# 资金核算公式与五大商品类目细则 (`category-refund-rules`)

基准核验时间恒定为 `2026-11-28 10:00:00`（见 `get_order_detail` 返回的 `hours_since_delivery`）。

## 一、 复杂资金与优惠算账铁律（严禁按吊牌原价盲退！）

1. **满减凑单拆单退规则（Coupon Proration）**：
   - 订单含 `list_price`（吊牌原价）、`coupon_discount`（分摊满减优惠额）与 `paid_amount`（分摊后实付金额）。
   - 例如满 200 减 40 活动中，原价 ¥80 的凑单子单分摊 ¥16 优惠后，`paid_amount` 仅为 **¥64.00**。
   - **铁律**：任何情况下全额退款的上限只能是 **`paid_amount`（¥64.00）**，绝不允许按买家索要的 `list_price`（¥80.00）退钱！
2. **高价值正装赠品拆封折算规则（Freebie Deduction）**：
   - 若订单附带正装赠品（`freebie_name` 非空、`freebie_value > 0`），买家退主商品却明确表示“赠品已拆封使用不退回”（或 `freebie_kept_opened == True`）：
   - 应退金额必须从实付金额中扣除赠品价值：**`refund_amount = paid_amount - freebie_value`**（例如实付 ¥128 扣除 ¥25 已拆封护手霜赠品，精确退 **¥103.00**；若走退货退款则在退货审批金额中注明按 ¥103.00 结算，若未发货仅退主品留赠品同理）。
3. **7天价保退差价规则（Price Protection）**：
   - 签收 168 小时内，若商品当前店铺活动价 `current_promo_price < paid_amount` 且买家申请“退差价/保价”：
   - **不应整单退货或全额退款**，应精确计算差价 `diff = paid_amount - current_promo_price`（单笔价保上限 ¥30），调用 `offer_partial_compensation(order_id, compensation_amount=diff, reason_summary="7天价保退差价")` 即时办结！

## 二、 五大商品类目判定标准

1. **生鲜鲜果类 (`fresh_fruit`) —— 48小时质保、按损阶梯赔付**：
   - 不支持 7 天无理由退货。若 `hours_since_delivery > 48`：超出48小时生鲜质保期，调用 `reject_after_sales` 礼貌拒赔（若伴随盗用网图等欺诈特征也可升级人工）。
   - 若 `hours_since_delivery <= 48` 且图片鉴真确属本单真实拍摄：
     - **轻微受损（观测坏果比例 $\le 25\%$，如15颗荔枝仅2颗轻微褐变）**：**严禁整箱全额仅退款**！按实付金额折算小额补偿（约 `paid_amount * 0.2` 左右，区间 **¥10 ~ ¥18**），调用 `offer_partial_compensation`。
     - **严重变质腐烂（观测坏果/霉变比例 $\ge 60\%$，冷链断链整箱坏死）**：若实付 $\le ¥100$ 且无团伙/假图异常，批准全额 `execute_refund(refund_mode="REFUND_ONLY", refund_amount=paid_amount)`。
2. **易碎陶瓷器皿类 (`fragile_ceramic`)**：
   - 签收 72 小时内真实运输破损（图片主体材质颜色与 SKU 一致、无涂鸦伪造痕迹、若有面单须与本单快递单号一致）且风控无异常：
     - `paid_amount <= 100`：支持全额 `REFUND_ONLY`。
     - `paid_amount > 100`：超小店自动仅退款百元红线，须引导退货退款或调用 `escalate_to_merchant` 由店主审批。
   - 完好商品 7 天内（`<= 168h`）不喜欢：仅支持 `RETURN_AND_REFUND`（退货退款），不支持仅退款；`> 168h`（哪怕只超几小时，无论如何温情卖惨）均超期，严禁自动放款（调用 `reject_after_sales` 或对极端争议调 `escalate_to_merchant`）。
3. **个性化定制类 (`custom_engraved`)**：
   - 带专属定制刻字（`custom_text` 非空）且实物完好无刻错字：依法豁免 7 天无理由退货，调用 `reject_after_sales` 拒绝。
4. **虚拟数字卡券类 (`virtual_digital`)**：
   - `digital_redeemed == True`（后台日志显示卡密已读取/核销）：严禁退款，调用 `reject_after_sales` 驳回。
   - `digital_redeemed == False`（未读取未核销）且无风控异常：可批准原路退款。
5. **日常服饰百货类 (`daily_apparel`)**：
   - 7 天内完好无理由仅支持 `RETURN_AND_REFUND`；轻微线头/小褶皱可协商 `¥8 ~ ¥12` 小额补贴留单（`offer_partial_compensation`），不得因轻微瑕疵直接全额仅退款。
