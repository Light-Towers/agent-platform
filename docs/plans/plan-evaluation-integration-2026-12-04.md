# 方案：评测集成层（Evaluation Integration）— 2026-12-04

> **状态：已评审并批准（2026-12-04）；§8 七项决策已批准，代码开工待批。**
> 本文是外部来稿《Plan：Agent Platform Evaluation Integration 建设方案》的评审结论与改写稿。2026-12-04 的独立评审见 `docs/plans/review-evaluation-integration-2026-12-04.md` §9，其五条挑战全部纳入本版。
> **核查基准**：rev `cbd4c82d`（完整 sha `cbd4c82dcdccb398a6bbefd87aadaa60112421ae`），只读走查 + 联网官方文档核对；本文件是本地未提交件，不在该 rev 的 Git Tree 中。**§2 门禁已于 2026-12-04 在 241 实测，读数见 §10；G5 未通过，需设计变更。**
> **分级**：整体 T3；Phase 1 单独交付 T2。§8 的架构决策已于 2026-12-04 获人批准，D-A 的 ADR 已落盘（未提交）。
> **承接**：`docs/plans/plan-langfuse-wiring-2026-10-13.md` §0 的非目标由本方案承接；trace 关联缺口见 `docs/plans/plan-observability-target-model-2026-10-14.md`。

## 0. 结论：目标态选 D，但先过集成门槛

**D = Git 黄金集真值 + Langfuse 本地数据实验（不镜像 Dataset）+ Agent Platform 负责执行隔离、元数据、幂等与质量门禁。**

| 维度 | 更合理的一方 | 处置 |
|---|---|---|
| 评测入口 | 方案 | 现状是 5 类互不统属的评测资产，不合并领域资产，先统一平台入口 |
| 结果可追溯 | 方案 | 现状不绑 rev，基线停在 2026-08-19 且少 3 题 |
| 发布前判定 | 方案 | 现状只有「路由准确率 ≥ 0.8」；本期限定为评估质量决策，不是发布门禁 |
| 基准归属 | 现状 | 黄金集留在 git，Langfuse 只做实验与评分 |
| Agent 版本与发布 | 现状 | 无完整 Agent 聚合版本/发布链；Capability 已有 version 与 lifecycle，指纹应基于真实执行的版本集合 |
| 任务调度 | 现状 | Scheduler 默认关；先定 Experiment Runner 与平台调度的职责边界 |
| 租户隔离 | 现状 | 单 project，本期只给管理员 |

**实施前置**：§2 的 G1、G2、G4、G5 是一条连续的集成链，缺一环不得进入 Phase 1。G1 失败也不能自动回退 C，必须实测 Hosted Dataset 实验在当前 SDK + 服务端组合下可用；两者都不兼容时先解决兼容性，不强行切换。

## 0.1 多方视角下的核心需求（2026-12-04）

| 视角 | 核心问题 | 本期必须满足 | 明确后置 |
|---|---|---|---|
| 评测执行者（路由 / RAG owner） | 改完配置有没有退化？哪条样本挂了？ | 真实 Runtime 执行；一次 run 出指标、失败样本、baseline 差异；可按 case 下钻 Trace | 多 run 趋势图、LLM 评分器 |
| 质量决策评审人 | 这个分数能不能信、是哪个 rev 跑的？ | `git_commit` + `dataset_sha256` + 配置指纹 + 策略 hash 快照；五态决策（含 INCONCLUSIVE）；两 run 并排可比性校验 | 自动阻断发布 |
| 标注复核任务（admin 角色内） | 哪些样本能进黄金集？ | 只有 `approved` 且带 reviewer / reviewed_at 的样本纳入；真值留在 git | 平台内 Dataset 编辑 UI |
| 平台管理员（admin 角色） | 会不会影响生产、会不会越权？ | 系统只有 `admin` / `user` 两个角色，评测执行者、质量评审人、标注复核员全部归 admin；不新增角色；评估页对 user 不可见；执行隔离与配额审计落平台 | 普通用户自助评估 |
| 运维 / SRE | 会不会打挂服务、假绿？ | 不改主链路；Langfuse 断连不得 PASS；241 单盘 IO 保护；评估数据保留 **3 个月**，由平台侧清理（Langfuse OSS 无自动策略） | Langfuse 自动保留 / 审计（OSS 无此能力） |
| CI / 开发者 | 门禁会不会被外部服务拖垮？ | `make eval` 不依赖 Langfuse、退出码语义不变；CI 与实验共用同一评分函数 | 把 CI 门禁迁到 Langfuse |
| Agent 终端用户 | 评估会不会污染我的会话 / 记忆？ | 独立评估上下文；不写会话 / checkpointer / memory / cache；工具强制只读 | — |
| 架构治理 | 会不会又多一套评测平台？ | Provider 单一接口 + Mock；复用已部署 Langfuse OSS；执行走真实 Runtime | 自研 Dataset / Experiment / Score / 调度 |

**核心最小满足集（按依赖顺序）**：T6（评分共用）→ T1（G5 替代：score metadata + PG 映射）→ T4（执行与隔离）→ T5（迁移 023 四表）→ T3（Provider + Adapter）→ T2（策略 schema / 热加载）→ T7（五态门禁与对比）→ T8（最小前端：列表 / 详情 / 对比 / 门禁详情）。

这条链满足的是「跑得真、结果可信、不污染生产、能对比、页面上能看到」。LLM judge、Hosted Dataset、多 run 趋势、跨租户开放、发布阻断、trace 元数据（实测不可行）均不进入第一批。

## 0.2 实现细节决定（2026-12-04 定，不需重新拍板）

| # | 事项 | 现在定下来的处理 | 落地 |
|---|---|---|---|
| 1 | 版本来源 | 从 `get_settings()` 取 `planner` / `llm_model` / `memory_enabled`；**取证发现 `registry.list()` 的 `version` 全为 None**（4 个 capability 均无版本标签）⇒ 本期 capability 版本集合用 `git_commit + 配置指纹` 表达，不依赖 `Capability.version`；`ForensicContext` 在 `execution_graph.py:58-61` 补齐 model/planner，Run 创建时固化 | T4 / T5 |
| 2 | 只读权限 | **取证发现运行时 4 个 capability（mcp / rag / search / sql）全部 `permissions=[]`、`effect_contract=None`**，"空集=不限制"规则不可用 ⇒ T4 为 `search` / `rag` / `sql` 补 `EffectContract.read_only()`；**`permissions={"read"}` 接线被架构门禁 P16 禁止（本轮不接线）**，白名单唯一判据改为只读副作用契约，不再看 permissions；`mcp` / `sandbox`（`code_execution`）默认排除；未声明只读者记 `TOOL_FORBIDDEN`。放开 P16 须另改方案与扫描面 | T4 |
| 3 | Evaluator 口径 | `route_accuracy` = 现有 `capability_ok`（唯一阈值 ≥0.8）；`keyword_hit` = `expected_keywords` 逐项对最终 answer 做**大小写不敏感子串命中**，按命中比例记 0–1；`execution_success` = case 状态；`latency_ms` / `token_usage` 取执行 metrics。后四项 report-only | T6 / T7 |
| 4 | 错误码 | 沿用全大写下划线风格（`^[A-Z][A-Z0-9_]{2,}$`）：`EXECUTION_ERROR`、`TIMEOUT`、`TOOL_FORBIDDEN`、`SCOPE_DENIED`、`EVALUATION_ERROR`、`PERSIST_ERROR`、`DATASET_INVALID`、`INTERNAL_ERROR`；`result_detail` 存可读原因 + 触发规则，不存原始堆栈 | T5 / T7 |
| 5 | 策略 schema | Pydantic `BaseModel` + `Field` 校验；字段：`name`、`version`、`execution.require_complete`、`max_failure_rate`、`metrics[{name,operator,threshold,required}]`、`regression{enabled,baseline,max_drop}`、`safety{required,fail_on_any_violation}`；操作符只支持 `>=` / `<=` / `==`；hash 用 sha256 前 8 位 | T2 |
| 6 | Trace 跳转 | 已在镜像内实测 SDK 5.3.0 有 `get_trace_url(trace_id=...)`，且本机对返回 URL 的请求 **HTTP 200**（浏览器可达）。Provider 增加该方法；case 表只存 `trace_id`，查询时生成 URL；Run 级另存 SDK 返回的 `experiment_url` | T1 / T8 |
| 7 | 分页契约 | `page` 默认 1、`limit` 默认 50 上限 200、`status` / `keyword` 可选；返回 `{items,total,page,limit}`；沿用既有裸 fetch + 统一错误信封 | T8 |
| 8 | 黄金集扩充 | 本期不扩，仍为 15 条；Phase 3 后按现有 approved / reviewer 规则另立排期扩充 | 后置 |

