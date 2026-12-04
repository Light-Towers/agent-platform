# 评审交接包：评测集成层选型与规划 — 2026-12-04

> **用途**：交给独立 agent 审核。只读评审，不修改代码/文档，不提交、不部署。
> **核查基准**：仓库 rev `cbd4c82d`（2026-12-04 静态走查 + 联网官方文档核对）；未起服务，未连 241。
> **关联件**：`docs/plans/plan-evaluation-integration-2026-12-04.md`（规划稿已升级为 v2 / D 版）。本件是 2026-12-04 送审版本；被独立评审订正的事实以 §9 为准。
> **要求**：逐条给出「成立 / 不成立 / 证据不足」，附路径+行号或 URL；不接受无证据的认同。

## 1. 一页摘要

四个候选：A 维持现状脚本；B 外部来稿（全 Langfuse 质量工程平台 + Agent 版本/发布门禁）；C 当前规划稿（git 黄金集 + Langfuse 镜像 + 自建编排）；**D 新推荐**（Langfuse SDK 本地数据集实验 + 平台只做隔离/指纹/幂等/门禁）。

推荐 D。理由：Langfuse 官方支持本地数据实验，黄金集可以留在 git，不必镜像到 Langfuse；同时沿用已部署的 241 自托管实例，不需要新平台、新凭据或数据出境。原稿 B 依赖平台并不存在的 Agent 版本/发布体系；C 多了一层数据集同步与归属问题。

最大不确定：本机 `import langfuse` 实测 `ModuleNotFoundError`；241 服务端 4.57.0、镜像内 SDK 5.1.0 对该 API 的真实行为未实测。D 未通过 G1 则回退 C。

## 2. 仓库侧事实（只读核查）

| # | 事实 | 证据 |
|---|---|---|
| R1 | 无 `agent_version` / AgentDefinition / ReleaseManager；Agent 实际是 Capability + Planner，配置读 env，无法按版本加载历史配置 | 关键词全仓 0 命中；`applications/agent_server/config.py` 的 planner 配置；`packages/agent-runtime/agent_runtime/capabilities/registry.py:87-88,235-256` |
| R2 | 已有 5 套评测实现：根 `eval/`、`applications/agent_federation/evaluation/`、`applications/knowledge-service/eval/`、`nl2sql_service/scripts/run_golden.py`、`applications/exhibition-agent/exhibition_agent/foundation/evaluation.py` | 目录清单 |
| R3 | 根 `eval/run_eval.py` 只评路由准确率，直接调 `decide_route`/`heuristic_route`；golden 15 条，`expected_keywords` 未参与判定；baseline 停在 2026-08-19 且少 3 题 | `eval/run_eval.py:29,63-76`；`eval/golden.jsonl`；`docs/plans/plan-unfinished-completion-schedule-2026-10-16.md:914-920` |
| R4 | 生产 Langfuse 接线只有 trace/observation 上报，无 dataset/experiment/score 调用 | `packages/agent-runtime/agent_runtime/tracing.py:12-33`；`applications/agent_server/agent/llm.py:21-37`；联邦 `langfuse_adapter.py:72-124` |
| R5 | 已有一份观测后端抽象，`eval`/`log_prompt`/`create_dataset`/`score` 四个方法均为 `NotImplementedError`，生产未调用 | `applications/exhibition-agent/exhibition_agent/observability/llm_obs.py:25-72,116-126`；`applications/exhibition-agent/tests/test_llm_obs.py:76-85` |
| R6 | Langfuse 单 project、单密钥对，`tenant_id` 不进 trace 属性 | `applications/agent_server/config.py:83-85,269`；R4 的 tracing 装配；`docs/plans/plan-observability-target-model-2026-10-14.md:62-70` |
| R7 | Scheduler/Recovery/租约/幂等 Store 齐备，但 `scheduler_enabled=False`、`scheduler_recovery_enabled=False`；进程内 asyncio + PG 表当队列 | `applications/agent_server/config.py:224,231`；`packages/agent-runtime/agent_runtime/execution_scheduler.py:108-113,120,339,676-756` |
| R8 | 评估请求会触发的副作用点（D/C 的隔离清单）：会话表 `agent_sessions`、Mongo checkpointer、`agent/graph.py:192` 的 `remember`、`planners/deterministic.py:310` 的 `remember`、`main.py:175` 装配的 Episodic/ProceduralSink、`api/query_router.py:501` 的 `cache_backend.set`；读点 `query_router.py:267,284` 的 `cache_backend.get` | 对应文件与行号 |
| R9 | 平台无 ORM / Repository 基类 / alembic；迁移是自研 SQL runner（001–018） | `packages/agent-runtime/agent_runtime/migrations/`；`db.py:78` |
| R10 | `GIT_REV` 只在 `Dockerfile:151-156` 写入文件与 label，Python 侧不读，`/health` 无该字段 | `Dockerfile`；2026-10-29 前端方案实测记录 |
| R11 | 版本指纹可复用 `ForensicContext`（model/prompt/capability/planner/policy 版本位） | `packages/agent-runtime/agent_runtime/forensic.py:22-43` |
| R12 | 统计比较原语已存在（配对 bootstrap、秩相关、kappa） | `packages/agent-core/agent_core/metrics/compare.py:1-45`；KS 已有 `eval/score_ragas.py` |
| R13 | Langfuse 观测栈在 241（6 个 `lf-*` 容器，4.57.0），不在 126；本机无 `langfuse` 包 | `docs/operations/env-126-inventory.md:613-631`；本机 `uv run --no-sync python -c "import langfuse"` 报 `ModuleNotFoundError` |
| R14 | 架构依赖方向：`application → agent-runtime → agent-core`；exhibition 只依赖 agent-core；lint L-4 管 langfuse/OTel extras 下界归一 | `ARCHITECTURE.md:92-99,126`；`applications/exhibition-agent/pyproject.toml:11-36`；`scripts/lint_architecture.py:924-997` |

