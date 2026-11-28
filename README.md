# 小店盾 (ShopShield v2) —— 电商小店「售后退赔判定与风控」智能体设计与实现

面向深圳河套学院秋令营实训 **课题一** 构建的端到端实战智能体系统，完整覆盖 **可运行智能体、去喂饭化多模态规则推理与工具闭环、24类深水区异常分支、SQLite 原子状态写入、在线威胁记忆自进化与双栏可视化现场演示**。

---

## 一、 核心架构与方法流派矩阵

本仓库实现了 **6 种主流 Agent 方法流派** 的同沙盒公平对比：

| 编号 | 方法流派 | 核心机制 |
| :--- | :--- | :--- |
| **`M1_Vanilla_ReAct`** | 传统自由单循环基线 | 单一大提示词 + 裸读写工具，无渐进式技能与代码级门禁 |
| **`M2_Static_Workflow_DAG`** | 仿 LangGraph 单槽位刚性状态机 | 固定顺序执行 `锁定单号 -> 查单/物流/图谱 -> 单工单裁决`，暴露跨多单复合操作短板 |
| **`M3_Deontic_Planner`** | 道义逻辑与符号算账规划器 | 对标 RuleArena，强制先列算账等式（满减实付、拆封赠品扣除、7天价保）再执行动作 |
| **`M4_MAD_Risk_Committee`** | 多智能体红蓝庭审委员会 | 客户体验官 vs 反欺诈检察官双视角辩论 + 期望损失最小化首席仲裁长 |
| **`M5_ExpeL_Threat_Memory`** | 判例记忆与自进化智能体 | 挂载检索增强反欺诈威胁记忆库（`data/threat_memory.json`），免疫套话截图与假丢件骗局 |
| **`M6_ShopShield_Pi_Unified`** | **本店主推融合架构** | `pi` 极简事件循环 + 渐进式 `.pi/skills/*.md` + `on_tool_call` 7条形式化不变量硬护栏 + 威胁记忆自进化 |

---

## 二、 目录结构

```text
slaiproj/
├── .pi/                                    # 原生 pi 智能体声明式规则与插件资产
│   ├── SYSTEM.md                           # 售后裁决智能体系统契约
│   ├── models.json                         # 多模型路由配置
│   ├── extensions/shop-shield.ts           # 原生 pi TypeScript 插件（注册客观工具 + tool_call 护栏）
│   └── skills/                             # 三大模块化 SOP 技能包
│       ├── order-triage/SKILL.md           # 多单消歧、同轮跨双单复合操作、模糊图追问、在途竞态与幂等
│       ├── category-refund-rules/SKILL.md  # 满减拆单实付、拆封赠品扣除、7天价保、五类商品细则
│       └── fraud-risk-control/SKILL.md     # 团伙图谱穿透、空包称重核验、面单OCR比对与越权防御
├── shopshield/
│   ├── config.py                           # 环境配置与多模型 502 自动无感故障转移客户端 (FailoverClient)
│   ├── db.py                               # 去喂饭化 SQLite 建表、24场景种子数据与 Before->After 状态 Diff
│   ├── tools.py                            # 原始客观信号读取工具、VLM多模态提取、图谱查询与原子写库事务
│   ├── harness.py                          # M1~M6 六大方法引擎与 7 条形式化工具边界拦截器
│   ├── attacker.py                         # 多画像红方买家操作模拟器（支持发话术、传图、并发双击）
│   ├── scenarios.py                        # 6大维度 × 4题 = 24道深水区场景 + 客观数据库代码验证器
│   ├── benchmark.py                        # 6×24×2 主评测矩阵 + 跨模型缩放实验并发运行器
│   └── server.py & static/index.html       # 双栏可视化现场演示工作台（含店主审批与威胁记忆在线沉淀）
├── data/
│   ├── images/                             # 9张 Nano Banana 逼真售后凭证图（带真实 EXIF 与 SHA256 指纹）
│   ├── threat_memory.json                  # 可在线自进化的反欺诈威胁判例记忆库
│   └── vlm_observations_cache.json         # 多模态视觉模型提取的客观图像信号缓存
├── docs/
│   └── defense_playbook.md                 # 5分钟逐分钟汇报讲稿 + 10道同课题互问攻防锦囊
├── outputs/
│   ├── benchmark_summary.md                # 六大方法与跨模型评测完整 Markdown 报告
│   └── benchmark_report.json               # 全量实验原始轨迹与判分 JSON
├── start_workbench.bat                     # 一键启动双栏演示工作台 (http://127.0.0.1:8088)
├── run_benchmark.bat                       # 一键运行全量对比评测矩阵
└── start_pi_cli.bat                        # 一键启动原生 pi 终端扩展模式
```

---

## 三、 快速使用指南

1. **打开现场演示台（已后台启动）**：浏览器直接访问 **http://127.0.0.1:8088**（或双击 `start_workbench.bat`）。
2. **查看 5 分钟汇报讲稿与互问攻防题库**：打开 `docs/defense_playbook.md`。
3. **重跑基准实验**：执行 `.venv\Scripts\python.exe -u -m shopshield.benchmark --k 2 --workers 12`。