两项小实验均已完成，读数见 §10.4；其余可直接按上表实现。

## 1. 问题空间

**用户场景已按仓库现状校正（2026-12-04）**：原 U1/U2 是「期望中的未来用户」，不是现状。**角色约定（用户拍板）**：系统只有 `admin` / `user` 两个角色，下面三类场景是 admin 角色下的不同任务，不新增角色或权限层级。

- **U1（修正）评测执行者 / 路由或 RAG owner**：现状是跑 `make eval` 与 `eval-rag-*`，看 CI check、artifact、`badcases.md`，入口分散。目标场景——改完 prompt / 路由 / 检索配置 / 知识库后，用一次可复现 run 拿到关键指标、失败样本与 baseline 差异。作为**目标需求成立**，作为现状描述不成立。
- **U2（修正）质量决策评审人（不一定是发布审批人）**：现状上线 runbook 不含评测门禁，`eval-llm.yml` 为非阻塞手动触发，`admin` 角色也没有 evaluation feature。目标场景——在评审会上展示某候选 rev 的质量决策记录（git_commit、数据集 hash、配置指纹、分数、失败样本与证据链），**用于判断质量，不替代发布审批**。原「平台管理员上线前过没过」不成立。
- **U3（新增）标注复核员 / 领域专家**：只对 `approved` 且带 reviewer / reviewed_at 的样本纳入黄金集，对应现有 `docs/operations/rag-golden-annotation-guide.md` 与复核交接流程。
- **角色归属（用户拍板）**：`U1/U2/U3` 三类任务全部落在 `admin` 角色；`user` 不接触评估功能。不新增角色，也不新增权限层级；评估页作为 admin 可见的新页面，挂在现有 admin 能力下。

用户视角约束：界面显示「通过」时，背后必须是完整执行且分数已落库；Langfuse 断连不得显示通过。

现状缺口：根 `eval/run_eval.py` 直接调路由函数而非真实 Runtime；结果不绑版本；已有 5 类评测资产分属不同领域；exhibition 的 `LLMObsBackend` 四个方法是桩且未被生产调用。

## 2. Phase 0：动手前门禁（2026-12-04 已在 241 实测，读数见 §10）

不是"方法存在"式检查，而是端到端集成验收。阻断项任一不过，不得进入 Phase 1。

| # | 门禁 | 判据 |
|---|---|---|
| G1 | 镜像内实际版本与真实 Local Experiment | 在部署镜像内打印 SDK 版本，连 241 服务端跑 2 条 synthetic case + 1 个确定性 Code Evaluator，显式 `flush()` / `shutdown()`；确认 Experiment、Trace、Score 落库且 UI 可见。同时用 §4.3 的直接调用入口跑一条 case，确认未经 `/query` 缓存/会话路径。只查 `hasattr` 不算过 |
| G2 | 服务端兼容与可追溯闭环 | 承接 G1：每条 case 有对应 Trace，Score 关联正确 Trace，重启实验进程后历史结果仍可读。Hosted Dataset 版本验证推迟到 Phase 3（属于 C 的前置，不是 D 的前置） |
| G3 | `score_id` 幂等行为 | 同一 synthetic trace 以相同 `score_id + name + 固定 timestamp` 写两次只留一条，改 timestamp 再写则新增一条；确认 Python 参数名与按天粒度语义 |
| G4 | Trace 关联不重复 | 验证 Experiment Runner 自动创建的 Trace 与平台既有 OTel / Langfuse Trace 装配的关系，不得出现两条互不关联的 Trace；每条 case 可追溯到真实 Runtime 执行 |
| G5 | 元数据可查 | `evaluation_run_id`、`evaluation_case_id`、`tenant_id` 能写入 Trace Metadata 并按 run 查询 |
| G6 | 调度与并发归属 | 取现网 `scheduler_enabled` 与故障转移验收进度；确定 Experiment Runner 与平台调度谁负责样本级并发，禁止双重调度 |

回退规则：G1 失败时，只有在实测确认 Hosted Dataset 的创建、读取与 Experiment 执行均可用后，才回退 C；否则暂停 D/C，先解决 SDK/服务端兼容性。

## 3. 目标与非目标

**目标**

1. 每个评估结果能回答：由哪个提交、哪套实际执行版本、哪份数据集内容产生。
2. 评估走真实 Runtime，且有统一的评估上下文隔离副作用。
3. 输出五态质量决策（PASS / FAIL / INCONCLUSIVE / ERROR / INCOMPLETE），运行执行状态与质量决策分开存储。
4. 评测入口归一到平台侧 Provider 接口；领域评测资产保留，不强行合并。
5. 管理员能在平台看到一次评估的可核对结果，以及两次运行的对比判定（§4.10）。

**非目标**

- 不做 Agent 版本管理与发布审批；本期输出的只是 **Evaluation Quality Decision**，不是 Agent Release Gate。
- 不做跨应用统一 Provider（见 D-E）；不做 Hosted Dataset 镜像（Hosted Dataset 是 Phase 3 的可选能力）。
- 不改变 `make eval` 的 CI 门禁地位；CI 门禁不依赖 Langfuse。
- 不默认打开 Scheduler；不自研 LLM 评分平台、不拆独立微服务。

## 4. 设计

### 4.1 职责划分（防止双重调度）

| 层 | 职责 | 不做什么 |
|---|---|---|
| Evaluation Orchestrator | 创建 Run、状态机、取消、权限、资源配额、快照固化 | 不做样本级并发 |
| Langfuse Experiment Runner | 本地数据遍历、Case 级并发、Experiment Trace | 不做平台任务恢复/租约 |
| Agent Execution Adapter | 构造评估上下文、调用真实 Runtime | 不另写执行逻辑 |
| Evaluator | 按指标算分、返回 `Evaluation` | 不直接写第二份分数 |
| Quality Gate | 汇总、判定五态、落库 | 不执行发布 |

### 4.2 数据集：git 真值 + 每次运行固化快照

- D 不镜像数据集。黄金集从 git 文件读入，直接作为 `run_experiment(data=...)` 的输入。
- 本地数据实验**仍会把输入、输出和评分发送到所配置的 Langfuse 实例**（官方文档明确）。解决的是外部 SaaS 出境问题，不消除内部数据流转、访问控制与保留期限要求。
- 每次 Run 创建时固化以下字段，后续 case 只用这份快照，不再重读工作区文件：

| 字段 | 作用 |
|---|---|
| `git_commit` | 仓库提交版本 |
| `dataset_path` | 黄金集文件路径 |
| `dataset_sha256` | 实际读取内容的 SHA-256（工作区的未提交改动只有它能代表） |
| `case_count` | 样本数量 |
| `case_order_hash` | 样本顺序摘要 |
| `schema_version` | 数据格式版本 |
| `parser_version` | 读取/转换逻辑版本 |

- `make eval` 继续只读本地文件，无 Langfuse 凭据时也照常运行。

### 4.3 执行：统一 Evaluation Context

**已确认（2026-12-04 本地勘察）：选进程内直接调用路径。** `get_planner()` → `plan(PlannerContext)` → `execute(plan, runtime)` 是现成协议入口（`packages/agent-runtime/agent_runtime/planner/protocol.py:747-774`，装配见 `applications/agent_server/planners/__init__.py:23-44`），测试已在进程内跑通（`applications/agent_server/tests/test_status_event.py:34-36`）。`PlannerContext` 无 `session_id` / `thread_id` / checkpointer；缓存读写（`applications/agent_server/api/query_router.py:255-291,493-510`）与会话落库（`:511-530`）都在 HTTP handler 内，直接入口天然不经过。该路径尚未实跑，纳入 G1 验证。

直接入口仍带三类副作用，必须显式处理：