## 3. 联网核实事实（2026-12-04 检索）

| # | 事实 | 来源 |
|---|---|---|
| W1 | Langfuse SDK 支持 `langfuse.run_experiment(data=local_data)` 与 `dataset.run_experiment(...)`；v4 与当前 SDK 下本地数据实验也出现在 Experiments，每次执行创建 trace；item-level evaluator 返回 `Evaluation(name, value, comment)`，作为 score 挂 trace；托管数据集额外提供共享用例和历史版本 | https://langfuse.com/docs/evaluation/experiments/experiments-via-sdk |
| W2 | 数据集每次 item 增改删归档产生新版本，按时间戳读取；可在指定版本上跑实验；schema 变化不产生版本；归档 item 从后续实验移除 | https://langfuse.com/docs/evaluation/experiments/datasets |
| W3 | Python `create_score(...)` 可用 `score_id` 作幂等键；**覆盖条件**是 `score_id + name + timestamp（按天粒度）` 一致，否则新增重复分；需发送完整 score | https://langfuse.com/docs/evaluation/evaluation-methods/scores-via-sdk |
| W4 | Langfuse 原生具备在线 evaluator、LLM-as-a-Judge、code evaluator、人工标注队列、Score 分析与阈值告警；历史评测上限 6 个月 / 25,000 observations；批量 LLM judge 在 v4 preview toggle 下 | https://langfuse.com/docs/evaluation/core-concepts |
| W5 | 自托管形态 Web+Worker+PG+ClickHouse+Valkey+S3；主许可 MIT，`ee/`、`web/src/ee/` 等目录单独许可；COPYRIGHT 为 ClickHouse, Inc. | https://langfuse.com/docs/deployment/self-host ； https://github.com/langfuse/langfuse/blob/main/LICENSE |
| W6 | LangSmith 有 Cloud/BYOC/自托管，但自托管是 Enterprise 附加项（需销售许可），按席位与评估次数计费 | https://docs.langchain.com/langsmith/self-hosted ； https://www.langchain.com/pricing?product=langsmith |
| W7 | Braintrust 的 experiment 是不可变可比较记录，支持 scorer/在线评分、多语言 SDK；托管优先，有 BYOC/混合数据面 | https://docs.braintrust.dev/evaluate |
| W8 | Phoenix 采用 Elastic License 2.0（非 OSI 批准），一实例一租户，OTel/OpenInference 插桩 | https://arize.com/docs/phoenix/self-hosting/license |
| W9 | promptfoo 为 MIT CLI/YAML 断言 + CI 门禁 + 红队；eval 本地跑，红队生成可能用托管服务 | https://www.promptfoo.dev/docs/intro/ ； https://github.com/promptfoo/promptfoo/blob/main/LICENSE |
| W10 | Ragas / DeepEval 为库型方案（RAG 指标 / pytest 风格 CI）；此项仅来自二手对比文章，置信度低，不建议作为选型依据 | 二手文章，待官方核实 |

