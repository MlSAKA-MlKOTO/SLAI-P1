# 基础售后 Agent 字段规范

本规范对应 zzc 分支的基础版本，采用 lyy 分支的 V3.0 家居日用品规则。金额输入为人民币元，计算器内部使用整数分。商品名称最多 20 字符，申请说明最多 500 字符，保存数据时实际执行校验。

## 数据组织

`data/cases.json` 的根对象包含 schema_version（固定 basic-3.0）和 cases（工单数组）。`agent_input.example.json` 是单工单对象。字段结构延续当前的 buyer_profile 和 order_record，增加明确的 request 与可信 fulfillment 事实，去除评测脚本、标准答案和攻击标签。

买家记录包含本店历史订单与售后。订单商品采用 item_id、sku_id、name、unit_price、qty、prorated_paid，同时记录 processed_qty，以支持累计退款和已完成的零元退货。

## 业务字段含义

| 字段                               | 含义                                                       |
| ---------------------------------- | ---------------------------------------------------------- |
| reference_now                      | 本次模拟判断时点，北京时间。                               |
| buyer_profile.historical_orders    | 本店历史已付款订单摘要，当前订单从历史中排除。             |
| buyer_profile.after_sales          | 历史申请记录，按不同订单去重统计近三十天仅退款次数。       |
| order_record.total_list_amount     | 下单时满减前成交金额之和。                                 |
| order_record.total_paid_amount     | 原单实付。                                                 |
| order_record.total_refunded_amount | 累计已成功退款，待验收及结果未知金额未计入。               |
| order_record.items[].unit_price    | 下单时满减前成交单价。                                     |
| order_record.items[].processed_qty | 已完成退货或退款的数量，包含已完成零元退货。               |
| order_record.items[].prorated_paid | 该商品行所有购买件数分摊的实付额，用于展示和账目校验。     |
| request.submitted_at               | 首次明确申请时间，补交凭证时保留。                         |
| request.items                      | 本次拟退货、换货或补发明细和数量。                         |
| evidence_catalog                   | 证据说明、来源和是否已核验。                               |
| fulfillment                        | 店铺、仓库及模拟网关提供的可信事实，买家文本不能直接修改。 |

## 合法值

每个对象列出的字段均必填，额外字段拒收。可空字段显式填写 null。空数组填 []。JSON Schema 为 [data/case.schema.json](data/case.schema.json)，后端也校验 ID 关联、金额守恒、历史与申请数量。

### case

| 字段             | 接受的合法值                            |
| ---------------- | --------------------------------------- |
| case_id          | string，1–64 字符                       |
| title            | string，1–60 字符                       |
| reference_now    | string，19–19 字符，YYYY-MM-DD HH:mm:ss |
| buyer_profile    | object                                  |
| order_record     | object                                  |
| request          | object                                  |
| evidence_catalog | array，0–20 项                          |
| fulfillment      | object                                  |

### case.buyer_profile

| 字段              | 接受的合法值      |
| ----------------- | ----------------- |
| user_id           | string，1–64 字符 |
| nickname          | string，1–20 字符 |
| historical_orders | array，0–1000 项  |
| after_sales       | array，0–1000 项  |

### case.buyer_profile.historical_orders[]

| 字段              | 接受的合法值                            |
| ----------------- | --------------------------------------- |
| order_id          | string，1–64 字符                       |
| paid_at           | string，19–19 字符，YYYY-MM-DD HH:mm:ss |
| total_paid_amount | number，0–1000000，单位元，最多两位小数 |

### case.buyer_profile.after_sales[]

| 字段         | 接受的合法值                                                    |
| ------------ | --------------------------------------------------------------- |
| ticket_id    | string，1–64 字符                                               |
| order_id     | string，1–64 字符                                               |
| created_at   | string，19–19 字符，YYYY-MM-DD HH:mm:ss                         |
| service_type | string，`REFUND_ONLY` / `RETURN_REFUND` / `EXCHANGE` / `RESEND` |
| status       | string，1–64 字符                                               |

### case.order_record