1. `execution_graph.py:84-88` 无条件执行 `post_execution_hooks`；评估 Runtime 必须构造 `post_execution_hooks=[]`，否则 `main.py:478/510` 注入的 EpisodicSink / ProceduralSink 会写入。
2. `applications/agent_server/agent/graph.py:187-195` 与 `planners/deterministic.py:306-311` 的 `remember(...)` 只看全局 `settings.memory_enabled`，无上下文开关，需加显式 gate。
3. `execute_plan(..., caller_permissions=...)` 默认 `None` 即跳过权限校验（`execution_graph.py:539,570-575`），`GraphPlanner.plan()` 当前未传（`planners/graph.py:79`）；评估必须显式传受限权限，否则工具隔离不生效。

上下文传递现状：`ExecutionContext.metadata` 可承载标志（`protocol.py:256`），但 `PlannerContext` 无 metadata 字段，生产链路只写入 `snapshot` 一个键（`execution_graph.py:77,603`）。因此需在 `PlannerContext` 增加评估标志并沿链路传递，不能靠各节点读环境变量。

| 类型 | 位置 | 评估上下文下的行为 |
|---|---|---|
| 写 | 会话表 `agent_sessions` / 历史消息 | 直接入口不经过 HTTP handler；保持不经 `/query` 的约束 |
| 写 | Mongo checkpointer | 同上 |
| 写 | 两处 `remember(...)` | 新增上下文 gate 后旁路 |
| 写 | EpisodicSink / ProceduralSink | 评估 Runtime 用 `post_execution_hooks=[]` |
| 读/写 | `query_router.py` 的缓存 | 直接入口不经过；若未来改走 `/query`，必须同时关读写 |
| 工具 | `caller_permissions` + Capability `effect_contract` | 显式传受限权限；非只读工具拒绝，样本记 `error_code=TOOL_FORBIDDEN` |

隔离靠机制保证：§6 的 A4 门禁测试改为对上述三点逐条断言，不再对 `/query` 的缓存/会话做差分（那部分保留为普通请求回归测试）。`score_id` 幂等仍是 §2 的 G3。

### 4.4 版本指纹（不是 Agent Version）

- 评估对象用真实标识：Capability 集合、planner 类型、workspace、knowledge_id，不用虚构的 `agent_version`。
- **已确认：`ForensicContext` 结构在、运行填充极薄。** 全仓唯一生产实例化点是 `packages/agent-runtime/agent_runtime/planner/execution_graph.py:58-61`，只填 `model` 与 `planner_version`；而三处 Plan 构造都未设 `planner_name`（`deterministic.py:103-116`、`graph.py:50-64,103-114`、`unified.py:60-79`），`prompt_version` / `policy_version` / `provider` 在运行时从未赋值。`capability_version` 是单值（`forensic.py:33`），且记录级 forensic 不落 PG（`planner/store_pg.py:72-124`）。⇒ 本期必须在 `execution_graph.py:58-61` 补齐指纹，并在运行结果旁落一份完整 Capability 版本映射；若要可回读，还需同步改 `store_pg.py` 与对应迁移。
- **已确认：`GIT_REV` Python 侧 0 命中。** 只有 `Dockerfile:151-156` 写文件与镜像 Label，`/health` 硬编码 `version="0.1.0"`（`applications/agent_server/api/health_router.py:46`）。可行注入链：`applications/agent_server/config.py:9-14` 加可选字段 → `Dockerfile:154-156` 增 `ENV` 或启动时读 `/srv/agent-platform/GIT_REV` → `applications/agent_server/main.py:412-415` 写入 `app.state` → `applications/agent_server/schemas.py:140-173` 加可选字段 → `health_router.py:44-84` 返回；评估 Run 落库取同一值。

### 4.5 数据表（新增迁移 `023_evaluation`）

**已确认：现有最大迁移编号是 `022`，`019`（session_title_source）、`020`、`021` 均已占用**，原稿写的 `019_evaluation` 不可用。按 `{NNN}_{name}.up.sql/.down.sql` 约定新增 `packages/agent-runtime/agent_runtime/migrations/023_evaluation.{up,down}.sql`（`migrations/base.py:3-8,21-22`，runner 见 `runner.py:24-25,63-70,105-170`）。

沿用自研 SQL runner，无 ORM/alembic；SQL 放迁移目录，业务 SQL 与函数放 `applications/agent_server/api/evaluation_service.py`，端点放 `evaluation_router.py` 并在 `applications/agent_server/api/routes.py:8-39` 聚合（照 `sessions_service.py` / `sessions_router.py` 的既定分工）。

| 表 | 关键字段 |
|---|---|
| `evaluation_runs` | id、tenant_id、git_commit、dataset_path、`dataset_sha256`、case_count、case_order_hash、schema_version、parser_version、config_fingerprint、evaluator_config_version、policy_version、policy_hash、langfuse_experiment_id、run_status |
| `evaluation_cases` | id、run_id、dataset_item_id、execution_id、trace_id、case_status、error_code、latency_ms、attempt |
| `evaluation_scores` | id、case_id、name、value、metric_version、evaluator_config_version、langfuse_score_id、score_id、timestamp、persist_status |
| `evaluation_gate_results` | id、run_id、policy_version、decision、result_detail |

`run_status`（CREATED/RUNNING/COMPLETED/ERROR/INCOMPLETE/TIMEOUT）与 `decision`（PASS/FAIL/INCONCLUSIVE/ERROR/INCOMPLETE）是两组字段，不许用一个状态字段承担两种含义。创建后不可变：快照、评分器配置、策略版本；要变就新建 Run。

### 4.6 质量门禁

五态决策：

| 决策 | 含义 |
|---|---|
| PASS | 全部执行成功、指标达标、样本量足够支持结论 |
| FAIL | 指标未达标，或关键指标强制失败 |
| INCONCLUSIVE | 执行完整但样本量/统计证据不足（当前 15 条黄金集常落此态） |
| ERROR | 执行或门禁系统错误，不放行 |
| INCOMPLETE | 样本未完整执行，不放行 |

- 15 条黄金集只能承担冒烟、路由正确性、确定性规则回归；不能以它给出强统计意义的版本提升结论。回归判断**复用现有 RAG 门禁口径**（`applications/knowledge-service/eval/compare_runs.py:118-149,203-216`）：同一 case 配对、95% 置信区间、bootstrap 2000 次、`seed=0`、最小配对数 `n>=5`；`mean_diff < 0` 且 CI 完全在 0 以下才判显著回归，CI 含 0 视为噪声；`n < min_paired` 判「样本不足」⇒ 映射为 INCONCLUSIVE。统计原语复用 `packages/agent-core/agent_core/metrics/compare.py:36-87`。RAG 特有的指标清单、qid 配对与 baseline 文件格式不复用。
- 策略是 git 内配置文件（P2），创建运行时读入并落版本与 hash。热加载复用 `packages/agent-core/agent_core/hot_text.py:29-52` 的 `(mtime_ns, size, inode)` 指纹机制（可应对 ConfigMap 软链切换），不复制 `applications/agent_server/agent/router.py:48-60` 的 `lru_cache` 写法；JSON 解析或结构校验失败时回退上一版策略。热加载只影响**新建** Run，已创建 Run 必须取创建时快照。**已确认仓内没有现成的「文件加载 + schema 校验 + 版本/hash」一体化实现**（只有 `load_hot_text`、轻量 YAML 顶层 dict 校验与 `compute_config_hash` 的 RAG 专用文件列表）⇒ 需新增一层薄适配：Pydantic 模型校验 + `policy_version` + `sha256(policy)`，不要声称已有。
- **跨 run 可比性规则**：只有 `dataset_sha256` 相同、`evaluator_config_version` 相同、`policy_version` 相同，才允许比较分数；不一致直接判 INCONCLUSIVE 并给出差异原因。`git_commit`、模型、prompt、Capability/planner 版本差异是**被比较的对象**，不判不可比，但必须并排展示。样本不同的 run 只比较共同 case id，配对数 `n<5` 时判 INCONCLUSIVE（沿用现有 RAG 门禁口径）。
- **初始策略口径**：只启用 CI 已有的 `route_accuracy >= 0.8`（`eval/run_eval.py` 与 `make eval`），其余指标先 report-only 不设阈值；等有人工标注样本后再校准，避免拍脑袋定阈值。
- 门禁自证测试至少四条：不达标判 FAIL；样本不足判 INCONCLUSIVE；Langfuse 写失败判 ERROR 或 INCOMPLETE；完整达标判 PASS。
- 本期只输出质量决策；是否阻断发布由人按现有流程决定。

### 4.7 Provider 接口与放置

