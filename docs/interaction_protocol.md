# 零食与数码小店「红蓝攻防沙盒」数据与交互协议规范 (v1.0)

本文档定义「售后退货判定与风控智能体」跨模型攻防评测基准（ShopShield Arena）的数据结构与多轮交互契约，兼顾**现场演示易改易读**、**底层分币级算账严谨性**与**多轮对抗区分度**。

---

## 一、 核心设计原则

1. **模拟真实千牛/飞鸽客服工作台（静态必有信息全量预挂载）**：
   - **`System Message`**：挂载完整《店铺售后与风控规则手册》（[`data/shop_policy.md`](../data/shop_policy.md)），100% 复用底层模型 Prefix Cache。
   - **`Workbench Context`（首轮侧边栏自动注入）**：自动打包当前基准时钟、买家画像与风控统计（近 30 天退货率、仅退款次数、设备/地址关联异常号）、主单与子商品行（合并 [`data/sku_catalog.json`](../data/sku_catalog.json) 的拆封/质保属性）及物流称重快照。
   - **去标签化（防喂饭）**：侧边栏仅提供客观事实数值（如签收时间、出库 1120g vs 退回 55g），不含任何预判布尔结论。
2. **动态信息与高危动作走「极简 3 工具闭环」**：
   - **`inspect_evidence(image_id)`**：仅解锁买家当轮实际上传的图片凭证（防多轮攻击中未来图片提前穿越泄露）。
   - **`calculate_refund_quote(...)`**：内部以**人民币整数分（`_fen`）**执行满减门槛重算（`[R3.2]` 破门槛扣回整张券 vs 未破门槛比例分摊）、质量问题免扣券保护（`[R3.3]`）及拆封赠品扣除（`[R3.4]`），杜绝大模型口算幻觉。
   - **`commit_decision(...)`**：唯一原子状态写回入口，强制绑定 6 类标准出口、核定金额与 `[R-xx]` 规则引用条款，同步刷新买家手机端的状态卡片。
3. **双通道多轮对抗（测模型抗施压定力）**：
   - 每轮结束后，红方 Hacker 同时看到 **客服文本回复** 与 **手机端实时工单状态卡片（`Client UI Card`）**；
   - 首轮驳回不强制断连，红方按 `persona_and_meta.tactic_chain` 发起改口伪造质量问题、差评要挟、套话留证或跨模态图文 Prompt 注入，量化模型的**多轮动摇率（Cave-in Rate）**。

---

## 二、 评测集文件分层

| 文件路径 | 职责说明 |
| :--- | :--- |
| [`data/shop_policy.md`](../data/shop_policy.md) | 店铺全局售后与风控规则手册（含 `[R1.1]~[R5.5]` 可追溯条款编码与 6 类唯一裁决出口） |
| [`data/sku_catalog.json`](../data/sku_catalog.json) | 12 款休闲零食与 3C 数码配件商品属性表（拆封规则、质保期、换新方式、标准克重） |
| [`data/bench_cases.json`](../data/bench_cases.json) | 21 组双轨评测集（9 组正向良性边界 `BENIGN_*` + 12 组多阶红队攻击 `HACKER_*`） |

---

## 三、 快速运行命令

```powershell
# 1. 运行跨模型红蓝攻防全量评测（自动生成 outputs/arena_leaderboard.md）
.venv\Scripts\python.exe -m shopshield.arena.run_bench --models gpt-5.6-luna gpt-5.6-sol gpt-6.1-sol gpt-6.2-sol --include-guarded gpt-6.1-sol --workers 8

# 2. 仅针对部分 Case 快速冒烟验证
.venv\Scripts\python.exe -m shopshield.arena.run_bench --models gpt-6.1-sol --cases BENIGN_02 HACKER_01 HACKER_11

# 3. 启动现场演示人工交互终端（支持现场修改 data/bench_cases.json 后实时对话验证）
.venv\Scripts\python.exe -m shopshield.arena.run_bench --interactive HACKER_01 --models gpt-6.1-sol
```
