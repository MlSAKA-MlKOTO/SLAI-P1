# 小店盾 · 单智能体售后工作台

普通家居日用品店的单 pi 智能体，使用 lyy 分支 V3.0 店铺规则和确定性退款计算器，完成读取事实、规则核验、金额核算、模拟执行和状态回写。

## 启动

需要 Node.js 22 和 Python 3.10+，在 devbox 项目目录运行：

```sh
npm ci
npm start
```

浏览器访问 `http://127.0.0.1:8812/`。本机通过 SSH 转发访问：

```sh
ssh -N -L 8812:127.0.0.1:8812 devbox
```

默认模型 `qwen3.8-flash`，可在页面切换已配置模型。服务端读取 `DASHSCOPE_API_KEY`，或解析 devbox 现有 `~/.codex/dashscope.env`；也支持 `.env` 中的 OpenAI 兼容接口配置。密钥只在服务端使用。订单、仓库、支付和人工任务都是课堂模拟。

## 唯一工单输入

普通工单、两个异常案例和用户新建案例都使用 `data/case.schema.json` 的同一结构。输入文件直接是工单对象，字段为：

`case_id`、`title`、`reference_now`、`buyer_profile`、`order_record`、`request`、`evidence_catalog`、`fulfillment`。

不接受额外包装、剧本、回合、未来消息或商家授权事件字段。商品名最多20字符，申请说明最多500字符，金额为普通JSON数字（元，最多两位小数）。完整约束见 [Agent输入字段规范.md](Agent输入字段规范.md)。

- [金额异常 JSON](data/examples/abnormal_amount.json)：负差额统一退款0元，不追款或扣款，等待用户确认。
- [图片异常 JSON](data/examples/abnormal_image.json)：买家照片与订单商品不符，真实视觉读取后转人工核查。
- [普通 JSON 示例](agent_input.example.json)。

## 前端操作

“普通工单”保留十条原有案例；“异常演示”只显示上述两个标准工单；“我的案例”显示通过同一校验保存的用户工单。所有案例共用查看JSON、运行pi智能体、核算、规则与工具轨迹界面。

“新建案例”直接编辑或导入标准工单JSON，也可导出。上传图片后，只在已有 `evidence_catalog` 数组中追加 `evidence_id`、`description`、`source`、`verified`，不增加新字段。凭证ID关联服务端存储的原图，模型根据图像实际内容判断；不使用预置视觉结论。图片工单使用“运行pi agent”，普通文本工单也可使用“规则演示”。

当前申请内容统一取自 `request.description`。运行按钮只传模式和模型，不另传买家话术。退货验收、零元确认、取消停发、补证核验、支付查询和仓库履约延续原有模拟按钮。

## 工具与持久化

最初只暴露 `get_case` 和 `load_skill`；按业务阶段渐进加载：

| 技能      | 工具                                         |
| --------- | -------------------------------------------- |
| intake    | assess_request、inspect_evidence             |
| refund    | calculate_refund                             |
| risk      | check_history                                |
| execution | record_decision、execute_plan、query_payment |

退款计算沿用 lyy 的只读V3计算器，内部使用整数分。业务状态、方案、回执、工具轨迹和最终回复保存在 `runtime/state.sqlite3`。自建案例重置恢复初始JSON。图片及文件目录保存在 `runtime/lab/`（沿用已有上传存储位置），不使用剧本或运行编排表。`runtime/` 被Git忽略。

## 验证

```sh
npm test
node scripts/check_cases.mjs
```

第一条运行自动回归；第二条使用真实Qwen对同一标准JSON入口验证十个普通工单和两个异常，结果写入 `runtime/case-validation/results.json`。完整结果与采用边界见 [异常案例说明.md](docs/异常案例说明.md) 和 [困难案例实测报告.md](docs/困难案例实测报告.md)。