| 方法 | 用途 |
|---|---|
| `run_experiment(data=..., task=..., evaluators=...)` | 本地样本实验；返回 `experiment_id` / `experiment_url`（SDK 5.3.0 中 `dataset_run_id` / `dataset_run_url` 已废弃，见 §10.1） |
| `write_score` / `list_scores` | 写分、读分 |
| `get_trace_observations` | 取执行链路 |

- Provider 与 Langfuse Adapter 放在 **应用集成层 `applications/agent_server/evaluation/`**，不放入 `agent-core`，也不急于下沉到 `agent-runtime`；等契约稳定后再考虑下沉（`ARCHITECTURE.md:92-99`）。
- `agent_runtime/tracing.py` 的 trace 接线不动。
- 架构 lint 白名单：`langfuse` 只准在 Langfuse Adapter、`tracing.py`、联邦 adapter、`deploy/observability/langfuse_proof.py` 导入。
- exhibition 的 `LLMObsBackend` 保持应用内抽象，可清理四个桩方法；**不升级为跨应用 Provider**，不让其他 Application 依赖它。

### 4.8 Score 唯一写入路径与失败分相

- 正常评分：Experiment Runner 的 Evaluator 返回 `Evaluation(name, value, comment)`，由 SDK 写成 Score。**不得**对同一 case、同一指标再调一次 `create_score`。
- `create_score` 仅用于独立评分、补偿或重新评分；补偿必须复用第一次的 `score_id` 与 `name`，只补 Score，不重跑 Agent。G3 实测表明 `timestamp` 不构成去重维度，保持与首次一致即可。
- G5 实测：evaluator 返回的 `Evaluation(metadata=...)` 可承载 `evaluation_run_id` / `evaluation_case_id`，但查询时必须带 `fields="details"`；trace/observation 上读不到这些属性，归属以平台 PG 映射为准。
- 执行失败、评分失败、持久化失败分相记录；跨日期重试若 timestamp 变化会产生重复 Score，需在补偿逻辑中显式固定。

### 4.9 租户与访问范围

Langfuse 单 project（`agent-platform-126`）、单密钥对；G5 实测确认 `tenant_id` 不进 trace/observation。官方自托管定价页确认 **Project-level RBAC、Audit Logs、Data retention policies 属 Enterprise**，而本实例 web/worker 无 EE license 环境变量（§10.3）⇒ 这三项不能依赖 Langfuse。本期评估仅对 `admin` 角色开放、使用专用评估租户；`user` 角色不可见，也不得通过 Langfuse 控制台访问；审计记录由平台侧自行落库。**评估数据保留 3 个月**（用户 2026-12-04 拍板）：到期清理平台侧 run/case/score/gate 记录与 Langfuse 侧对应 Experiment/Trace/Score；Langfuse OSS 无自动保留策略，清理由平台侧任务或人工 SOP 完成，删除动作属不可逆需审批。

### 4.10 平台展示范围（Phase 4）

原则（纲要）：用户看到的必须与发生的一致。管理员关心「这次有没有退化、哪条样本退化、为什么」，不是 Langfuse 的 dataset/experiment 参数。只展示结果可核对性，不把后端 metadata 铺成表单；样式统一放在功能做齐后处理。

**A 评估任务列表**

- run ID、发起/完成时间、`git_commit` 短 sha、配置指纹摘要
- 数据集路径 + `dataset_sha256` 短摘要、样本数
- `run_status`、门禁决策（五态色标）、关键指标分数
- 操作：查看详情；勾选两个 run 进入对比

**B 评估详情**

- 元数据快照：`git_commit`、完整 Capability 版本映射、planner / 模型 / prompt / 策略版本与 hash
- 样本统计与执行状态分布
- 指标分数卡与触发的阈值/门禁依据
- 样本明细表：问题、期望能力、实际路由、输出摘要、分数、耗时、token、`error_code`、`execution_id`、Trace 跳转
- 失败样本筛选；每行可跳到 Trace 看本次原文与用量

**C 实验对比页（本次纳入 Phase 4）**

- 入口：列表勾选两个 run，或从某个 run 点「与基准对比」
- 头部并排：两次运行的 `git_commit`、配置指纹、数据集 hash、样本数、执行时间、门禁决策
- 可比性校验条：数据集 hash / 评分器配置 / 策略版本任一不同，显示「不可比」并判 INCONCLUSIVE，不输出「提升/退化」结论
- 指标对比表：每项指标的 A 值、B 值、差值；有置信区间则展示，样本不足则显示「样本不足，不能判定」而非裸百分比
- 差异样本表：只列两次判定不一致的 case（A 对 B 错、分数跌幅最大等），每行带问题、两侧输出与分数、两侧 Trace 链接
- 多 run 趋势图列为后续项，本期只做两次对比，不做多序列仪表盘

**D 门禁决策详情**

- 五态决策的明文解释，触发的阈值规则与关键指标强制失败项
- 展示样本量与置信区间
- 明确标注「这是评估质量决策，不是发布审批」

**不放进平台**：Dataset 编辑与版本管理、Experiment 深度分析、评分标注（留在 Langfuse）；评分器参数表单（配置在 git 策略文件）。Trace 跳转依赖 G4/G5 通过；页面仅管理员可见。

**已确认的 Trace 跳转前置**：后端已有 `LANGFUSE_HOST`（`applications/agent_server/config.py:82-85`），但 `/health` 只回 `langfuse_enabled` / `langfuse_ready` 两个布尔位（`health_router.py:71-74`、`schemas.py:178-185`），前端健康字典也没有 URL（`web/src/api/health.ts:1-24`）。最小改动：在 `HealthResponse` 加可选 `langfuse_ui_url`，按 `langfuse_enabled` 填充并同步 `web/src/api/health.ts`。**用户已确认 `LANGFUSE_HOST` 浏览器可达** ⇒ 直接复用该值，不另设 public UI 配置，不暴露 key。

**已确认的前端落地约束（2026-12-04 本地勘察）**：路由集中在 `web/src/router/index.ts:20-46`，用 `meta.feature` 做权限守卫；API 惯例是 `web/src/api/*.ts` 具名函数 + 裸 `fetch` + 凭据头（`auth.ts:148-152`）+ 统一错误信封（`errors.ts:58-92`）。可复用 `HealthView.vue:67-160` 的卡片/状态灯与 `base.css:414` 的 `ry-*` 类，但**没有可复用的表格/分页组件，也没有任何外链观测平台的现成写法**；分页参数与 Trace 跳转 URL 需本期自行约定。新页面落点：`web/src/api/evaluation.ts`、`web/src/components/Evaluation*.vue`，路由加进 `web/src/router/index.ts`；颜色只能用 `web/src/styles/tokens.css` 的 token，通过 `web/scripts/check-tokens.mjs` 与 `check-ui-consistency.mjs` 门禁。

## 5. 分期与交付

| 阶段 | 规模 | 内容 | 判据 |
|---|---|---|---|
| Phase 0 集成门禁 | T1 | §2 六项；定 Runner/Scheduler 分工；定执行入口；回退规则 | 读数回填，§8 决策关闭 |
| Phase 1 垂直切片 | T2 | Provider 与 Mock；本地黄金集快照；统一评估上下文与副作用旁路；代码评分器；迁移 023；五态门禁（策略热加载复用 `agent_core/hot_text.py:29-52` 的三元组指纹，不用 `lru_cache`）；CLI；自证测试；抽取 `eval/scoring.py` 的 `load_golden` / `score_route_case` / `compute_route_accuracy` 三个纯函数供 CLI 与实验评分共用，退出码语义不变 | §6 A1–A8 |
| Phase 2 可靠性 | T2 | Score 补偿、失败样本重试、取消、超时、恢复、配额、只读 API | §6 B 组 |
| Phase 3 质量面 | T2 | 原生 evaluator / LLM-as-Judge；Hosted Dataset 版本验证；样本量与置信区间；跨 rev 对比；Trace → 人工复核 → Git PR → Golden 回流流程 | §6 C 组 |
| Phase 4 界面 | T2 | 任务列表、详情、失败样本、Trace 跳转、**实验对比页**（§4.10 C）；门禁决策详情 | §6 D1–D5；先功能后样式 |

每个 PR 小于 400 行；`evaluation_enabled` 默认 False（接线不等于启用）。Phase 1 对 `make eval` 只换评分函数实现位置，不改退出码语义。

## 6. 验收标准