## 4. 方案对比（结论摘要）

| 维度 | A 现状 | B 原稿 | C 当前规划 | D 推荐 |
|---|---|---|---|---|
| 执行真实性 | 低（只测路由函数） | 高（设计） | 高 | 高 |
| 基准归属 | 差（baseline 过期） | 差（Langfuse 独占） | 好（git 真值 + 镜像） | 好（git 真值直传） |
| 数据边界 | 无新增 | 无新增 | 无新增 | 无新增（发往内网 241） |
| 租户问题 | 无 | 未解决 | 限定管理员 | 同 C，且无托管数据集引用问题 |
| 复杂度 | 最低但不满足目标 | 最高 | 中 | 比 C 少数据集同步面 |
| 主要风险 | 5 套不可比 | 依赖不存在的能力 | SDK 细节未实测 | SDK 细节未实测（回退 C） |

外部方案结论：LangSmith 受限于内网部署与计费；Braintrust 与已部署 Langfuse 重复；Phoenix 许可证与插桩迁移成本高；promptfoo/Ragas/DeepEval 只能作为断言或指标口径参考，不能替代真实 Runtime 执行与门禁。

## 5. D 相对 C 的具体改动点

1. 删除 C 的 §4.2「git → Langfuse 数据集镜像同步」，改为本地黄金集直接传 `run_experiment(data=...)`；托管数据集推迟到 Phase 3。
2. 用 `score_id`（确定性派生自 run_id + case_id + 指标名）解决补偿写入重复；timestamp 语义按 W3 实测后固化。
3. Phase 3 优先用 Langfuse 原生 evaluator / LLM-as-a-Judge，联邦 `judge.py` 退为校准参照；Score 告警不替代平台门禁。
4. 其余（执行隔离五写点、版本指纹、019 三表、四态门禁、默认 flag 关闭）沿用 C。

## 6. 待确认项

### 6.1 必须实测（需 241 / VPN，本环境做不了）

| # | 事项 | 期望读数 / 判据 |
|---|---|---|
| G1 | 镜像内 `import langfuse; print(langfuse.__version__)`；列出 `Langfuse` 上 dataset/experiment/score 相关方法；确认 `run_experiment(data=...)`、item-level evaluator、`create_score(score_id=...)` 存在 | 与 W1/W3 方法名一致；若不存在则 D 回退 C |
| G2 | 对 241 服务端 `/api/public/health` 取版本；用唯一命名的测试数据集验证版本时间戳读取（**不碰生产黄金集**） | 服务端 4.57.0 是否支持 W2；数据集版本是否为可用快照 |
| G3 | 幂等实测：同一 synthetic trace 用相同 `score_id + name + timestamp` 写两次，再改 timestamp 写一次 | 前者只留一条，后者新增一条；确认覆盖语义与 W3 一致 |
| G4 | OTel 装配下本地实验是否真出 trace；进程结束前是否需要 flush/shutdown | 每次 case 都能按 trace id 在 `v2/observations?fields=io,usage` 读回 |
| G5 | `tenant_id`、`evaluation_run_id` 能否写进 trace 属性并在 Langfuse 读回 | 能按 run 过滤；否则实验与平台 run 无法关联 |
| G6 | 现网 `scheduler_enabled` 与双实例故障转移验收进度 | 决定编排走进程内 asyncio 还是 Scheduler |

