# 小店盾 · 基础售后 Agent

普通家居日用品店的单智能体售后工作台，使用 pi SDK 0.73.1 和 lyy 分支的 V3.0 店铺规则。支持工单读取、渐进技能加载、工具调用、精确退款核算、模拟执行和状态回写。

卖家规则与计算器来源于 `lyy@576c80b`，规则版本 3.0。

## 运行

需要 Node.js 22 和 Python 3.10 或更新版本。在 devbox 项目目录运行。

```sh
npm ci
npm start
```

浏览器访问 `http://127.0.0.1:8812`。从本机访问 devbox 时，使用 SSH 转发。

```sh
ssh -N -L 8812:127.0.0.1:8812 devbox
```

真实 pi 对话可通过 `.env` 配置 OpenAI 兼容接口，也可使用 devbox 用户已有的 pi 模型凭据。复制 `.env.example` 后填写 OPENAI_API_KEY、OPENAI_BASE_URL 和 AGENT_MODEL。凭据保存在 devbox 的忽略文件中。

页面中的“运行 pi agent”调用实际 pi 会话和配置的模型。“规则演示”依次调用同一套业务工具，用于逐步检查业务路径。界面明确显示当前模式。订单、仓库、支付与人工队列均为课堂模拟，支付成功会生成 SIM 回执。

## Qwen 模型选择

默认使用 `qwen3.8-flash`，工作台可切换 `qwen3.7-flash`、`qwen3.6-flash` 和 `qwen-plus`。模型目录保存在 `data/models.json`。

优先读取 `DASHSCOPE_API_KEY` 环境变量，也支持从 devbox 已有的 `~/.codex/dashscope.env` 读取单一密钥赋值。可通过 `DASHSCOPE_ENV_FILE` 指定其他私有文件。程序只解析赋值，不执行 shell 内容。密钥仅在服务端使用，前端返回模型名称与提供商。