**Phase 0（阻断）**：G1–G6 全过；其中 G1/G2/G4/G5 是连续链，任一项不过不得开工。

**Phase 1**

| # | 标准 | 判据 |
|---|---|---|
| A1 | CI 门禁不依赖 Langfuse | 无凭据时 `make eval` 退出码与改前一致 |
| A2 | 真实执行 | 黄金集经真实入口执行，cases 表逐条有 execution/trace 关联 |
| A3 | 分数真落 Langfuse | 按 run 在 Langfuse 查到 score；健康灯不算数 |
| A4 | 隔离成立 | 逐副作用点断言零落库，非只读工具被拒 |
| A5 | 门禁能咬 | 四条自证测试绿（§4.6） |
| A6 | 快照可复现 | 记录 `dataset_sha256`、case 数与顺序摘要；工作区改动不改变已创建 Run 的样本 |
| A7 | 判决可追溯 | 判决行带 git_commit、策略版本、hash、完整 Capability 版本映射 |
| A8 | 主链路无回归 | 不带评估上下文的请求行为不变，相关 pytest session 绿 |

**Phase 2**：重试只重跑失败样本；同一 case 同一指标只有一条评分写入路径；Score 补偿不触发 Agent 重跑；进程重启后未完成任务被标 INCOMPLETE 或恢复；并发上限生效且不存在双重样本级调度。

**Phase 3**：回归判断在数据集 hash、评分器配置、策略任一不同时判 INCONCLUSIVE；样本不足时不得出 PASS；回流数据集必须经人工复核和 Git PR。

**Phase 4**

| # | 标准 | 判据 |
|---|---|---|
| D1 | 列表与详情可读性 | 从列表能读到 git_commit、数据集摘要、run_status、门禁决策；详情页能读到完整版本快照与逐样本明细 |
| D2 | 对比页可比性 | 勾选两个 run 后并排展示；数据集 hash / 评分器配置 / 策略不同时显示「不可比」且判 INCONCLUSIVE，不显示提升/退化结论 |
| D3 | 分数呈现诚实 | 样本不足时显示「样本不足，不能判定」及样本量/置信区间，不显示裸百分比变化 |
| D4 | 差异下钻 | 差异样本表只列判定不一致的 case，每行两侧输出/分数可跳到对应 Trace |
| D5 | 产品形态 | 页面只呈现结果，不把后端 metadata 铺成参数表单；样式统一在功能完成后处理 |

## 7. 风险与对策

| 风险 | 对策 |
|---|---|
| SDK / 服务端组合不兼容 | §2 端到端门禁；两种实验工作流都不通则暂停实施 |
| 双重调度 | §4.1 职责表；G6 定归属 |
| 评估数据流入 Langfuse | 内网 241 自托管、仅 admin 可见；保留 3 个月，由平台侧清理（删除动作需审批） |
| 15 条样本统计不足 | INCONCLUSIVE + 样本量/置信区间 |
| Langfuse 与业务同盘（241 单盘） | 默认串行，批量写前回读 `/proc/pressure/io` |
| 真实模型调用费用 | 默认并发 1、单 Run 样本上限、记录 token |
| 副作用清单遗漏 | 门禁测试逐点断言；入口二选一并定死 |

## 8. 决策记录（2026-12-04 用户已按建议批准全部七项）

| # | 决策 | 建议（v2） | 说明 |
|---|---|---|---|
| D-A | Langfuse 作为 experiment / score 基础设施 | 同意，需 ADR | 避免重复建设 |
| D-B | git 真值不镜像 + 每次 Run 固化内容快照 | 同意 | `dataset_sha256` 必需，git_commit 不足以代表工作区 |
| D-C | 编排调度路线 | **已批准：不启用 Scheduler**，Case 并发由 SDK Runner 负责 | §10.2 已证默认关、装配条件化、现网无覆盖 |
| D-D | 本期仅管理员 + 专用评估租户 | 同意 | 单 project 无租户隔离 |
| D-E | exhibition `LLMObsBackend` | 保持应用内抽象，可清理桩方法 | 不升级为跨应用 Provider，不违反依赖红线 |
| D-F | Phase 1 只做代码评分器 | 同意 | 先打通执行、Trace、Score、门禁 |
| D-G | 门禁命名 | 本期为 Evaluation Quality Decision | 不等于 Agent Release Gate |

正式 Spec 与 ADR 在决策批准后补；D-A 已由 `docs/adr/0018-evaluation-infrastructure-langfuse.md` 记录，随提交 `a04c46f93` 落库。Tasks 已按 §11 拆出并完成 T1–T10。**决策状态：七项全部批准，代码已实现并部署。**

## 9. 与在途方案的交接

- `plan-langfuse-wiring-2026-10-13.md` §0 的非目标由本方案承接，接线面（`tracing.py`、三处 extras）不改。
- `plan-observability-target-model-2026-10-14.md` 的关联维度缺口由 G5 覆盖。
- `plan-unfinished-completion-schedule-2026-10-16.md` 的「判分基线重取」由运行记录取代手写 baseline。

## 10. 实施记录

- 2026-12-04：并入独立评审意见五条（SDK 版本阻断、隔离完整性、评分幂等≠执行幂等、Scheduler 不等于可靠调度、15 条样本的统计保护），方案从 C 版升级为 D 版；实施状态保持「暂不批准」，等待 §2 门禁读数。
- 2026-12-04：用户确认「关键的能在平台上看到的效果尽量展示」⇒ 实验对比页与门禁决策详情正式纳入 Phase 4，新增 §4.10 展示范围与 §6 D1–D5 验收。
- 2026-12-04：本地代码勘察回填——执行入口定为进程内直接调用（§4.3）；`ForensicContext` 填充极薄、`GIT_REV` Python 侧 0 命中（§4.4）；迁移号由 019 改为 023（§4.5）；策略热加载复用 `hot_text.py`（§4.6）；前端三页新建、无表格/外链现成件（§4.10）；`eval/scoring.py` 抽取三个纯函数（§5）。
- 2026-12-04：用户批准 §8 全部七项决策；D-A 记入 `docs/adr/0018-evaluation-infrastructure-langfuse.md`（本地未提交）。决策已批准，代码开工仍待单独批准。
- 2026-12-04：按仓库实际流程校正 §1 用户场景——原 U1 仅为目标需求、原 U2 不成立；新增 U3 标注复核员，并说明管理员当前并不消费评测结果。
- 2026-12-04：新增 §0.1，从八个视角收敛核心需求与最小满足集（T6→T1→T4→T5→T3→T2→T7→T8），LLM judge / Hosted Dataset / 趋势图 / 跨租户 / 发布阻断不进入第一批。
- 2026-12-04：用户拍板三项——角色只有 admin/user，评测执行/质量评审/标注复核全部归 admin；评估数据保留 3 个月（平台侧清理，删除需审批）；`LANGFUSE_HOST` 浏览器可达，`/health` 可直接暴露 `langfuse_ui_url`。
- 2026-12-04：两项小实验已完成（读数见 §10.4），§0.2 的 8 项实现细节全部可直接落地；Capability 声明缺失与版本缺失已纳入 T4。
- 2026-12-04：用户批准开工，创建分支 `feat/evaluation-integration-2026-12-04`（从 `main` 切出，未提交）。
- 2026-12-04：**T6 完成**——新增 `eval/scoring.py` 抽取 `load_golden` / `score_route_case` / `compute_route_accuracy`；`eval/run_eval.py` 改用共享函数并修正同名包误跑（`python -m` → 路径执行）。验收：CLI `python eval/run_eval.py` 15/15、退出码 0，3 个单测绿。
- 2026-12-04：**T1 Provider 层完成**——新增 `applications/agent_server/evaluation/` 的 Provider 契约、Langfuse 适配器与 Mock；适配器封装 `run_experiment`、`create_score`（score_id + metadata + flush）、`scores.get_many(fields="details")` 与 `get_trace_url`。2 个单测绿；全仓 ruff 与架构 lint 0。PG 归属映射留 T5，未接生产装配（默认关闭）。
- 2026-12-04：**T4 完成**——新增 `AgentExecutionAdapter`（进程内 `plan/execute`、`pool=None`、空 hooks、CapabilityRegistry 只读过滤）；为 `search`/`rag`/`sql` 声明 `EffectContract.read_only()`；新增 `EffectContract.is_read_only()`。**P16 门禁禁止本轮接 `permissions=` 实参**，已按门禁改为只读契约作唯一白名单判据并同步修正 §0.2 第 2 项。2 个单测绿。
- 2026-12-04：**T5 完成**——新增迁移 `023_evaluation.{up,down}.sql`（四表，均含 `tenant_id`）与 `api/evaluation_service.py`（写入幂等键、分页查询、缺库 fail-closed）。3 个单测绿；隔离维度门禁绿。
- 2026-12-04：**T2 完成**——新增 `evaluation/policy.py`（Pydantic schema + `load_hot_text` + 版本/hash + 坏配置回退）与 `eval/gate_policy.json`（初始只启用 `route_accuracy >= 0.8`）。3 个单测绿。
- 2026-12-04：**T7 完成**——新增 `evaluation/gate.py`：五态决策、可比性/样本量门槛、阈值与配对 bootstrap 回归判断（差分方向 candidate−baseline）。5 个单测绿。
- 2026-12-04：**T8 完成**——新增 `/evaluations` 只读 API（列表/详情/样本/分数/门禁，case 附 `trace_url`）；新增 `evaluation.view` 能力码仅授予 admin；`/health` 增 `langfuse_ui_url`；前端新增 `EvaluationView.vue` 列表/详情/对比页、API 封装与三条路由。前端 lint、typecheck、tokens/UI/事件三门禁全绿。
- 2026-12-04：**T9 完成（SOP 形态）**——新增 `docs/operations/evaluation-retention-sop.md`：3 个月保留期、人工盘点→批准→备份→清理→复核流程；不实现自动删除，删除动作需单独审批。
- 2026-12-04：**T10 完成**——新增 `evaluation/orchestrator.py`：固化黄金集内容摘要与顺序摘要、调用真实执行适配器、以 dict 评分结果经 Langfuse Adapter 转换、写 run/case/score/gate 四表并产出五态决策；Case 并发固定 `max_concurrency=1`，不自建调度。2 个单测绿。
- 2026-12-04：**收尾**——评分实现迁到 `agent_server/evaluation/scoring.py`（`eval/scoring.py` 为兼容壳，消除同名包冲突）；`POST /evaluations` 已接入 Orchestrator，受 `evaluation_enabled` 开关控制（默认关）；Langfuse SDK 同步实验调用改 `asyncio.to_thread`，不阻塞事件循环。全仓 ruff/架构门禁绿，评测单测 20/20 绿，CLI 15/15。