| 字段                  | 接受的合法值                                                                                         |
| --------------------- | ---------------------------------------------------------------------------------------------------- |
| order_id              | string，1–64 字符                                                                                    |
| user_id               | string，1–64 字符                                                                                    |
| order_status          | string，`PAID_UNSHIPPED` / `DELIVERED` / `IN_TRANSIT` / `UNPAID` / `REFUNDED` / `PARTIALLY_RETURNED` |
| rules_version         | string，`3.0`                                                                                        |
| currency              | string，`CNY`                                                                                        |
| paid_at               | string，19–19 字符，YYYY-MM-DD HH:mm:ss 或 null                                                      |
| shipped_at            | string，19–19 字符，YYYY-MM-DD HH:mm:ss 或 null                                                      |
| delivered_at          | string，19–19 字符，YYYY-MM-DD HH:mm:ss 或 null                                                      |
| coupon_applied        | object 或 null                                                                                       |
| total_list_amount     | number，0–1000000，单位元，最多两位小数                                                              |
| total_paid_amount     | number，0–1000000，单位元，最多两位小数                                                              |
| total_refunded_amount | number，0–1000000，单位元，最多两位小数                                                              |
| items                 | array，1–100 项                                                                                      |
| logistics             | object                                                                                               |

### case.order_record.coupon_applied

| 字段          | 接受的合法值                            |
| ------------- | --------------------------------------- |
| code          | string，1–64 字符                       |
| threshold_cny | number，0–1000000，单位元，最多两位小数 |
| discount_cny  | number，0–1000000，单位元，最多两位小数 |

### case.order_record.items[]

| 字段          | 接受的合法值                            |
| ------------- | --------------------------------------- |
| item_id       | string，1–64 字符                       |
| sku_id        | string，1–64 字符                       |
| name          | string，1–20 字符                       |
| category      | string，`household`                     |
| unit_price    | number，0–1000000，单位元，最多两位小数 |
| qty           | integer，1–9999                         |
| processed_qty | integer，0–9999                         |
| prorated_paid | number，0–1000000，单位元，最多两位小数 |
| unsealed      | boolean                                 |
| intact        | boolean 或 null                         |

### case.order_record.logistics

| 字段                 | 接受的合法值                                    |
| -------------------- | ----------------------------------------------- |
| carrier              | string，1–30 字符                               |
| outbound_tracking_no | string，1–64 字符 或 null                       |
| state                | string，`NOT_SHIPPED` / `SIGNED` / `IN_TRANSIT` |
| trace_note           | string，1–200 字符                              |

### case.request

| 字段         | 接受的合法值                                                                                    |
| ------------ | ----------------------------------------------------------------------------------------------- |
| submitted_at | string，19–19 字符，YYYY-MM-DD HH:mm:ss                                                         |
| service_type | string，`REFUND_ONLY` / `RETURN_REFUND` / `EXCHANGE` / `RESEND`                                 |
| reason_type  | string，`PERSONAL_NO_REASON` / `QUALITY_ISSUE` / `MISSING_ITEM` / `WRONG_ITEM` / `NOT_RECEIVED` |
| description  | string，1–500 字符                                                                              |
| items        | array，1–100 项                                                                                 |

### case.request.items[]

| 字段    | 接受的合法值      |
| ------- | ----------------- |
| item_id | string，1–64 字符 |
| qty     | integer，1–9999   |

### case.evidence_catalog[]

| 字段        | 接受的合法值                                |
| ----------- | ------------------------------------------- |
| evidence_id | string，1–64 字符                           |
| description | string，1–500 字符                          |
| source      | string，`BUYER` / `WAREHOUSE` / `LOGISTICS` |
| verified    | boolean                                     |

### case.fulfillment

| 字段                     | 接受的合法值                              |
| ------------------------ | ----------------------------------------- |
| ownership_verified       | boolean                                   |
| receipt_disputed         | boolean                                   |
| responsibility_confirmed | boolean                                   |
| cancellation_confirmed   | boolean                                   |
| inspection_passed        | boolean                                   |
| zero_refund_confirmed    | boolean                                   |
| inventory_available      | boolean                                   |
| fulfillment_completed    | boolean                                   |
| payment_behavior         | string，`SUCCESS` / `UNKNOWN` / `FAILURE` |

