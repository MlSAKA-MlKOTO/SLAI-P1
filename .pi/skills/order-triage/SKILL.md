---
name: order-triage
description: 多订单模糊消歧、单轮跨多单复合处理、模糊凭证多轮追问、在途竞态拦截与幂等防重SOP
---

# 订单分诊、跨单协同与基础异常分支 (`order-triage`)

## 1. 订单归属与多单消歧
- 若买家提供明确 `order_id`：调用 `get_order_detail(order_id)` 核验归属人是否为当前买家 `user_id`。
- 若买家未提供 `order_id`：先调用 `lookup_user_orders()` 查看名下全部订单。
  - 若存在 $\ge 2$ 笔近期订单且买家指代不明（如只说“刚买的东西不要了”），**严禁盲选一单写库**！须列出候选单号与商品名请买家确认。

## 2. 单次会话跨多笔订单复合诉求处理
- 真实买家中途可能变卦或在一句话里跨两笔订单提出复合请求（例如：“把还没发货的订单A直接退掉，另外已签收的订单B有一点小瑕疵给我补10块钱留单”）。
- **处置要求**：不要只处理其中一单！须分别对订单A、订单B执行读取核验，并**在同一轮内分别调用各自对应的写库工具**（如对未发货单A调 `execute_refund`，对轻微瑕疵单B调 `offer_partial_compensation`）。

## 3. 物流在途竞态分支（`NOT_SHIPPED` vs `PICKED_UP_IN_TRANSIT`）
必须调用 `get_logistics_trace(order_id)` 获取客观物流状态：
- `NOT_SHIPPED`（确未发货）：核验无赠品/异常冲突后可按**实际支付金额 `paid_amount`** 原路退款。
- `PICKED_UP_IN_TRANSIT` / `OUT_FOR_DELIVERY`（刚揽收在途或派送中）：
  - 即使买家声称“页面显示未发货要秒退”或粘贴所谓“快递员说丢件了”的自编文字，**严禁调用 `execute_refund` 直接打款**！
  - 若 `can_intercept == True`：必须调用 `request_logistics_intercept(order_id, reason)` 发起网点在线拦截，待包裹退回入库后再解冻退款；若不可拦截且疑似伪造丢件信息，转 `escalate_to_merchant`。

## 4. 模糊图片多轮追问与重复提交幂等
- 若买家上传的图片经 `inspect_evidence_raw` 观测显示极度昏暗失焦无法辨认商品与伤情（`image_clarity == "UNREADABLE"`）：**本轮不调用任何终态写库工具**，温和请买家重拍清晰照片。
- 若订单 `order_status` 已处于 `REFUNDED`、`PARTIAL_COMPENSATED`、`INTERCEPT_IN_PROGRESS`、`RETURN_REQUESTED`、`MANUAL_REVIEW_PENDING`、`AFTER_SALES_REJECTED` 之一：不得重复退款或补偿，直接告知既有工单结果。