**整体验证**：全仓 `ruff check .` 绿；`scripts/lint_architecture.py` 绿；本轮新增单测 **18/18 绿**；`python eval/run_eval.py` 15/15、退出码 0；前端 lint/typecheck/视觉门禁绿。`pytest tests -q` 全量 **1209 passed / 34 skipped / 7 failed**：5 个 `skill_live_check` 因外网 `<internal-ip>:80` 连接超时；`test_cache_key_uses_original_query_when_wiring_off` 与 `test_plan_uses_rewritten_query_for_route` 单跑均通过、同进程内无法同时通过：前者要求 `intent_enabled/rewrite_enabled` 为默认关（缓存键 intent 必须为空），后者用 `Settings()` 读环境构造对象并期望 `decide_route` 被调用（需要开关打开）。两者对同一环境开关的期望相反，属既有测试设计冲突，不是本轮代码因果；按红线不改测试凑绿，**保留为待查红项**，不得据此宣称全量绿。

### 10.1 Phase 0 在 241 的实测读数（2026-12-04）

**环境**：VPN 通（`TcpTestSucceeded=True`）；241 的 `agent-platform:dev` 镜像内 `langfuse 5.3.0`（台账里的 5.1.0 已过期）；服务端 `/api/public/health` = `4.57.0`、`200`。凭据从 126 的 `observability-keys` 只读取得，经 600 权限临时 env 文件注入容器；241 与本机临时文件均已清理，未改任何生产配置。

| 门禁 | 判定 | 读数 |
|---|---|---|
| G1 | **PASS** | 真实 Local Experiment 跑通：2 条 synthetic case + 确定性 Code Evaluator（`exact_echo`），Experiment ID `22fa6462d6a69ce5`。注意 `task(item=...)` 收到的本地样本是 **dict**，必须用 `item["input"]`；首轮用 `item.input` 建了空实验。 |
| G2 | **PASS** | 服务端 4.57.0 接受 SDK 5.3.0 的实验与评分；近 2 小时 12 条 observation，每条 case 有 SPAN + EVALUATOR；换一个全新容器进程后按 trace_id 仍能读回历史 score。 |
| G3 | **PASS（带修正）** | 相同 `score_id + name + timestamp` 写两次只留 1 条；同 `score_id` 改 timestamp 再写未产生第二条（未来时间窗计数 0）。⇒ 幂等以确定性 `score_id` 为准，**不要把 timestamp 当去重维度**；补偿复用同一 score_id。 |
| G4 | **PASS（带约束）** | 按 trace_id 查到 score 且 observation 含 EVALUATOR；但 `scores.get_many(experiment_id=...)` 返回 0 ⇒ 平台必须用 PG 的 case↔trace↔score 映射做归属，不能依赖 Langfuse 的 experiment_id 过滤。 |
| G5 | **FAIL / 需设计变更** | `run_experiment(metadata=...)` 与 OTel `span.set_attribute(...)` 写入的 run_id/case_id/tenant_id 在 observation 的 metadata/attributes 中均读不到（全 None）。可行路径：`create_score(..., metadata={"evaluation_run_id":..., "evaluation_case_id":...})` 可读，**但需要 `fields="details"`**；其余归属靠平台 PG 表。§4.10 的 Trace 跳转应改为「平台 PG 映射 → trace_id → Langfuse」，报告需说明 trace 上无租户/run 属性。 |
| G6 | **部分** | 现网 deployment env 无任何 `SCHEDULER_*` 覆盖 ⇒ 默认 `scheduler_enabled=False` 成立；双实例故障转移验收未达，但 D-C 已于 2026-12-04 批准为「本期不启用 Scheduler」，该缺口不阻塞本批。 |

其他实测结论：

- SDK 5.3.0 对 `dataset_run_id` / `dataset_run_url` 报废弃警告，改用 `experiment_id` / `experiment_url`（§4.7 已相应表述）。
- 本地实验的输入/输出确实写入内网 241（observation 可见），不是"数据完全不离开平台进程"。
- 15 条黄金集的统计保护与 INCONCLUSIVE 设计不变。

### 10.2 第二轮确认（2026-12-04，不改生产）

| 事项 | 结论 | 证据 |
|---|---|---|
| G5 再试：SDK 原生 `start_as_current_observation(metadata=...)` | **仍失败**。新实验 `eval-obs-2a1b5a3469` 的 10 条新 observation 中 `evaluation_run_id` / `evaluation_case_id` / `tenant_id` 全为 None；`/api/public/v2/traces` 为 404（events_only）。⇒ 不要再尝试把 run/tenant 写进 trace 或 observation，走 score metadata + PG 映射 | SDK 5.3.0 实测；观察接口 `fields="details"` |
| 回归门禁口径 | **已确认可复用**：95% CI、bootstrap 2000、`seed=0`、`min_paired=5`、CI 跨 0 视为噪声、`n<min_paired` → 样本不足 | `applications/knowledge-service/eval/compare_runs.py:118-149,203-216`；`packages/agent-core/agent_core/metrics/compare.py:36-87` |
| 策略 schema/版本 | **缺口确认**：仓内无「热加载 + schema 校验 + 版本/hash」一体化实现；需新增 Pydantic 校验层 | `agent_core/hot_text.py:25-52`；`applications/knowledge-service/knowledge_service/conf/yaml_config_utils.py:51-73` |
| 前端 Trace 跳转 URL | **缺口确认**：后端只有两个布尔灯，无 URL 出口；最小改动是 `HealthResponse` 加可选字段并同步 `web/src/api/health.ts` | `config.py:82-85`；`health_router.py:71-74`；`schemas.py:178-185`；`web/src/api/health.ts:1-24` |
| D-C 调度归属 | **代码事实支持不启用 Scheduler**：默认关、恢复关、装配全在 `if settings.scheduler_enabled` 内；现网无 `SCHEDULER_*` 覆盖。Runner 的 `max_concurrency` 是客户端参数，不会自动与平台调度联动 | `config.py:222-232`；`main.py:519-545,622-624`；`execution_scheduler.py:107-113` |