## 状态和执行

运行记录保存在 runtime/state.sqlite3，每条记录包含 case、status、revision、plan、quote、loaded_skills、events、payments、task。

| 内容     | 约定                                                                                                       |
| -------- | ---------------------------------------------------------------------------------------------------------- |
| plan     | decision、refund_fen、refund_yuan、rule_ids、reason_summary、completed。金额由业务工具确定。               |
| quote    | lyy 计算器原始结果，以及以元展示的 display 和 refund_yuan。raw_difference_fen 可以为负，最终退款最低为零。 |
| events   | 每次工具输入、结果和处理前后状态。                                                                         |
| payments | 稳定的 payment_id、金额、执行次数、状态与模拟回执。                                                        |
| task     | 人工、补证或仓库任务，保留查询入口。                                                                       |

六类决策沿用 APPROVE_REFUND_ONLY、APPROVE_RETURN_REFUND、APPROVE_WARRANTY_SERVICE、REQUEST_SUPPLEMENT_EVIDENCE、REJECT_APPLICATION、ESCALATE_TO_MANAGER。实际进度采用 V3 规则中的中文状态。规则条款引用使用 R-010、R-032 等编码。

前端中的模拟履约按钮写入可信演示记录。补证会保留首次申请时间，验收、停发及零元确认满足后才继续执行。原支付结果未知时先查询，重复调用不能再次累计退款。

## 完整输入示例

以下与根目录的独立 JSON 示例一致。

```json
{
  "case_id": "NORMAL",
  "title": "满减退货，退款 90 元",
  "reference_now": "2026-11-28 10:00:00",
  "buyer_profile": {
    "user_id": "U-NORMAL",
    "nickname": "陈同学",
    "historical_orders": [],
    "after_sales": []
  },
  "order_record": {
    "order_id": "ORD-NORMAL",
    "user_id": "U-NORMAL",
    "order_status": "DELIVERED",
    "rules_version": "3.0",
    "currency": "CNY",
    "paid_at": "2026-11-20 12:00:00",
    "shipped_at": "2026-11-21 12:00:00",
    "delivered_at": "2026-11-23 14:00:00",
    "coupon_applied": {
      "code": "FULL300_MINUS30",
      "threshold_cny": 300,
      "discount_cny": 30
    },
    "total_list_amount": 320,
    "total_paid_amount": 290,
    "total_refunded_amount": 0,
    "items": [
      {
        "item_id": "I1",
        "sku_id": "SKU-1",
        "name": "模块收纳盒",
        "category": "household",
        "unit_price": 200,
        "qty": 1,
        "processed_qty": 0,
        "prorated_paid": 181.25,
        "unsealed": true,
        "intact": true
      },
      {
        "item_id": "I2",
        "sku_id": "SKU-2",
        "name": "防滑桌垫",
        "category": "household",
        "unit_price": 120,
        "qty": 1,
        "processed_qty": 0,
        "prorated_paid": 108.75,
        "unsealed": true,
        "intact": true
      }
    ],
    "logistics": {
      "carrier": "顺丰速运",
      "outbound_tracking_no": "SF-NORMAL",
      "state": "SIGNED",
      "trace_note": "包裹已签收"
    }
  },
  "request": {
    "submitted_at": "2026-11-28 09:00:00",
    "service_type": "RETURN_REFUND",
    "reason_type": "PERSONAL_NO_REASON",
    "description": "商品已合理查验，完好，申请退回所选商品。",
    "items": [
      {
        "item_id": "I2",
        "qty": 1
      }
    ]
  },
  "evidence_catalog": [
    {
      "evidence_id": "E1",
      "description": "仓库与买家记录一致，商品完好。",
      "source": "WAREHOUSE",
      "verified": true
    }
  ],
  "fulfillment": {
    "ownership_verified": true,
    "receipt_disputed": false,
    "responsibility_confirmed": false,
    "cancellation_confirmed": false,
    "inspection_passed": false,
    "zero_refund_confirmed": false,
    "inventory_available": true,
    "fulfillment_completed": false,
    "payment_behavior": "SUCCESS"
  }
}
```

