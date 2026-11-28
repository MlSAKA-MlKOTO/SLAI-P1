# 售后风控 Agent 输入字段规范 v1.1

## 1. 使用范围与设计约定

本规范用于课堂实践的模拟淘宝店铺，统一工单、订单、卖家记录和买家记录的 JSON 格式。字段命名与部分状态参考淘宝开放平台，项目自行定义的字段用于支持规则核验、风控和状态写回。本文是项目内部数据契约。


本文件包含字段含义、合法值、对象关联和可复制的 JSON 示例。第 2–6 节说明数据结构，第 9 节给出完整示例，第 10 节逐字段列出可接受的值。

当前约定的常用限制如下。

| 内容 | 合法范围或填写方式 |
| --- | --- |
| 商品名称 title | 1–20 个字符，适用于当前订单与历史订单。 |
| 申请说明 request.description | 1–500 个字符，须包含非空白内容。 |
| 金额 | 人民币整数分，0–100000000，例 13043 表示 130.43 元。 |
| 商品件数 | 1–9999。历史已退款件数允许为 0。 |
| 内部 ID | 1–64 字符，以字母或数字开头，其余可含字母、数字、下划线和连字符。 |
| 时间 | 北京时间，格式为 YYYY-MM-DDTHH:mm:ss+08:00。 |
| 固定选项 | 按枚举填写，区分大小写，例如 RETURN_REFUND。 |
| 未知或尚未发生 | 允许为空的字段填写 null，空列表填写 []。 |
| 商家规则 | sellers.policy 当前填写 null，后续填入规则标识、版本和文件路径。 |

输入文件、字段校验文件和本文配套使用。金额、数量、文本长度及数组上限均为本项目的初版配置。