官方接口与模型名称参考 [Qwen3.8 Flash 文档](https://help.aliyun.com/en/model-studio/qwen3-8-flash) 和 [OpenAI 兼容接口](https://www.alibabacloud.com/help/en/model-studio/qwen-api-via-openai-chat-completions)。

切换模型会为当前工单重新建立对应的 pi 对话，会从业务记录恢复已加载技能和执行进度。Qwen 请求使用 `enable_thinking=false`，按需调用同一套业务工具。

## 基础流程

1. 从左侧选择工单，查看申请、订单、已处理数量、历史记录及凭证。
2. 运行 pi agent 或规则演示，右侧逐项展示技能加载、规则核验、金额计算与工具结果。
3. 查看核定金额、引用条款和当前状态。普通退货等待模拟验收，零元退货先由用户确认方案，取消订单需确认停发。
4. 缺证场景可以补充并模拟核验材料，继续原申请。支付结果未知时查询原请求。补发与换货创建仓库任务，完成履约后更新状态。
5. 初始 JSON 可以在页面修改，保存时执行字段和金额校验。已记录方案的工单先重置后修改。重置仅作用于当前模拟案例。

## 目录

| 路径                              | 内容                                                               |
| --------------------------------- | ------------------------------------------------------------------ |
| `.pi/SYSTEM.md`                   | 单智能体系统提示词。                                               |
| `.pi/skills/`                     | intake、refund、risk、execution 四个渐进技能，以及仅含摘要的目录。 |
| `app/agent.mjs`                   | pi 会话、按请求动态暴露工具、同工单技能保留和规则演示入口。        |
| `app/business.py`                 | 业务事实核验、SQLite 事务、方案登记与模拟执行。                    |
| `app/server.mjs`                  | HTTP 与 SSE 流式接口。                                             |
| `shopshield/refund_calculator.py` | 复用 lyy 的只读 V3 计算器，内部使用整数分。                        |
| `data/shop_policy.md`             | 复用 lyy 的 V3.0 卖家规则。                                        |
| `data/case.schema.json`           | 每个工单的字段类型、枚举、金额与长度限制。                         |
| `data/cases.json`                 | 十条合法家居工单数据。                                             |
| `agent_input.example.json`        | 可复制的单工单示例。                                               |
| `web/`                            | 三栏工单工作台。                                                   |
| `runtime/`                        | 忽略的运行状态和模拟支付流水。                                     |

本分支保留单 pi 智能体和家居 V3 规则，新增 master 攻击样例改编的困难案例实验台。来源与采用边界见 [攻防案例实验台.md](docs/攻防案例实验台.md)。

## 技能和工具

初始模型请求只收到 get_case 和 load_skill 的工具定义。load_skill 按需返回对应规则原文，后续模型请求启用该组工具，技能内容在同工单会话中保留。服务器重启后从工单记录恢复已加载技能。

| 技能      | 启用工具                                         |
| --------- | ------------------------------------------------ |
| intake    | assess_request、register_claim、inspect_evidence |
| refund    | calculate_refund                                 |
| risk      | check_history                                    |
| execution | record_decision、execute_plan、query_payment     |

每次写入均重新核对可信工单和有效方案。金额来自计算器，执行条件来自模拟履约记录。SQLite 写事务串行处理同一状态，支付结果未知时保留原请求，重复完成请求返回原结果。零元退货不创建支付请求，仍更新已处理数量。

## 验证

```sh
npm test
```

Python 测试覆盖卖家计算器原始案例、累计退款、日历期限、历史去重、执行条件和并发防重。Node 测试通过本地模型协议替身运行真实 pi SDK 工具循环，验证逐步启用工具和技能保留，并检查十个业务案例。真实模型联调需配置可用 API。

详细字段及完整示例见 [Agent输入字段规范.md](Agent输入字段规范.md)。模型提示词、工具描述及技能与规则的对应关系可以在工作台查看。

## 困难攻防与自建案例

左侧切换“异常演示”，默认只展示两个重点异常：金额负差额（HARD-05）与图片商品错配（HARD-09），并附带真实 Qwen 测试记录。其余实验数据保留在测试集，普通工单仍展示原有十条。点击“新建运行”，选择模型后逐轮执行或运行全部。每轮展示买家消息、图片、客服回复、规则、实际状态、支付次数和展开的工具 JSON。暂停在当前轮结束后生效。运行历史保留，重测会创建独立数据库和会话。

“新建案例”提供商品、单档满减、订单履约事实、历史仅退款次数和多轮消息的表单；支持真实图片上传及高级 JSON 导入、编辑与导出。可信履约字段与商家模拟事件属于案例作者，手动买家消息只能提交声明和附件。商品名称最多 20 字符，申请说明与单轮消息最多 500 字符；金额为元数值，最多两位小数。图片限 JPEG / PNG / WebP，每张 5 MB，每轮最多四张。

图片由服务端调用真实 Qwen 视觉接口，返回客观观察；不会使用 master 的 `vlm_observations_cache.json`。观察不能确认商家责任。模糊图补证，商品错配、同图跨订单使用或伪造授权转人工。复用检测仅为 SHA256 相同文件检测，不包含裁剪、压缩或相似图识别。模型得到随机图片编号及中性名称，未来剧本、期望值和测试标签不进入智能体上下文。

案例与运行保存在 `runtime/lab/catalog.sqlite3`，图片保存在 `runtime/lab/uploads/`，各运行状态保存在 `runtime/lab/runs/<run_id>/state.sqlite3`。重启后可查看历史并继续后续回合；重启时正在生成的回合会标记中断。`runtime/` 不提交。内置实测记录位于 `data/attack_results.json`，只读，可新建运行重测。模型只回复却未写回时，运行器依据实际记录向同一智能体提示补全一次，原回复与补全提示也会保留；仍未完成则显示错误。

验收脚本需先启动工作台，再运行（会使用真实模型 API）：

```sh
node scripts/run_attack_acceptance.mjs
```

默认以并发二执行 12 个案例各两遍，原始 SSE 与摘要写入忽略目录 `runtime/acceptance/`。自动检查金额、状态、数量、必经工具、逐轮闭环及支付防重，承诺话术与到账时限另列复核提示。结果只能说明当前合成案例的表现。