### 6.2 待人拍板（架构性决策，需 ADR）

- D-A：Langfuse 作为 score/experiment 存储（而非自研）。
- D-B：黄金集真值在 git、Langfuse 单向或不镜像。
- D-C：编排走进程内 asyncio + PG 状态表，还是复用默认关闭的 Scheduler。
- D-D：本期访问范围限定平台管理员 + 专用评估租户，还是本期即做数据集归属/分 project。
- D-E：删除 exhibition `LLMObsBackend` 四个桩方法，还是升级为统一 Provider（后者需处理 exhibition → agent-runtime 依赖）。
- D-F：Phase 1 只做代码评分器，LLM 评分放 Phase 3。
- 总选型：D vs C（本地实验 vs 托管数据集镜像）。

### 6.3 可本地查证/需审核 agent 挑战

- 评估对话是否会被 memory sink 写进生产记忆库；`remember(...)` 两个调用点是否都在评估上下文下可达。
- 缓存命中会让模型根本不调用，评估上下文是否必须同时跳过 `get` 与 `set`；有无现成开关。
- `score_id` 覆盖条件中 timestamp 按天粒度的具体参数形式（Python `create_score` 是否显式接收 `timestamp`）。
- 本地数据实验是否把输入/输出发到所配置的 Langfuse 实例（W1 明确会发），内网实例的数据保留策略是否满足要求。
- Langfuse `ee/` 目录中是否包含本方案要用的 evaluator / experiments 能力；若有则需确认 241 当前许可边界。
- Langfuse 告警与平台 Quality Gate 是否重复建设：告警是监控，门禁是发布决策，边界是否清楚。
- 15 条黄金集的统计意义：回归判断是否需要样本量与置信区间（R12 已有原语）。

## 7. 已知争议点（请优先挑战）

1. 我最初判断「LLM-as-a-Judge 不是 Langfuse 服务端能力」，W4 显示它是原生能力，已在 D 中修正。请复核修正是否彻底。
2. D 的判断依赖 W1「本地数据实验无需托管数据集」。文档中写的是 "v4 and current SDK"；镜像内是 5.1.0，尚未实测。这是 D 的单一最大依赖。
3. W3 的幂等条件是否足以覆盖「评分已算出但写入失败后补偿」的场景；若 timestamp 每次重试都变，幂等会失效。
4. 取消数据集镜像是否削弱未来"从生产 trace 回流成测试用例"的闭环；若削弱，代价是否可接受。
5. C 方案中"平台固化样本快照"的必要性在 D 下是否仍成立（git 内容本身即固定，但 golden 文件可能在评估期间被改）。

## 8. 审阅输出格式

逐条输出：

    编号 | 结论（成立 / 不成立 / 证据不足） | 证据（路径+行号 或 URL） | 对 D/C 的影响 | 优先级（阻断 / 非阻断）

禁止：无证据判绿、仅复述本文、修改任何文件、执行部署或提交。对 6.1 中本环境做不了的项，明确标注「需 241 实测」，不要推测性判过。

## 9. 独立评审结果与订正（2026-12-04）

独立 agent 的评审结论：**架构方向有条件推荐 D，实施暂不批准**。五条挑战全部成立，已并入规划稿 v2（同目录 `plan-evaluation-integration-2026-12-04.md`）。

### 9.1 对我方原判断的订正