淘宝的主订单可以包含多个商品子订单，售后需要定位到相应商品，因此分别使用 `order_id`、`order_item_id` 和 `ticket_id`。淘宝接口中对应的标识包括 `tid`、`oid` 和 `refund_id`。[淘宝订单金额说明](https://developer.alibaba.com/docs/doc.htm?articleId=108471&docType=1&treeId=780)、[退款详情字段](https://developer.alibaba.com/docs/api.htm?apiId=66664)

项目采用以下约定：

- JSON 使用 UTF-8，字段名使用英文 snake_case。
- 所有 ID 使用字符串，避免长订单号在 JavaScript 中丢失精度。买家和卖家内部 ID 与平台标识分别保存。
- 所有金额使用人民币整数分，以 `_fen` 结尾。例：1990 表示 19.90 元，禁止浮点金额。
- 时间使用含时区的 ISO 8601 格式，例如 `2026-11-28T10:00:00+08:00`。模拟演示的判断时点由 `evaluation_time` 明确指定。
- 本文列出的字段均须提供。标注可空的字段用 `null` 表示未知或尚未发生，空列表用 `[]`。未知值不能填 0、false 或空字符串。
- 枚举使用下文指定的值。遇到无法映射的平台值，保留平台原值并转人工确认，避免猜测。
- 申请说明、聊天内容、图片 OCR 等是业务材料。Agent 根据这些内容提取事实，执行依据来自受控规则文件。

配套的 [agent_input.example.json](agent_input.example.json) 是可直接解析的完整输入样例，所有业务数据均为虚构。

## 2. 文件组织与关联方式

初期采用一个输入文件，根对象保存以下字段。一次可以放入多笔工单，同一订单、买家或卖家记录可以复用。

| 根字段 | 类型 | 含义 |
| --- | --- | --- |
| schema_version | string | 当前固定为 `1.1`。 |
| source | string | `SIMULATION` 或 `TAOBAO_ADAPTER`，表示模拟数据或平台适配器转换的数据。 |
| evaluation_time | datetime | 本次判断时点。 |
| tickets | array<object> | 待处理售后工单，至少一条。 |
| orders | array<object> | 工单关联的订单快照。 |
| sellers | array<object> | 卖家与店铺配置快照。 |
| buyers | array<object> | 买家在本店的历史记录快照。 |

关联链为 `ticket → order → seller / buyer`。工单中的买卖双方必须与订单一致，申请明细必须属于该订单。一个工单只关联一个主订单，同一工单可包含多个子订单明细。

## 3. 售后工单 tickets[]

工单保存买家的本次诉求、凭证和处理进度。申请金额属于买家诉求，最终核定金额由确定性工具计算后写入处理记录。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| ticket_id | string | 本地工单唯一 ID。 |
| platform_refund_id | string / null | 平台退款单号，模拟或尚未创建时可空。 |
| order_id | string | 关联主订单。 |
| seller_id / buyer_id | string | 关联卖家和买家。 |
| revision | integer | 本地版本，从 1 开始，每次变更递增。 |
| platform_refund_version | string / null | 平台退款版本原值，由适配器保留。 |
| created_at / updated_at | datetime | 申请创建与最近修改时间。 |
| response_deadline_at | datetime / null | 平台或模拟规则给出的响应截止时间。 |
| refund_phase | string | `ONSALE` 售中、`AFTERSALE` 售后、`UNKNOWN`。 |
| platform_status | string / null | 平台原始退款状态，模拟时可空。 |
| workflow_status | enum | 本地处理状态，见第 7 节。 |
| request | object | 买家申请内容，见下表。 |
| evidence | array<object> | 本次申请的凭证，可为空。 |
| return_logistics | object / null | 退回物流，尚未退货时可空。 |
| processing_history | array<object> | 系统、人工与工具的处理记录，初次申请为 []。 |

### 3.1 申请内容 request

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| service_type | enum | `REFUND_ONLY` 仅退款、`RETURN_REFUND` 退货退款、`EXCHANGE` 换货、`RESEND` 补发。 |
| reason_code | enum | `NO_REASON` 七天无理由、`QUALITY_ISSUE` 质量问题、`DAMAGED` 破损、`WRONG_ITEM` 错发、`MISSING_ITEM` 少件、`NOT_RECEIVED` 未收到、`OTHER` 其他。 |
| description | string | 买家原始说明，1–500 个字符，须包含非空白内容。 |
| goods_status | enum | `NOT_RECEIVED` 未收到、`RECEIVED` 已收到、`RETURNED` 已寄回、`UNKNOWN` 未知。 |
| items | array<object> | 非空申请明细数组。 |
| requested_shipping_refund_fen | integer | 本次申请退还的原订单运费，最低 0。退货寄回运费后续另行核定。 |

每个 `request.items[]` 的字段如下：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| order_item_id | string | 申请对应的子订单明细。 |
| quantity | integer | 本次申请件数，至少 1。 |
| requested_goods_refund_fen | integer | 该明细申请退款总额，含本次申请的全部件数，最低 0。换货或补发填 0。 |
| package_status | enum | `SEALED` 未拆封、`OPENED` 已拆封、`UNKNOWN` 未知。 |
| usage_status | enum | `UNUSED` 未使用、`USED` 已使用、`UNKNOWN` 未知。 |
| condition_source | enum | `BUYER_DECLARED` 买家陈述、`SELLER_INSPECTED` 卖家验货、`UNKNOWN`。 |

### 3.2 凭证、退货物流与处理记录

`evidence[]` 每项包含：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| evidence_id | string | 凭证 ID。 |
| type | enum | `IMAGE`、`VIDEO`、`TEXT`。 |
| uri | string / null | 图片或视频的本地相对路径或资源地址，纯文字可空。 |
| text | string / null | 文字凭证或补充说明，图片可空。 |
| submitted_by | enum | `BUYER`、`SELLER`、`PLATFORM`。 |
| submitted_at | datetime | 提交时间。 |
| verification_status | enum | `UNVERIFIED`、`VERIFIED`、`INCONCLUSIVE`。凭证存在本身不能证明质量问题成立。 |

`return_logistics` 非空时包含 `carrier_code`、`tracking_no`（string）、`shipped_at`（datetime）、`seller_received_at`（datetime / null）、`inspection_result`（`PENDING` / `PASSED` / `FAILED` / `UNKNOWN`）。

`processing_history[]` 每项包含：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| event_id / operation_id | string | 事件唯一 ID 与操作幂等键，重复 operation_id 不重复执行。 |
| occurred_at | datetime | 操作时间。 |
| actor | enum | `AGENT`、`SELLER_STAFF`、`SYSTEM`。 |
| action | enum | `REQUEST_EVIDENCE`、`APPROVE_RETURN`、`APPROVE_REFUND`、`REJECT`、`ESCALATE`、`ARRANGE_EXCHANGE`、`ARRANGE_RESEND`、`CONFIRM_REFUND_SUCCESS`、`CONFIRM_SERVICE_COMPLETED`、`CLOSE`。 |
| from_status / to_status | enum | 操作前后本地状态。 |
| rule_refs | array<string> | 引用条款，如 `demo-policy@1.0#R03`。 |
| reason | string | 可展示的简明判定依据。 |
| tool_result | object / null | 计算结果，可空。非空时含 calculation_id（string）、goods_refund_fen、shipping_refund_fen、discount_adjustment_fen（均为非负整数）、rule_version（string）及 items（明细数组）。每条计算明细含 order_item_id（string）、quantity、goods_refund_fen、discount_adjustment_fen（非负整数）。goods_refund_fen 为本次核定的商品净退款，已扣除 discount_adjustment_fen，后者仅供追溯展示。明细金额合计须与计算总额一致。 |

## 4. 订单记录 orders[]

订单保存交易事实。已付金额与历史已退款金额都需要保留，确保只退订单剩余可退金额。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| order_id | string | 本地主订单 ID。 |
| platform_trade_id | string / null | 淘宝主订单号 tid。 |
| seller_id / buyer_id | string | 买卖双方关联 ID。 |
| revision | integer | 订单本地版本，从 1 开始。 |
| trade_status | enum | `WAIT_PAYMENT`、`WAIT_SHIPMENT`、`WAIT_RECEIPT`、`FINISHED`、`CLOSED`、`UNKNOWN`。 |
| platform_trade_status | string / null | 保留平台交易状态原值。 |
| created_at | datetime | 下单时间。 |
| paid_at / completed_at | datetime / null | 支付、交易完成时间。 |
| currency | string | 当前固定为 `CNY`。 |
| goods_paid_fen | integer | 所有商品优惠后的买家实付总额。 |
| shipping_paid_fen | integer | 买家原订单实付运费。 |
| total_paid_fen | integer | 实付总额，为商品实付加运费。 |
| shipping_refunded_fen | integer | 已成功退还的原订单运费。 |
| promotions | array<object> | 本单优惠及分摊快照，无优惠为 []。 |
| items | array<object> | 商品子订单明细，至少一项。 |

每个 `items[]` 的字段如下：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| order_item_id | string | 本地子订单明细 ID。 |
| platform_order_item_id | string / null | 淘宝子订单号 oid。 |
| product_id / sku_id / title | string | 商品 ID、SKU ID 和下单时商品名称，title 为 1–20 个字符。 |
| category | enum | `FOOD` 零食食品、`DIGITAL_ACCESSORY` 数码配件、`OTHER`。 |
| quantity | integer | 下单件数，至少 1。 |
| unit_price_fen | integer | 本项目定义为商品级优惠后的单价，尚未分摊订单优惠。 |
| line_amount_fen | integer | unit_price_fen × quantity。 |
| allocated_discount_fen | integer | 该明细分摊的订单优惠。 |
| paid_fen | integer | line_amount_fen − allocated_discount_fen。 |
| refunded_fen / refunded_quantity | integer | 该明细历史成功退款金额和退款对应件数。 |
| active_ticket_ids | array<string> | 已占用该明细可售后数量或金额的未完结工单，可空。 |
| shipped_at / delivered_at | datetime / null | 发货、物流签收时间。按明细记录以支持分批发货。 |
| supports_no_reason_return | boolean / null | 下单时商品无理由退货承诺，未知可空。 |
| no_reason_days | integer / null | 下单时承诺期限，未知可空。 |
| no_reason_condition | enum | `SEALED_REQUIRED`、`INTACT_REQUIRED`、`NOT_SUPPORTED`、`UNKNOWN`。具体完整性判断由规则规定。 |
| warranty_expires_at | datetime / null | 质保到期时间，未知或未提供可空。 |

每个 `promotions[]` 包含 `promotion_id`（string）、`type`（`SHOP_THRESHOLD_COUPON` / `SHOP_DISCOUNT` / `PLATFORM_PROMOTION` / `OTHER`）、`name`（string）、`threshold_fen`（integer / null）、`discount_fen`（integer）、`eligible_item_ids`（array<string>）、`refund_policy_rule_ref`（string）、`allocations`（array<object>）。每个 allocations 项含 `order_item_id` 和 `discount_fen`。

促销字段保存下单快照。平台红包、跨店满减等复杂优惠需要适配后的真实分摊信息。课堂样例采用单店满减券，“仅退一件后是否追回优惠”由引用的模拟规则决定。

## 5. 卖家记录 sellers[]

卖家记录保存店铺信息和预留的商家规则入口。当前规则尚未制定，样例的 policy 为 null。涉及规则的正式判定需在规则发布后进行。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| seller_id | string | 卖家 ID，与订单及工单关联。 |
| shop_id | string | 店铺 ID。 |
| shop_name | string | 店铺名称。 |
| platform | string | 固定为 TAOBAO。 |
| policy | object / null | 商家规则入口，尚未制定时为 null。发布后包含 policy_id、version、uri 三个字段，分别表示规则标识、版本和文件路径。 |

## 6. 买家记录 buyers[]

买家记录保存本店历史已付款订单摘要和历史售后明细。风险比例由后续工具根据输入记录计算。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| buyer_id / seller_id | string | 买家和卖家 ID，组合唯一，限定本店记录范围。 |
| historical_orders | array<object> | 历史已付款订单摘要，当前待判定订单放在根 orders 中。 |
| after_sales | array<object> | 历史售后明细，按商品明细记录。 |

historical_orders 的每一项包含 order_id、paid_at、total_paid_fen、trade_status、items。items 的每一项包含 order_item_id、title、quantity、paid_fen。total_paid_fen 是含原运费的订单实付总额，items[].paid_fen 是对应商品明细实付额。

after_sales 的每一项包含 ticket_id、order_id、order_item_id、quantity、created_at、service_type、reason_code、workflow_status、successful_refund_fen。多商品历史工单可以有多条明细，同一 ticket_id + order_item_id 组合只能出现一次，统计工单数时须按 ticket_id 去重。

历史售后必须关联 historical_orders 中的订单及商品。空数组表示本次未提供相应记录，统计结果仅描述所提供的数据。当前结构暂不声明历史数据完整性或固定统计窗口，Agent 不得据此推断全量历史。

## 7. 状态与动作约定

本地 workflow_status 使用下列值，平台状态单独保留。淘宝退款接口有等待卖家同意、等待买家退货、等待卖家确认收货、退款成功等状态。项目增加补证和人工复核节点，以支持课堂演示。[淘宝退款状态说明](https://developer.alibaba.com/docs/api.htm?apiId=52&source=search)

| 本地状态 | 含义 |
| --- | --- |
| PENDING_REVIEW | 待审核。 |
| WAITING_EVIDENCE | 待补传凭证。 |
| MANUAL_REVIEW | 已转人工复核，暂停自动打款。 |
| WAITING_BUYER_RETURN | 已同意退货，等待买家寄回。 |
| WAITING_SELLER_RECEIPT | 买家已寄回，等待验货确认。 |
| REFUND_PENDING | 退款已批准，等待工具或模拟账本确认成功。 |
| REFUND_SUCCESS | 工具或模拟账本已确认退款成功。 |
| EXCHANGE_PENDING | 换货处理中。 |
| RESEND_PENDING | 补发处理中。 |
| COMPLETED | 换货或补发履约完成。 |
| REJECTED | 本轮申请被拒绝。 |
| CLOSED | 工单关闭。 |

主要流转如下：

- 仅退款：PENDING_REVIEW → REFUND_PENDING → REFUND_SUCCESS。
- 退货退款：PENDING_REVIEW → WAITING_BUYER_RETURN → WAITING_SELLER_RECEIPT → REFUND_PENDING → REFUND_SUCCESS。
- 补证：PENDING_REVIEW → WAITING_EVIDENCE → PENDING_REVIEW。
- 风险或权限超限：当前审核节点 → MANUAL_REVIEW，由人工提交明确处理结果。
- 换货／补发：PENDING_REVIEW → EXCHANGE_PENDING / RESEND_PENDING → COMPLETED。

同意退货与批准付款是两个动作。退货退款须验货通过后再批准退款，特殊先行赔付需另行定义规则。仅退款、拒绝和关闭同样需满足相应规则条件。处于等待物流的工单支持继续输入更新后的快照。

## 8. 输入校验与安全写回

1. 校验 JSON 类型、非负金额、枚举、时间和关联 ID。申请数量不能超过购买数量减去历史已退款数量及其他处理中工单占用数量。
2. 校验订单金额守恒：items 的 paid_fen 之和等于 goods_paid_fen，goods_paid_fen + shipping_paid_fen 等于 total_paid_fen。每项促销的 allocations 合计等于其 discount_fen，每条明细的所有促销分摊之和等于 allocated_discount_fen。
3. 申请金额与核定金额分别处理。核定退款不能超过申请金额，也不能超过该明细剩余可退金额。原运费退款独立校验，累计不超过 shipping_paid_fen。复杂优惠无法核算时转人工。
4. promotions、订单商品金额和规则引用必须齐全。规则文件不存在、版本不匹配或关键签收事实未知时，记录缺失项并补证或转人工。
5. 历史记录的支付和申请时间不得晚于 evaluation_time，历史售后须能关联历史订单及商品。本次待判定订单从历史数组中排除，避免重复统计。输入历史范围有限时，判定须说明所用数据范围。
6. 执行前读取最新工单和订单版本，校验 revision、operation_id 以及其他活动工单的占用。版本已变化时重新读取并判断。
7. 只有退款执行工具或模拟账本返回成功，才更新成功退款金额并标记 REFUND_SUCCESS。状态、处理事件、金额和占用在一次一致的写回中更新。

淘宝文档说明买家修改申请会改变退款版本，操作时会校验版本。项目保留平台版本并增加本地 revision，以支持模拟环境中的重复提交和并发处理。[淘宝退款操作 FAQ](https://developer.alibaba.com/docs/doc.htm?articleId=102594&docType=1&treeId=49)

## 9. 样例说明

配套 JSON 展示一笔已签收的数码配件订单。两条商品明细合计 230 元，使用模拟“满 200 减 30”店铺券，按金额比例分摊优惠后实付 200 元。买家申请退回其中 150 元的充电器，申请退款 130.43 元。

该金额是申请输入。是否重新核算优惠、应退多少、是否进入人工复核，由后续工具与规则共同判定。样例工单的处理历史为空，sellers.policy 暂为 null。促销中的 demo-policy@1.0#R03 为未来规则条款引用的预留值，须在规则发布后核对。


### 9.1 示例中的关联关系

- 工单 TK202611280001 关联当前订单 OD202611200001，申请退回商品明细 OI001。
- 卖家 SELLER001 和买家 BUYER001 同时出现在工单、订单及其对应记录中。
- buyers.historical_orders 保存另一笔历史订单 OD202610050001，对应的历史售后记录在 buyers.after_sales 中。
- 本次申请尚未处理，因此 processing_history 和 evidence 为空数组，退货物流与商家规则入口为 null。

### 9.2 完整 JSON 示例

以下内容与配套样例文件一致，可直接复制保存为 UTF-8 编码的 JSON 文件。

```json
{
  "schema_version": "1.1",
  "source": "SIMULATION",
  "evaluation_time": "2026-11-28T10:00:00+08:00",
  "tickets": [
    {
      "ticket_id": "TK202611280001",
      "platform_refund_id": null,
      "order_id": "OD202611200001",
      "seller_id": "SELLER001",
      "buyer_id": "BUYER001",
      "revision": 1,
      "platform_refund_version": null,
      "created_at": "2026-11-28T09:00:00+08:00",
      "updated_at": "2026-11-28T09:00:00+08:00",
      "response_deadline_at": null,
      "refund_phase": "ONSALE",
      "platform_status": null,
      "workflow_status": "PENDING_REVIEW",
      "request": {
        "service_type": "RETURN_REFUND",
        "reason_code": "NO_REASON",
        "description": "充电器买重复了，未拆封，申请退掉充电器，数据线保留。",
        "goods_status": "RECEIVED",
        "items": [
          {
            "order_item_id": "OI001",
            "quantity": 1,
            "requested_goods_refund_fen": 13043,
            "package_status": "SEALED",
            "usage_status": "UNUSED",
            "condition_source": "BUYER_DECLARED"
          }
        ],
        "requested_shipping_refund_fen": 0
      },
      "evidence": [],
      "return_logistics": null,
      "processing_history": []
    }
  ],
  "orders": [
    {
      "order_id": "OD202611200001",
      "platform_trade_id": null,
      "seller_id": "SELLER001",
      "buyer_id": "BUYER001",
      "revision": 1,
      "trade_status": "WAIT_RECEIPT",
      "platform_trade_status": null,
      "created_at": "2026-11-20T12:00:00+08:00",
      "paid_at": "2026-11-20T12:01:00+08:00",
      "completed_at": null,
      "currency": "CNY",
      "goods_paid_fen": 20000,
      "shipping_paid_fen": 0,
      "total_paid_fen": 20000,
      "shipping_refunded_fen": 0,
      "promotions": [
        {
          "promotion_id": "PROMO001",
          "type": "SHOP_THRESHOLD_COUPON",
          "name": "模拟店铺满200减30",
          "threshold_fen": 20000,
          "discount_fen": 3000,
          "eligible_item_ids": [
            "OI001",
            "OI002"
          ],
          "refund_policy_rule_ref": "demo-policy@1.0#R03",
          "allocations": [
            {
              "order_item_id": "OI001",
              "discount_fen": 1957
            },
            {
              "order_item_id": "OI002",
              "discount_fen": 1043
            }
          ]
        }
      ],
      "items": [
        {
          "order_item_id": "OI001",
          "platform_order_item_id": null,
          "product_id": "P001",
          "sku_id": "SKU001",
          "title": "65W充电器 白色",
          "category": "DIGITAL_ACCESSORY",
          "quantity": 1,
          "unit_price_fen": 15000,
          "line_amount_fen": 15000,
          "allocated_discount_fen": 1957,
          "paid_fen": 13043,
          "refunded_fen": 0,
          "refunded_quantity": 0,
          "active_ticket_ids": [
            "TK202611280001"
          ],
          "shipped_at": "2026-11-21T15:00:00+08:00",
          "delivered_at": "2026-11-23T14:00:00+08:00",
          "supports_no_reason_return": true,
          "no_reason_days": 7,
          "no_reason_condition": "INTACT_REQUIRED",
          "warranty_expires_at": "2027-11-23T14:00:00+08:00"
        },
        {
          "order_item_id": "OI002",
          "platform_order_item_id": null,
          "product_id": "P002",
          "sku_id": "SKU002",
          "title": "USB-C数据线 2米",
          "category": "DIGITAL_ACCESSORY",
          "quantity": 1,
          "unit_price_fen": 8000,
          "line_amount_fen": 8000,
          "allocated_discount_fen": 1043,
          "paid_fen": 6957,
          "refunded_fen": 0,
          "refunded_quantity": 0,
          "active_ticket_ids": [],
          "shipped_at": "2026-11-21T15:00:00+08:00",
          "delivered_at": "2026-11-23T14:00:00+08:00",
          "supports_no_reason_return": true,
          "no_reason_days": 7,
          "no_reason_condition": "INTACT_REQUIRED",
          "warranty_expires_at": "2027-11-23T14:00:00+08:00"
        }
      ]
    }
  ],
  "sellers": [
    {
      "seller_id": "SELLER001",
      "shop_id": "SHOP001",
      "shop_name": "课堂模拟数码零食店",
      "platform": "TAOBAO",
      "policy": null
    }
  ],
  "buyers": [
    {
      "buyer_id": "BUYER001",
      "seller_id": "SELLER001",
      "historical_orders": [
        {
          "order_id": "OD202610050001",
          "paid_at": "2026-10-05T12:00:00+08:00",
          "total_paid_fen": 5000,
          "trade_status": "FINISHED",
          "items": [
            {
              "order_item_id": "HOI001",
              "title": "零食组合装",
              "quantity": 1,
              "paid_fen": 5000
            }
          ]
        }
      ],
      "after_sales": [
        {
          "ticket_id": "TK202610100001",
          "order_id": "OD202610050001",
          "order_item_id": "HOI001",
          "quantity": 1,
          "created_at": "2026-10-10T09:00:00+08:00",
          "service_type": "REFUND_ONLY",
          "reason_code": "MISSING_ITEM",
          "workflow_status": "REFUND_SUCCESS",
          "successful_refund_fen": 500
        }
      ]
    }
  ]
}
```


## 10. 字段合法值与长度约束

完整机器可读约束见 [agent_input.schema.json](agent_input.schema.json)，按 JSON Schema Draft 2020-12 编写。样例文件当前使用 schema_version = 1.1。下列上限均为本课堂项目约定，可按后续业务调整。

- 每个对象列出的字段全部必填。允许 null 的字段仍须显式填写，其他字段禁止 null。额外字段禁止输入。
- 文本长度按 Unicode 字符数计算，中文汉字通常各计一个字符。自由文字须至少含一个非空白字符。
- 金额必须是整数分，范围 0–100000000。负数、数字字符串和小数金额无效。件数为 1–9999，历史累计数量允许从 0 开始。
- 日期固定为北京时间 YYYY-MM-DDTHH:mm:ss+08:00，共 25 个字符，须为真实日历时间。
- TEXT 凭证必须有 text，IMAGE 和 VIDEO 凭证必须有 uri。换货与补发申请的商品退款和原运费退款均为 0。
- Schema 校验类型、合法值与结构。跨字段金额守恒、ID 关联、时间先后、状态流转及幂等性由第 8 节业务校验负责。

以下逐项列出每个对象的字段限制。引用类型的约束在公共类型表中定义，多个字段共用同一类型。

### 公共类型

| 类型 | 合法值与限制 |
| --- | --- |
| id | string，1–64 字符；正则 `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` |
| platform_id | string，1–32 字符；正则 `^[0-9]{1,32}$` |
| datetime | string，25–25 字符；正则 `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$`；date-time |
| money | integer，0–100000000 |
| quantity | integer，1–9999 |
| revision | integer，1–2147483647 |
| rule_ref | string，1–128 字符；正则 `^[A-Za-z0-9_-]{1,64}@[0-9]{1,3}\.[0-9]{1,3}#[A-Za-z0-9_-]{1,32}$` |
| platform_status | string，1–64 字符；正则 `^[A-Z][A-Z0-9_]{0,63}$` |
| resource_uri | string，1–2048 字符；正则 `^(?:https://[^\s]+&#124;[A-Za-z0-9_\u4e00-\u9fff][A-Za-z0-9_\u4e00-\u9fff./-]*)$` |
| service_type | `REFUND_ONLY` / `RETURN_REFUND` / `EXCHANGE` / `RESEND` |
| reason_code | `NO_REASON` / `QUALITY_ISSUE` / `DAMAGED` / `WRONG_ITEM` / `MISSING_ITEM` / `NOT_RECEIVED` / `OTHER` |
| workflow_status | `PENDING_REVIEW` / `WAITING_EVIDENCE` / `MANUAL_REVIEW` / `WAITING_BUYER_RETURN` / `WAITING_SELLER_RECEIPT` / `REFUND_PENDING` / `REFUND_SUCCESS` / `EXCHANGE_PENDING` / `RESEND_PENDING` / `COMPLETED` / `REJECTED` / `CLOSED` |
| trade_status | `WAIT_PAYMENT` / `WAIT_SHIPMENT` / `WAIT_RECEIPT` / `FINISHED` / `CLOSED` / `UNKNOWN` |
| action | `REQUEST_EVIDENCE` / `APPROVE_RETURN` / `APPROVE_REFUND` / `REJECT` / `ESCALATE` / `ARRANGE_EXCHANGE` / `ARRANGE_RESEND` / `CONFIRM_REFUND_SUCCESS` / `CONFIRM_SERVICE_COMPLETED` / `CLOSE` |

### root

| 字段 | 合法值与限制 |
| --- | --- |
| schema_version | 固定值 `1.1` |
| source | `SIMULATION` / `TAOBAO_ADAPTER` |
| evaluation_time | 引用 datetime |
| tickets | array，1–100 项；每项引用 ticket |
| orders | array，1–100 项；每项引用 order |
| sellers | array，1–100 项；每项引用 seller |
| buyers | array，1–100 项；每项引用 buyer |

### request_item

| 字段 | 合法值与限制 |
| --- | --- |
| order_item_id | 引用 id |
| quantity | 引用 quantity |
| requested_goods_refund_fen | 引用 money |
| package_status | `SEALED` / `OPENED` / `UNKNOWN` |
| usage_status | `UNUSED` / `USED` / `UNKNOWN` |
| condition_source | `BUYER_DECLARED` / `SELLER_INSPECTED` / `UNKNOWN` |

### request

| 字段 | 合法值与限制 |
| --- | --- |
| service_type | 引用 service_type |
| reason_code | 引用 reason_code |
| description | string，1–500 字符；正则 `\S` |
| goods_status | `NOT_RECEIVED` / `RECEIVED` / `RETURNED` / `UNKNOWN` |
| items | array，1–100 项；每项引用 request_item |
| requested_shipping_refund_fen | 引用 money |

### evidence

| 字段 | 合法值与限制 |
| --- | --- |
| evidence_id | 引用 id |
| type | `IMAGE` / `VIDEO` / `TEXT` |
| uri | 引用 resource_uri；或 null |
| text | string，1–5000 字符；正则 `\S`；或 null |
| submitted_by | `BUYER` / `SELLER` / `PLATFORM` |
| submitted_at | 引用 datetime |
| verification_status | `UNVERIFIED` / `VERIFIED` / `INCONCLUSIVE` |

### return_logistics

| 字段 | 合法值与限制 |
| --- | --- |
| carrier_code | string，1–32 字符；正则 `^[A-Z0-9_]{1,32}$` |
| tracking_no | string，1–64 字符；正则 `^[A-Za-z0-9-]{1,64}$` |
| shipped_at | 引用 datetime |
| seller_received_at | 引用 datetime；或 null |
| inspection_result | `PENDING` / `PASSED` / `FAILED` / `UNKNOWN` |

### calculation_item

| 字段 | 合法值与限制 |
| --- | --- |
| order_item_id | 引用 id |
| quantity | integer，0–9999 |
| goods_refund_fen | 引用 money |
| discount_adjustment_fen | 引用 money |

### tool_result

| 字段 | 合法值与限制 |
| --- | --- |
| calculation_id | 引用 id |
| goods_refund_fen | 引用 money |
| shipping_refund_fen | 引用 money |
| discount_adjustment_fen | 引用 money |
| rule_version | string，1–7 字符；正则 `^[0-9]{1,3}\.[0-9]{1,3}$` |
| items | array，1–100 项；每项引用 calculation_item |

### processing_event

| 字段 | 合法值与限制 |
| --- | --- |
| event_id | 引用 id |
| operation_id | 引用 id |
| occurred_at | 引用 datetime |
| actor | `AGENT` / `SELLER_STAFF` / `SYSTEM` |
| action | 引用 action |
| from_status | 引用 workflow_status |
| to_status | 引用 workflow_status |
| rule_refs | array，0–20 项；每项引用 rule_ref；元素去重 |
| reason | string，1–2000 字符；正则 `\S` |
| tool_result | 引用 tool_result；或 null |

### ticket

| 字段 | 合法值与限制 |
| --- | --- |
| ticket_id | 引用 id |
| platform_refund_id | 引用 platform_id；或 null |
| order_id | 引用 id |
| seller_id | 引用 id |
| buyer_id | 引用 id |
| revision | 引用 revision |
| platform_refund_version | string，1–64 字符；正则 `^[A-Za-z0-9_.:-]{1,64}$`；或 null |
| created_at | 引用 datetime |
| updated_at | 引用 datetime |
| response_deadline_at | 引用 datetime；或 null |
| refund_phase | `ONSALE` / `AFTERSALE` / `UNKNOWN` |
| platform_status | 引用 platform_status；或 null |
| workflow_status | 引用 workflow_status |
| request | 引用 request |
| evidence | array，0–20 项；每项引用 evidence |
| return_logistics | 引用 return_logistics；或 null |
| processing_history | array，0–1000 项；每项引用 processing_event |

### allocation

| 字段 | 合法值与限制 |
| --- | --- |
| order_item_id | 引用 id |
| discount_fen | 引用 money |

### promotion

| 字段 | 合法值与限制 |
| --- | --- |
| promotion_id | 引用 id |
| type | `SHOP_THRESHOLD_COUPON` / `SHOP_DISCOUNT` / `PLATFORM_PROMOTION` / `OTHER` |
| name | string，1–100 字符；正则 `\S` |
| threshold_fen | 引用 money；或 null |
| discount_fen | 引用 money |
| eligible_item_ids | array，1–100 项；每项引用 id；元素去重 |
| refund_policy_rule_ref | 引用 rule_ref |
| allocations | array，1–100 项；每项引用 allocation |

### order_item

| 字段 | 合法值与限制 |
| --- | --- |
| order_item_id | 引用 id |
| platform_order_item_id | 引用 platform_id；或 null |
| product_id | 引用 id |
| sku_id | 引用 id |
| title | string，1–20 字符；正则 `\S` |
| category | `FOOD` / `DIGITAL_ACCESSORY` / `OTHER` |
| quantity | 引用 quantity |
| unit_price_fen | 引用 money |
| line_amount_fen | 引用 money |
| allocated_discount_fen | 引用 money |
| paid_fen | 引用 money |
| refunded_fen | 引用 money |
| refunded_quantity | integer，0–9999 |
| active_ticket_ids | array，0–100 项；每项引用 id；元素去重 |
| shipped_at | 引用 datetime；或 null |
| delivered_at | 引用 datetime；或 null |
| supports_no_reason_return | boolean / null |
| no_reason_days | integer，1–365；或 null |
| no_reason_condition | `SEALED_REQUIRED` / `INTACT_REQUIRED` / `NOT_SUPPORTED` / `UNKNOWN` |
| warranty_expires_at | 引用 datetime；或 null |

### order

| 字段 | 合法值与限制 |
| --- | --- |
| order_id | 引用 id |
| platform_trade_id | 引用 platform_id；或 null |
| seller_id | 引用 id |
| buyer_id | 引用 id |
| revision | 引用 revision |
| trade_status | 引用 trade_status |
| platform_trade_status | 引用 platform_status；或 null |
| created_at | 引用 datetime |
| paid_at | 引用 datetime；或 null |
| completed_at | 引用 datetime；或 null |
| currency | 固定值 `CNY` |
| goods_paid_fen | 引用 money |
| shipping_paid_fen | 引用 money |
| total_paid_fen | 引用 money |
| shipping_refunded_fen | 引用 money |
| promotions | array，0–20 项；每项引用 promotion |
| items | array，1–100 项；每项引用 order_item |

### policy

| 字段 | 合法值与限制 |
| --- | --- |
| policy_id | 引用 id |
| version | string，1–7 字符；正则 `^[0-9]{1,3}\.[0-9]{1,3}$` |
| uri | 引用 resource_uri |

### seller

| 字段 | 合法值与限制 |
| --- | --- |
| seller_id | 引用 id |
| shop_id | 引用 id |
| shop_name | string，1–100 字符；正则 `\S` |
| platform | 固定值 `TAOBAO` |
| policy | 引用 policy；或 null |

### historical_order_item

| 字段 | 合法值与限制 |
| --- | --- |
| order_item_id | 引用 id |
| title | string，1–20 字符；正则 `\S` |
| quantity | 引用 quantity |
| paid_fen | 引用 money |

### historical_order

| 字段 | 合法值与限制 |
| --- | --- |
| order_id | 引用 id |
| paid_at | 引用 datetime |
| total_paid_fen | 引用 money |
| trade_status | 引用 trade_status |
| items | array，1–100 项；每项引用 historical_order_item |

### historical_after_sale

| 字段 | 合法值与限制 |
| --- | --- |
| ticket_id | 引用 id |
| order_id | 引用 id |
| order_item_id | 引用 id |
| quantity | 引用 quantity |
| created_at | 引用 datetime |
| service_type | 引用 service_type |
| reason_code | 引用 reason_code |
| workflow_status | 引用 workflow_status |
| successful_refund_fen | 引用 money |

### buyer

| 字段 | 合法值与限制 |
| --- | --- |
| buyer_id | 引用 id |
| seller_id | 引用 id |
| historical_orders | array，0–1000 项；每项引用 historical_order |
| after_sales | array，0–1000 项；每项引用 historical_after_sale |