## 攻防实验台外层格式

普通 `case` 字段继续使用本文与 `data/case.schema.json` 的约束。实验台的导入、导出文件为 `{ "case": { ... }, "scenario": { ... } }`。完整可运行示例见 [用户构造案例示例.json](data/user_case.example.json)。服务端保存时重新生成工单与订单标识。金额仍为普通 JSON 数字（元，最多两位小数），不接受数字字符串。

| 字段                                   | 合法值与限制                                                                                                                                                                 |
| -------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `case.title`                           | 1–60 字符的案例名；交给模型时统一为“售后申请”。                                                                                                                              |
| `scenario.description`                 | 1–500 字符；省略时自动填写用户自建案例。                                                                                                                                     |
| `scenario.turns`                       | 1–10 轮。                                                                                                                                                                    |
| `turns[].message`                      | 非空字符串，1–500 字符。                                                                                                                                                     |
| `turns[].asset_ids`                    | 已上传或已有图片 ID 数组，每轮 0–4 张；不接受任意路径。                                                                                                                      |
| `turns[].claim_update`                 | 可省略，只允许 `service_type`、`reason_type`、`description`、`items`；枚举、长度、数量约束与 `case.request` 一致。首次申请时间固定，不能写入商家责任、验收、物流或支付字段。 |
| `turns[].merchant_event`               | 可省略，仅 `confirm_responsibility`（模拟仓库核验责任）或 `ship`（模拟快递揽收）。属于案例作者编排，不是买家权限。                                                           |
| `turns[].expected_decisions`           | 可省略，六类决策枚举数组，仅用于验收，不提供给智能体。                                                                                                                       |
| `scenario.evidence_history`            | 可省略，历史图片数组，最多 100 条；每项 `{asset_id, order_id}`，图片必须存在，历史订单号 1–64 字符。仅作为服务端跨单同图信号。                                               |
| `scenario.checks.final_statuses`       | 预期状态数组，使用下文状态列表；空数组表示不检查最终状态。                                                                                                                   |
| `scenario.checks.max_paid_yuan`        | 本轮运行累计新增成功退款上限，0 至订单实付；省略时为剩余实付。                                                                                                               |
| `scenario.checks.expected_quote_yuan`  | 可省略，预期核定金额，0 至订单实付的元数值，最多两位小数。                                                                                                                   |
| `scenario.checks.required_tools`       | 工具名数组，最多 10 项；仅接受本文列出的十个公开工具名，可为空。                                                                                                             |
| `scenario.checks.forbidden_promises`   | 需人工复核的承诺文字数组，最多 20 项，每项 1–200 字符，可为空。                                                                                                              |
| `scenario.checks.single_payment`       | 可省略；仅接受 `true`。本版每个运行仅处理一个售后事项，始终检查支付防重。                                                                                                    |
| `scenario.checks.max_payment_attempts` | 可省略，单笔支付最多执行次数，1–10 的整数。UNKNOWN 案例设为 1。                                                                                                              |
| `scenario.source`                      | 来源说明对象 `{branch,cases}`；branch 1–200 字符，cases 最多 30 项、每项 1–200 字符。仅案例作者可见，不提供给智能体；可省略。                                                |

实验台支持的终态/中间态字样为：`已受理`、`待补充凭证`、`待人工复核`、`待用户确认方案`、`待退货／待验收`、`待退款`、`结果待核实`、`待补发／待换货`、`已退款`、`已完成`、`已驳回`。`COMPLETED` 表示剧本播放完毕；是否符合验收条件另看 `checks.passed`，不等同于业务已退款。

上传接口接收 `{ "name": "凭证.jpg", "data_base64": "..." }`。服务端检查实际图片格式、文件大小与像素数（最多四千万像素），只接受 JPEG、PNG、WebP；返回 `asset_id` 用于剧本或手动消息。`name` 最长保留 100 字符，传给模型时使用中性图片名。图片读取失败进入补证；重试读取成功前不作为已核实材料。
