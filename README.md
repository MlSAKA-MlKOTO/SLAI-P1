# V3 售后退款计算工具

本分支交付普通家居日用品店的 V3 售后规则及只读金额计算工具。Python 3.10+，仅使用标准库，无须安装依赖或配置 API Key。

`lyy` 是独立起点，不继承 `master` 的应用文件。本工具未接入原有数据库、智能体或支付流程；与原系统集成时，由调用方选择对应规则版本和店铺场景。

## 文件

| 文件 | 用途 |
|---|---|
| [V3 规则](docs/店铺售后与风控规则_v3.md) | 店铺、用户及智能体共同遵守的业务协约 |
| [计算模块](shopshield/refund_calculator.py) | 纯计算函数、工具参数 Schema、JSON 命令行入口 |
| [输入样例](docs/examples/refund_v3.json) | 首次退货结果为负、最终退零元的完整输入 |
| [测试](tests/test_refund_calculator.py) | 规则算例、历史结算、输入校验和 CLI 验证 |

## 快速调用

在仓库根目录执行：

```bash
python3 -B -m shopshield.refund_calculator < docs/examples/refund_v3.json
python3 -B -m shopshield.refund_calculator --schema
python3 -B -m unittest discover -s tests -v
```

第一条输出一行 JSON：`status` 为 `calculated`，`raw_difference_fen` 为 `-1000`，`refund_fen` 为 `0`。金额单位均为分。

Python 内调用：

```python
import json
from pathlib import Path
from shopshield.refund_calculator import calculate_refund_v3, TOOL_SCHEMA

snapshot = json.loads(Path("docs/examples/refund_v3.json").read_text(encoding="utf-8"))
result = calculate_refund_v3(**snapshot)
```

将 `TOOL_SCHEMA` 的名称、描述及参数 Schema 注册到智能体框架；工具被调用时，将解析后的参数传给 `calculate_refund_v3(**arguments)`，把结果 JSON 返回给智能体。模块不依赖具体 LLM 或 Agent 框架。

## 输入契约

所有字段必填，不接受额外字段。无活动时 `promotion` 填 `null`。Schema 以 `--schema` 输出为准。

| 字段 | 类型与含义 |
|---|---|
| `rules_version` | 固定 `"3.0"` |
| `currency` | 固定 `"CNY"` |
| `settlement_type` | `STANDARD_NO_REASON` 标准无理由退货；其他值见下文 |
| `has_pending_processing` | 布尔值；本订单此前是否有未完成的退货、验收、退款等处理，不含当前申请 |
| `goods_paid_fen` | 原订单商品实付，非负整数 |
| `goods_refunded_fen` | 累计已成功退款，非负整数，预估和在途金额不计入 |
| `promotion` | `null` 或含 `threshold_fen`、`discount_fen` 的对象，满足门槛 > 优惠 > 0 |
| `items` | 原订单全部商品明细，非空数组，包含已处理完的明细 |
| `return_items` | 本次拟退明细，非空数组 |

`items` 每项：

| 字段 | 含义 |
|---|---|
| `order_item_id` | 非空字符串，同一订单内唯一 |
| `unit_price_fen` | 下单时满减前成交单价，非负整数 |
| `quantity` | 原购买数量，正整数 |
| `processed_quantity` | 此前已完成退货或退款对应数量，包含零元退货，非负整数 |

`return_items` 每项包含 `order_item_id` 和正整数 `quantity`。同一明细在数组中只出现一次；退多件时合并数量。

布尔值、浮点数、数字字符串均不能用作金额或数量。

### 与协作项目数据的映射

字段沿用整数“分”和 `_fen` 命名。由订单适配层提取当前申请关联的订单及商品，合计历史成功商品退款为 `goods_refunded_fen`，映射本次申请到 `return_items`。

`processed_quantity` 是计算工具的独立输入字段：应从已完成服务记录汇总，包含退款为零的已完成退货，不能只依据支付流水。订单存在其他未完成工单时设置 `has_pending_processing=true`。

本工具返回整单本次核定额，不分摊到商品子单，不限制为下单时各商品的优惠分摊实付额；这符合本版的整单满减重算规则。子单分摊及写回格式由后续适配层处理。