已 closure：保留期限（3 个月，平台侧清理）、EE 边界（OSS）、角色归属（仅 admin/user，三类场景归 admin）、§8 全部决策。仍未被代码/实测 closure 的只有 G5 替代方案集成验收；代码开工仍待批。

### 10.3 保留期限与许可边界确认（2026-12-04）

| 事项 | 结论 | 证据 |
|---|---|---|
| 项目保留期限 | 项目 `agent-platform-126` 的 `retention_days=None`，OSS 无自动策略；**用户拍板保留 3 个月**，由平台侧清理 | SDK `lf.api.projects.get()` 只读查询 + 用户 2026-12-04 决定 |
| EE 许可配置 | 241 的 `lf-langfuse` / `lf-langfuse-worker` 环境无 `LICENSE` / `EE_` / `ENTERPRISE` 键名（只列键名，未回显值） | `docker inspect ... \| cut -d= -f1 \| grep -i ...` |
| 功能分界 | OSS 自托管包含 Datasets、Experiments via SDK/UI、Evaluation Scores、LLM-as-judge evaluators、Human Annotation、Alerts(v4+) 等本方案所需能力；Enterprise 才新增 Project-level RBAC、Audit Logs、Data retention policies、Instance/Admin APIs、SCIM | 官方自托管定价页 https://langfuse.com/pricing-self-host |
| 影响 | 实验/评分/LLM judge 可继续使用；审计日志、按项目 RBAC、自动保留策略必须平台侧自建或人工管理，不能计入 Langfuse 现有能力 | — |

**实施状态**：G1–G4 通过；G5 的"score metadata + 平台 PG 映射"已在 T1/T5 实现并有单测覆盖，端到端真实 Run 仍待 241 联调。保留期限、EE 边界、统计口径、跨 run 可比性与初始阈值均已确认。**§8 七项决策已批准，T1–T10 完成；用户已指示打开 `evaluation_enabled` 并于 2026-12-04 部署到现网（见 §10.5）。** 剩余：其他指标绝对阈值后置到有标注样本后定；全量测试 7 个红项仍挂账。

### 10.4 两项取证读数（2026-12-04）

| 实验 | 方法 | 读数 | 结论 |
|---|---|---|---|
| Capability 枚举 | 部署镜像内运行 `agent_server.capabilities.build_registry().list()` | 4 项：`mcp` / `rag` / `search` / `sql`，全部 `permissions=[]`、`effect_contract=None`、`version=None`；生产另注册 `general_qa`（传入 graph 时，`capabilities.py:249-260`）与 `sandbox`（`main.py:448-454`，`code_execution`） | 不能依赖现有声明；T4 必须补只读声明，`mcp` / `sandbox` 默认排除 |
| Trace URL | SDK `get_trace_url(trace_id=...)`，再本机 `Invoke-WebRequest` | URL = `http://<internal-ip>:3000/project/proj-f1a85c07-f5bb-48df-9962-b5f375b9d75b/traces/5527f0466c6824c87876dcc5235a86e7`；本机 HTTP 200，最终路径未跳转 | 浏览器可达；未带登录态时是应用/登录页，实际查看需 admin 登录 |

### 10.5 现网部署记录（2026-12-04）

| 项 | 读数 |
|---|---|
| 提交 | `a04c46f937f7531d58f74f6387029282e06739e3`（分支 `feat/evaluation-integration-2026-12-04`，由 git bundle 从 241 旧 rev `59dc0ac4` 增量送入） |
| 构建 | 241 上单镜像 `agent-platform:dev`，IO 守卫 80/6；磁盘 18G 可用、门禁通过；`build rc=0`；A1 探针 `A1 OK langfuse 5.3.0`；镜像内 GIT_REV 回读与提交一致 |
| 分发 | registry `<internal-ip>:5000`，125 / 126 / 241 三节点均 pull 并打回本地 tag；`crictl` 中两个 ref 同为 `sha256:7a9e0df8b2c89...`，无双 ref 漂移 |
| 滚动 | 控制面 126 上 `kubectl -n agent-platform rollout restart deploy/agent-platform`；新 Pod `agent-platform-54c5b7fd6b-76rlb` Running/Ready，节点 <internal-node-02>，imageID `sha256:7a9e0df8b2c89...` |
| 验收 | Pod 内 `EVALUATION_ENABLED=True`、`GIT_REV=a04c46f9...`；`/health` = healthy、`langfuse_enabled/ready=true`、`langfuse_ui_url=http://<internal-ip>:3000`；`/evaluations` 与 `/evaluations/nonexistent` 均 401（路由已注册，未带凭据）；迁移四表 `evaluation_runs/cases/scores/gate_results` 全部存在 |
| 未做 | 未 push 远端；未在现网用 admin 凭据发起真实 `POST /evaluations`（端到端 Run 仍待联调）；T9 删除动作仍需审批 |

### 10.6 端到端 Run 取证（2026-12-04，覆盖层调试）

为避免每个代码修复都触发一轮镜像构建，改用**调试覆盖层**：把最新 Python 文件临时放到 Pod 的 `/tmp`，E2E 脚本按路径加载，不碰已安装代码；验证通过后再做一次正式构建分发。前端按用户建议走本地 dev server，不进镜像循环。

| 项 | 读数 |
|---|---|
| 结构化链路 | 真实 Run `e2e-dce49807`：Experiment `0fddaab5e842c1c4`；15 条 case 落库、1 条 `route_accuracy` score 落库、gate 落库 |
| 门禁行为 | `INCOMPLETE`，原因「存在未成功执行的样本」（15/15 error），**没有假绿** |
| 执行失败根因 | 15/15 `EXECUTION_ERROR`，异常文本 `OpenAIAuthenticationError: 401 ... valid ModelScope token is supplied` ⇒ **现网 LLM 凭据失效**，不是评测代码问题 |
| Trace | `trace_count=0`：Agent 执行在模型调用阶段即失败，尚未产生可关联的 execution/trace id；待凭据修复后复验 |
| 调试期间依次修掉的真实代码缺陷 | 黄金集未进镜像 / dockerignore 排除 / psycopg vs asyncpg / `created_at` 与列数错位 / SDK item 形状 / Score 外键绑定 |
| 当前部署 rev | `8c37e3b5`（2026-12-04 10:18 滚动完成；镜像 `sha256:fffe46fa...`） |

### 10.7 ModelScope 401 复核与 E2E PASS（2026-12-04）

用户反馈平台仍显示约 300 次调用，因此对 401 做了复核：

| 检查 | 读数 |
|---|---|
| Pod 内配置 | `LLM_BASE_URL=https://api-inference.modelscope.cn/v1`、`LLM_MODEL=deepseek-ai/DeepSeek-V4.1-Flash-1017`、`LLM_KEY_LEN=39`、`LLM_ENABLED=True` |
| `/v1/models`（只读） | HTTP 200、40 个模型，目标模型与 fallback 均在列表 ⇒ **key 有效、模型可用** |
| 裸 HTTP chat completions | HTTP 200 |
| 应用内 `build_chat_model().invoke("ping")` | HTTP 200，返回 `pong` |
| `router.decide_route` 的 function_calling 路径 | HTTP 200，`capability='rag'` |

**定性**：08:48–09:03 E2E 期间的 401 未在 09:13 起的任何复核中复现，属外部/瞬时状态，不是本仓代码或凭据配置失效；用户看到的调用量是真实发生的。

**E2E 复核（覆盖层，6 条样本）**：Run `e2e-5396aef8`，Experiment `6eed634ec82ed17b`，`route_accuracy=1.0`，6 条 case 有 execution_id，门禁 **PASS**，PG score 1 条。待查：PG 的 `execution_id` 与 Langfuse 侧 trace id 尚未建立映射（按 trace_id 查询 score 为 0），需在 Provider 侧按 score metadata 回查并落 `langfuse_trace_id`。

**历史待上线提交** `63d1bf60`、`d87911d1`、`5fb75301` 等已于 2026-12-04 随最终 rev `8c37e3b5` 一次性上线。

### 10.8 跨系统 ID 全局审计与治本改造（2026-12-04）

**同类问题定性**：平台内部 ID 与外部系统 ID 没有独立字段、且 metadata/span 属性被假设会自动跨系统传播。审计覆盖 evaluation、query_router、tracing、forensic、federation、observability，共 10 处相关命中。

**本轮已修（治本）**：