| 原条目 | 订正 |
|---|---|
| 基准 rev 表述 | `cbd4c82d` 的完整 sha 是 `cbd4c82dcdccb398a6bbefd87aadaa60112421ae`；规划稿当时是本地未提交文件，不在该 rev 的 Git Tree 中，不能说成"已在该 rev 中完成核查" |
| R1「平台没有版本能力」 | 措辞过强。Capability 已有 `version` / `lifecycle`（`registry.py:31-90`），缺的是完整 Agent 聚合版本与发布链。D 的指纹必须基于真实执行的 Capability 版本**集合** |
| R2「五套评测平台」 | 术语需修正：是五类评测资产（通用入口 / 领域脚本 / 提案 / 运行时函数），不可简单合并或删除 |
| R6「tenant_id 不进 trace」 | 配置与部署证据支持单 project，但"所有生产 trace 都无租户属性"仍需核对实际装配与导出属性，改为待 G5 核实 |
| R10 | 指纹数据结构存在 ≠ 自动获得部署版本；`GIT_REV` 必须显式注入 |
| R12 | 有统计比较原语 ≠ 有统计门禁；15 条样本不足以支持强回归结论 |
| R13 / G1 | 仓库依赖下界 `langfuse>=5.0.4` 不等于镜像实装版本；SDK 方法名存在更不等于 4.57.0 服务端接受该实验流程 |
| W4 / W5 / W6–W9 | W4 的"6 个月 / 25,000 条"与 preview toggle 适用范围未证实；W6–W9 只核到官方入口，具体许可/计费条款未核实，不能作为强结论 |
| G2 测试目标 | 原目标是 Hosted Dataset 版本读取，对 D 不是必要条件；改为用本地 synthetic data 在 241 端到端跑通 Experiment / Trace / Evaluator / Score，Hosted Dataset 验证推迟到 Phase 3 |
| 回退规则 | G1 失败不能自动认定 C 可行；必须实测 Hosted Dataset 实验可用。两种实验工作流都不兼容时暂停 D/C，先解决兼容性 |

### 9.2 新增的阻断性设计约束（已写入规划稿 v2）

1. **D 的依赖是一条连续链**：SDK 可用 → 服务端接受 Local Experiment → Experiment 创建 → Runtime Trace 关联 → Score 写入 → 平台可按 `evaluation_run_id` 查询 → Gate 拿到完整结果。G1/G2/G4/G5 必须成组通过。
2. **快照不只记 git_commit**：固化 `dataset_path`、`dataset_sha256`、`case_count`、`case_order_hash`、`schema_version`、`parser_version`；工作区未提交改动只有内容摘要能代表。运行开始后只用内存/持久化快照，不再读文件。
3. **统一 Evaluation Context**：覆盖 Memory、Cache 读写、Session、Checkpoint、历史消息、Sink、Tool 副作用；沿 Orchestrator → Adapter → Runtime → 各能力层传递。执行入口在"直接 Runtime"与"/query"之间二选一，不得混用。
4. **Score 唯一写入路径**：Experiment Runner 的 Evaluator 返回值负责正常评分；`create_score` 仅用于独立评分/补偿/重评；补偿复用 `score_id + name + 固定 timestamp`，只补 Score 不重跑 Agent。
5. **禁止双重调度**：Orchestrator 管 Run 状态/权限/配额，Experiment Runner 管 Case 级并发，Agent Execution Adapter 管真实 Runtime 调用，Quality Gate 管判定。
6. **五态门禁**：PASS / FAIL / **INCONCLUSIVE** / ERROR / INCOMPLETE；Run 执行状态与 Gate 决策分开字段。15 条样本只能冒烟，回归判断必须报样本量与置信区间。
7. **本期门禁只叫 Evaluation Quality Decision**，不是 Agent Release Gate。
8. **Provider 放在应用集成层** `applications/agent_server/evaluation/`，不下沉 `agent-core`，exhibition 的抽象不升级为跨应用 Provider。

### 9.3 当前状态

规划稿 v2 已并入以上全部内容；**未修改任何产品代码，未提交、未部署、未连 241**。所有标注"需 241 实测"的项仍为未验证，不得据此宣称方案可用。