## 算法与结果

1. 校验结构、商品数量、活动和原实付，检查历史记录的基本一致性。
2. 扣除历史已处理商品及本次拟退商品，合计保留商品金额。
3. 原单享受优惠且保留金额仍达到门槛时，保留原优惠，否则优惠为零。
4. 计算：

```text
剩余应付 = 保留商品金额 − 退货后有效优惠
剩余实付 = 原实付 − 历史成功退款
重算差额 = 剩余实付 − 剩余应付
本次退款 = max(0，重算差额)
```

负数归零属于正常结算，不转人工、不追款。后续仍按整单计算。退货顺序可能影响部分退货累计金额，全部符合条件的商品退完后累计退还原实付；详细算例见 V3 第七节。

### 返回状态

| `status` | 含义及调用方动作 |
|---|---|
| `calculated` | 已得到计算方案，按业务条件继续确认、验收和执行 |
| `blocked` | 上一笔处理尚未完成，确认结果后重新读取快照再计算 |
| `needs_review` | `MERCHANT_RESPONSIBILITY`、`MIXED` 或 `ADJUSTED`，按 R-036 人工结算 |
| `error` | 输入或账目有误，按错误码修正或核查 |

只有 `calculated` 包含 `refund_fen`；其他状态没有可执行金额。CLI 正常计算或输出 Schema 时退出码为 0，其他业务状态或输入错误退出码为 2；结果 JSON 输出至标准输出。

常见错误码：`INVALID_JSON`、`INVALID_INPUT`、`INVALID_PROMOTION`、`PAYMENT_MISMATCH`、`HISTORY_MISMATCH`、`DUPLICATE_ITEM`、`DUPLICATE_RETURN_ITEM`、`UNKNOWN_ITEM`、`QUANTITY_EXCEEDED`、`REFUND_EXCEEDED`。等待处理返回 `PENDING_PROCESSING`，非标准结算返回 `NON_STANDARD_SETTLEMENT`。

### 正常结果中的金额

| 字段 | 含义 |
|---|---|
| `original_goods_fen` / `original_discount_fen` | 原商品总额与原优惠 |
| `goods_paid_fen` / `goods_refunded_fen` | 原实付与历史成功退款 |
| `remaining_paid_fen` | 剩余实付 |
| `return_goods_fen` / `retained_goods_fen` | 本次拟退商品金额与退货后保留商品金额 |
| `discount_before_fen` / `effective_discount_fen` | 退货前后有效优惠 |
| `remaining_due_fen` | 退货后剩余应付 |
| `raw_difference_fen` | 归零前的重算差额，允许为负 |
| `refund_fen` | 最终本次退款，最低为零 |

`requires_zero_refund_confirmation=true` 表示寄回前需要用户确认零元方案；`payment_required=false` 表示该方案无须调用支付工具。正额结果的 `payment_required=true` 仅表示需要支付步骤，不表示已授权或已执行付款。`rule_ids` 提供计算条款编号。

## 调用方负责的业务流程

计算函数不修改输入、不写文件或数据库、不调用网络、不更新订单或发起支付；重复计算同一快照得到同一结果。

调用方从受控订单系统读取快照，确认身份、店铺规则、售后资格、责任归属及无运费和复杂优惠后调用；历史检查仅用于发现明显不一致，不代替完整账本核对。

- 正额退货退款：验收通过后重新核算，成功支付后更新累计退款和对应已处理数量。
- 零元退货：寄回前告知并取得确认，验收通过后仅更新已处理数量，累计退款不变，记录“退货完成，退款零元”。
- 处理中：保留数量占用，不提前加入已完成数量。支付结果未知时查询原请求，避免重复支付。
- 并发：计算和执行间使用订单版本校验及订单级串行处理，资金执行使用幂等键。不能直接执行过期快照的计算结果。

## 验证范围

测试覆盖 V3 的门槛临界、连续退货、零元后续、顺序差异、多件与分币金额、重复和超量申请、历史错账、未完成处理、非标准结算、JSON CLI 和工具 Schema。另遍历 50 种完整退货顺序，验证不超退且最终累计退款等于原实付。