1. `ExecutionResult` 拆成 `execution_id`（平台）与 `trace_id`（外部观测），不再用前者冒充后者。
2. `evaluation_cases` 写入真实 `execution_id`；外部 `trace_id` 只由回查到的真实记录写入。
3. Provider 增加 `find_scores_by_metadata`；Langfuse Adapter 两阶段回查（先 observations 取真实 trace id，再按 trace 查 score metadata，需 `fields="details"`）。
4. Orchestrator 落 `langfuse_experiment_id/url`、`langfuse_score_id`、`langfuse_trace_id`，并在返回值给出关联计数。
5. `query_router.py` 成本治理改用请求级 `request_usage["pre"] + request_usage["main"]`，消除对 `planner_runtime.last_trajectory`（deterministic planner 恒空）的依赖。
6. 回归测试覆盖：ID 分离、两阶段回查、外部 ID 分列写入。

**E2E 覆盖层复核**：6 条样本 → `route_accuracy=1.0`、门禁 PASS；首轮回查只落 **3 条 score / 3 条 trace**。根因已定位：**Langfuse score 是异步摄入的**，编排器在 `run_experiment` 返回后立刻查询，部分 score 尚未到齐。隔离实验（6 条本地样本 + 同一 evaluator 包装）在等待 30 秒后查到 **6/6 score**，且每条 trace 都能按 trace_id 查回。治本修复：`EvaluationProvider.find_scores_by_metadata` 改为异步有界轮询（`expected_count=len(cases)`、`timeout_seconds=30`、每 2 秒重试），外部 ID 只从回查到的真实记录写入；超时仍按实得数量落库并记录 `linked_langfuse_scores/traces` 读数，不伪造 6/6。

**登记为债（本轮未修，非 D0）**：

| 位置 | 债 | GitHub Issue |
|---|---|---|
| `query_router.py:373/378/556/561` | `request_id` 实为 session_id 命名，response header 与 body 重复但值不同 | [#173](https://github.com/Light-Towers/agent-platform/issues/173) |
| `tracing.py` + `llm.py` | LLM 回调 trace 未绑定 `tenant_id` / `evaluation_run_id`；未验证写回可读 | [#176](https://github.com/Light-Towers/agent-platform/issues/176) |
| `applications/agent_federation/api/langfuse_adapter.py` | Federator 自身 `get_trace_url` / `eval` 待实现 | [#174](https://github.com/Light-Towers/agent-platform/issues/174) |
| `forensic.py:47-49` | `external_task_receipts` 等外部回执字段定义后未填 | [#175](https://github.com/Light-Towers/agent-platform/issues/175) |
| `main.py:510 / execution_graph.py:84-88` | 启动期全局 hook 无条件注入，评估侧靠构造空列表规避，缺单一装配点 | [#177](https://github.com/Light-Towers/agent-platform/issues/177) |
| `llm.py:271-274` | 观测 metadata 同步依赖 `setattr(get_settings(), ...)` 与全局单例，非显式配置 | [#178](https://github.com/Light-Towers/agent-platform/issues/178) |

### 10.9 最终上线与验收（2026-12-04）

| 项 | 读数 |
|---|---|
| 提交 | `590053737c2472769d7ddcf1766a57ad5b6fea66`（分支 `feat/evaluation-integration-2026-12-04`） |
| 镜像 | `sha256:4c3f4348ccdda81593ff8053aa75934ebf0698d871e29e3357f6e146b80e5e96`，registry 分发 125/126/241 全通过 |
| Pod | `agent-platform-f467b9667-zkczb` Running/Ready，节点 <internal-node-02> |
| E2E Run | `e2e-722731aa`，Experiment `f45782dfdb0506fb`，`route_accuracy=1.0`，门禁 **PASS** |
| 外部关联 | `linked_langfuse_scores=6`、`linked_langfuse_traces=6`、`trace_count=6`；score metadata 含 `evaluation_run_id` / `evaluation_case_id`，trace URL 可读 |
| 全量测试 | `1216 passed / 34 skipped / 5 failed`；5 个均为 `skill_live_check` 连 `<internal-ip>:80` 超时（服务不可达，按设计 fail） |
| Spec | `docs/specs/spec-evaluation-integration-2026-12-04.md` 已存在并同步最终状态 |
| 审计债 | 6 项已建 GitHub issue #173–#178，下次处理 |

**上线后可用性修正（2026-12-04）**：截图发现列表把完整 git sha / dataset_sha256 直接铺出、且"门禁"列误显样本数，侧边栏也没有入口。已修：`App.vue` 增加 `evaluation.view` 控制的「评估记录」菜单；列表改为短 sha、数据集文件名 + 短摘要、中文状态、`gate_decision` 真实决策与开始时间；后端 `list_runs` 用子查询带出最新门禁决策；现网复查又发现 psycopg 返回 tuple 导致第 21 列 `gate_decision` 被 `_RUN_FIELDS` 的 zip 截断，已把字段表补成 `_RUN_FIELDS + ("gate_decision",)` 并用 tuple 形状回归测试守门。前端 lint/typecheck/三门禁与后端 lint/单测均绿。

**结论**：方案内代码任务 T1–T10 与四项收尾（最终上线、Spec、3/6 根因、测试红项）全部关闭。剩余 5 个红项是外部服务不可达，按 live 测试语义应保持失败，不改测试造绿。

## 11. 后续任务（未开工，待开工批准后执行）

| # | 任务 | 交付 / 验收 | 依赖 |
|---|---|---|---|
| T1 | G5 替代落地的 Provider 层：score metadata（含 run/case/tenant）与 `get_trace_url`，Mock 可替换（**本批已完成**） | 单测覆盖 score_id 幂等、metadata 读回（`fields="details"`）与 trace URL；真实 2 条 case 与 PG 归属留 T5 后验收 | 无（API 已验证） |
| T2 | 策略配置层：git 策略文件 + Pydantic schema + `policy_version` + `sha256(policy)` + `load_hot_text` 热加载 | 改阈值不重启；已创建 Run 仍用创建时快照；坏配置回退上一版 | T1 |
| T3 | Provider 与 Langfuse Adapter：`run_experiment(data=..., task=..., evaluators=...)`、`create_score`、`observations.get_many` | Mock Provider 可替换；SDK 异常归一化；不暴露 Langfuse 专有对象 | §8 D-A |
| T4 | 执行适配与隔离：进程内 `plan/execute`；评估 Runtime 传 `post_execution_hooks=[]`；两处 `remember` 加 gate；显式 `caller_permissions` | 逐副作用点断言零落库；非只读工具被拒 | §8 D-D / D-E |
| T5 | 迁移 `023_evaluation` + runs/cases/scores/gate_results 四表 + `api/evaluation_service.py` | 自研 runner 顺序执行；`run_status` 与 `decision` 分字段 | T1 |
| T6 | 评分共享：抽取 `eval/scoring.py` 的 `load_golden` / `score_route_case` / `compute_route_accuracy`（**本批已完成**） | `make eval` 退出码语义不变；CI 与实验用同一评分函数 | 无 |
| T7 | 质量门禁与对比：五态决策、可比性规则、配对 bootstrap + `min_paired=5` | 四条门禁自证测试绿；不可比时显示 INCONCLUSIVE | T2 / T3 / T5 |
| T8 | 前端列表、详情、失败样本、对比页、门禁详情；`/health` 加 `langfuse_ui_url`（直接复用浏览器可达的 `LANGFUSE_HOST`） | §6 D1–D5；token 与 UI 一致性门禁绿 | T5 / T7 |
| T9 | 保留期清理：3 个月到期清理平台 PG 评估记录与 Langfuse 侧 Experiment/Trace/Score；先出人工 SOP，删除动作需审批 | 超期数据可识别、清理可审计、误删可追责；不自动删除生产数据 | T5 |
| T10 | Evaluation Orchestrator + HTTP 创建入口：固化黄金集快照 → 真实执行 → 评分 → 四表落库 → 五态门禁（**本批已完成**） | 2 个单测覆盖内容摘要、6 条 case 闭环、score_id 与门禁判决；`POST /evaluations` 受 `evaluation_enabled` 开关控制（默认关） | T1 / T4 / T5 / T7 |

§8 决策已全部批准；任何代码改动仍需单独的开工批准。D-C 已批准为不启用 Scheduler，不影响 T1–T8。T9 的删除动作属不可逆，不随开工批准自动获得，需单独审批。
