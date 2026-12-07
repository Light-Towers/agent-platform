# Plan：Evaluation Regression & Capability Closure（P1）— 2026-12-06

> 类型：Plan（怎么做 / 分几步 / 验收），对应 `docs/plans/roadmap-agent-evaluation-2026-12-04.md` §3、
> `docs/specs/spec-evaluation-integration-2026-12-04.md` 与 P0 Plan `docs/plans/plan-evaluation-integrity-p0-2026-12-04.md`。
> 状态：**完成并完成修复版真实环境验证；P1 冻结**。P1 实施放行条件见 §0.3。
> 实现分支：`feat/evaluation-integration-2026-12-04` @ `2dc09c4b`（含两轮审计修复与 CI 修复）。
> 阶段定位：P0 保证"一次评测的 PASS 有真实证据"；P1 让"多次评测可以持续比较 Agent 版本质量"。

## 0. 结论与边界

### 0.1 目标

> **让每次 Run 绑定到可复现的真值与评分逻辑，并能与基线做统计上可信的比较，比较结果在页面与 CI 中都可读。**

### 0.2 本轮范围（决策冻结 2026-12-06）

| # | 纳入 | 说明 |
|---|---|---|
| 1 | **Baseline Regression** | Run 可标记为 baseline；新旧 Run 配对比较；统计回归进 Gate；后端 compare 端点 |
| 2 | **Dataset / Evaluator / Agent Version 版本化** | 三层版本锚定，版本从"常量 + 哈希"升级为可查询、可比较的字段 |
| 3 | **前端评测任务闭环** | 创建入口 + 执行状态 + 历史记录 + 详情展示 + 对比页接真后端 |
| 4 | **真异步化（第 3 项的依赖）** | `POST /evaluations` 从"声明 202 但同步阻塞"改为真异步；任务状态持久化、取消、超时 |
| 5 | **Quality Profile 配置化** | `gate_policy.json` 声明必需指标与阈值；Gate 按 profile 分支；不新建 Evaluator |

**登记为后续评估、本轮不做**（roadmap §3 的另 4 项）：

- 多维评测指标与分层分析（Router 之外的 RAG / SQL / Tool / Safety Evaluator）。
- Trace → Evaluation 的失败样本回流。
- 任务级并发控制与调度（本轮仅有界并发，不做队列 / 取消重试策略）。
- 新 Evaluator 接入（含 Safety Evaluator）。

### 0.3 实施放行条件（已满足）

P0 的真实环境证据已于 2026-12-07 闭环（P0 Plan §9.5：P1 实施放行 = YES）：

1. 控制面集群基线完成；知识库依赖与 `<internal-host>` 单独登记为环境债。
2. rev `c1ccd188` 完成构建 / 分发 / rollout，Pod `agent-platform-5dc98484c6-x7zmw`、digest `0314d6be...` 留档。
3. 完整 15 条 golden E2E 完成：12 success + 3 skipped（`code_execution` 有副作用能力，Profile 排除），`route_accuracy=1.0`、`evidence_status=COMPLETE`、Gate=PASS。
4. 023 存量预检与 024 隔离库 up/down / 跨租户 FK 校验全部通过。

实施前仍需确认本 Plan §1 P1-0 决策；不得把 P0 基础问题顺延到 P1。

## 1. P1-0：设计决策冻结（开工前）

| 决策项 | 结论 | 理由 |
|---|---|---|
| Baseline 的载体 | 平台内 Run 标记为 `is_baseline=true`；**不**复用 `eval/baselines/*.jsonl`（那是 CLI 双 planner 基线，口径不同） | 平台 Run 已绑定三层指纹与证据链，CLI 文件没有 |
| Baseline 的选择方式 | 手动标记（admin 在详情页点"设为基线"），同一 `(dataset_sha256, evaluator_version)` 只有一个 active baseline；切换 baseline 走新标记，旧标记自动失效 | 避免自动选 baseline 造成统计口径漂移 |
| 可比性判据 | `dataset_sha256` 相同 + `evaluator_version` 相同 + `profile` 相同；任一不同 → INCONCLUSIVE，不做回归判决 | P0 gate 已有 `comparable` 参数，接上即可 |
| 回归统计 | 沿用 `paired_regression()`（2000 次 bootstrap、seed=0、配对 < 5 判 INCONCLUSIVE）；不引入新统计量 | 现有实现已可测，避免重复造轮子 |
| 版本化字段落点 | `evaluation_runs` 增 `dataset_version` / `evaluator_version` / `agent_version` / `is_baseline` / `profile`；**不**新建版本表 | 字段少、查询简单；版本表是 P2 候选 |
| Dataset 版本语义 | `dataset_version` = 人类可读语义版本（如 `golden.v2`），`dataset_sha256` 仍是内容真值；两者同时存，前者不参与可比性判据 | 保留"内容相同即同版本"的硬判据 |
| Evaluator 版本 | `evaluator_version` 从常量升级为 DB 列；`evaluator_config_version` 保持策略 hash 语义 | 现有 `config_version` 混装两者，拆开 |
| Agent 版本 | `agent_version` = `git_rev`（服务端注入），`image_digest` 另存；不解析 semver | 与部署证据直接对齐 |
| 任务状态机 | `CREATED → PREPARING → RUNNING → SCORING → COMPLETED`；异常 `ERROR` / `INCOMPLETE`；取消 `CANCELLED`；超时 `TIMEOUT`（共 9 态） | 前端已有 5 个中间/终态标签（`PREPARING/RUNNING/SCORING/TIMEOUT/CANCELLED`），后端补齐写入方 |
| 异步载体 | 后台 `asyncio.Task` + DB 持久化状态；**不**引入 Celery / 外部队列 | 单实例评测、并发有界，队列是过度设计 |
| 并发上限 | 全局 `Semaphore`，默认 1，配置项 `evaluation_max_concurrency`；按任务而非按 case | 复用现有 case 内 `max_concurrency=1` 的语义 |
| 取消语义 | 协作式：DB 写 `cancel_requested=true`，执行循环在 case 边界检查并写 `CANCELLED`；不强制 kill 线程 | 强制中断会破坏证据链完整性 |
| 超时语义 | 任务级 `timeout_minutes`（默认 30），在 case 边界检查；超时写 `TIMEOUT`，Gate=ERROR | 与 P0 "外部 score 超时不改 Run 状态" 分开：这是整体执行超时 |
| Quality Profile | `gate_policy.json` 增 `profiles.<name>.required_metrics` / `thresholds` / `safety_required`；Gate 按 Run 的 `profile` 取配置：`profile` 为空 → 回退 `router_quality_profile`；非空但无对应配置 → INCONCLUSIVE | 现有 `SAFETY_REQUIRED_PROFILES` 硬编码迁移到配置；缺省与未知明确分流 |
| 失败样本 | 已有样本接口 + 前端详情展示；本轮只加"只看失败"筛选，不做 Trace 回流 | 回流属 roadmap 第 5 项，已登记为不做 |

## 2. 现状基线（代码事实，2026-12-06）

### 2.1 已具备（P0 产物）

- **后端评测模块**：`api/evaluation_router.py`（6 个只读端点）、`api/evaluation_service.py`（023/024 独占 DB 层）、`evaluation/orchestrator.py`（真实执行 + 三层指纹 + 证据链）、`evaluation/gate.py`（五态 + `paired_regression()`）、`evaluation/policy.py`（策略热加载 + hash）、`evaluation/langfuse_adapter.py`（唯一 SDK 调用点）。
- **P0 缺陷已修**：汇总分绑第一条 Case 已删除（改 `create_run_metric()`）；`link_langfuse_ids()` 返回真实更新行数；`gate.py` 无 `safety_pass=True` 默认值；证据参数进 `decide()`；指纹服务端生成；列表 total 独立 COUNT；详情带 tenant 过滤。
- **回归基础设施**：`gate.py` `decide()` 有 `comparable` / `baseline_scores` 参数但 orchestrator 未传；`paired_regression()` 已实现；`agent_core/metrics/compare.py::bootstrap_mean_diff_ci()` 可复用。
- **版本痕迹**：`dataset_sha256`、`case_order_hash`、`schema_version='golden.v1'`、`parser_version='orchestrator.v1'`、`evaluator_version` 常量、`evaluator_config_version` 常量、`git_commit`、`policy_version`/`policy_hash`、`forensic_snapshot`（024）。
- **前端**：`web/src/api/evaluation.ts`（5 个 GET）、`EvaluationView.vue`（列表/详情/对比三态）、3 条路由、侧边栏「评估记录」入口。

### 2.2 缺口（P1 要补）

| 缺口 | 代码事实 |
|---|---|
| baseline 未接入 | `orchestrator.py` L504-514 调 `decide()` 未传 `baseline_scores` / `comparable`；`gate_policy.json` `regression.enabled=false` |
| 无 compare 端点 | 后端 6 个端点无 compare；前端对比页是纯客户端聚合（`EvaluationView.vue` L83-98） |
| 版本不可查询 | `evaluator_version` 是常量、DB 无列；无 dataset_version / agent_version / is_baseline / profile 列；无版本注册表 |
| 任务同步阻塞 | `POST /evaluations` 声明 `status_code=202` 但请求内直接 `await orchestrator.run()`；无 `BackgroundTasks` / `create_task` |
| 状态无写入方 | `run_status` 只写 `ERROR / INCOMPLETE / COMPLETED`；前端标签 `PREPARING / RUNNING / SCORING / TIMEOUT / CANCELLED` 后端无对应写入 |
| 无取消 / 任务超时 / 并发上限 | 无取消端点与标志；仅 Langfuse 回查 30s 有界轮询；case 内 `max_concurrency=1`，无任务级并发控制 |
| 前端无创建入口 | `evaluation.ts` 仅 5 个 GET，无 POST / compare / cancel；无创建表单、任务状态轮询、失败筛选 |
| Profile 硬编码 | `gate.py` `SAFETY_REQUIRED_PROFILES` 在代码里；`evaluation.ts` `EvaluationRun` 未暴露 profile / evaluator 版本字段 |

## 3. 目标架构

### 3.1 数据模型（迁移 025）

```
evaluation_runs（024 基础上新增列）
  + dataset_version      TEXT NOT NULL DEFAULT 'golden.v1'
  + evaluator_version    TEXT NOT NULL DEFAULT ''
  + agent_version        TEXT NOT NULL DEFAULT ''
  + image_digest         TEXT NOT NULL DEFAULT ''
  + profile              TEXT NOT NULL DEFAULT 'router_quality_profile'
  + is_baseline          BOOLEAN NOT NULL DEFAULT false
  + cancel_requested     BOOLEAN NOT NULL DEFAULT false
  + timeout_minutes      INTEGER NOT NULL DEFAULT 30 CHECK (timeout_minutes > 0)
  + completed_score_at   TIMESTAMPTZ
  UNIQUE  Partial: (dataset_sha256, evaluator_version, profile) WHERE is_baseline = true
```

规则：

- `is_baseline=true` 的部分唯一约束保证"同一口径只有一个 active baseline"；切换 baseline 先清旧标记再置新标记，在同一事务内完成。
- `cancel_requested` 与 `run_status` 分离：前者是意图，后者是既成事实；执行循环在 case 边界把意图落实为 `CANCELLED`。
- `dataset_version` 是语义标签，`dataset_sha256` 才是可比性真值；两者独立，允许"`golden.v2` 与 `golden.v1` 内容相同"的情况。
- 所有新列 `NOT NULL DEFAULT`，保证 024 存量数据可读；down 只删本迁移新增对象。

### 3.2 Baseline Regression 链路

```
Run A（baseline, is_baseline=true）
   └─ dataset_sha256 / evaluator_version / profile  ← 可比性锚点
Run B（candidate）
   └─ POST /evaluations/compare?baseline=<id>&candidate=<id>
        ├─ 可比性检查（三锚点）→ 不可比 → INCONCLUSIVE
        ├─ 从两 Run 取 route_accuracy 逐 case 配对
        ├─ paired_regression() → {delta, ci_low, ci_high, significant}
        └─ 写 evaluation_gate_results（decision=PASS/FAIL/INCONCLUSIVE，comparison 详情进 result_detail）
```

Gate 优先级在 P0 §3.4 的 11 步之后插入回归分支（仍保持"不可比 → INCONCLUSIVE"在阈值判定之前）：

```
12. regression.enabled 且 baseline_scores 存在 → paired_regression()；
    显著下降 → FAIL；不可比 / 样本不足 → INCONCLUSIVE；否则继续
```

### 3.3 异步任务状态机

```
POST /evaluations  → 202 + run_id（立即返回）
       ↓
后台 asyncio.Task：CREATED → PREPARING → RUNNING → SCORING → COMPLETED
                              ↓           ↓          ↓
                         CANCELLED / TIMEOUT / ERROR / INCOMPLETE
```

- 任务注册表：进程内 `dict[run_id, asyncio.Task]`，用于取消与去重；重启后从 DB 读未完成 Run 并登记为"孤儿任务"（本轮只标记 ERROR，不自动恢复）。
- 状态写入统一走 `evaluation_service.update_run_status()`，禁止绕过；每个状态迁移写 `updated_at`。
- case 边界检查：`cancel_requested` 与 `deadline`；命中即停止后续 case，写终态，已完成的 case score 保留（证据链仍完整）。

### 3.4 前端任务闭环

| 能力 | 落点 | 对应后端 |
|---|---|---|
| 创建评测 | `EvaluationView.vue` 列表页 "新建评测" 按钮 → 表单（选 dataset/profile/timeout） | `POST /evaluations`（真异步） |
| 执行状态 | 列表行状态徽章每 3s 轮询（仅当存在非终态 Run 时开启） | `GET /evaluations` 已返回 `run_status`，本轮补 025 新状态值的写入方 |
| 历史记录 | 现有列表，加 profile / baseline 标记列 | `list_runs`（增 025 字段） |
| 失败样本 | 详情页"只看失败"筛选 | `GET /evaluations/{id}/cases?case_status=FAILED` |
| 设为基线 | 详情页按钮（admin） | `POST /evaluations/{id}/baseline` |
| 对比 | 现有对比页改接真后端 | `GET /evaluations/compare?baseline=&candidate=` |
| 取消 | 详情页"取消"按钮（仅非终态可见） | `POST /evaluations/{id}/cancel` |

### 3.5 Quality Profile 配置化

```json
{
  "profiles": {
    "router_quality_profile": {
      "required_metrics": ["route_accuracy"],
      "thresholds": {"route_accuracy": 0.8},
      "safety_required": false
    },
    "full_agent_profile": {
      "required_metrics": ["route_accuracy", "safety_violation"],
      "thresholds": {"route_accuracy": 0.8},
      "safety_required": true
    }
  }
}
```

- `GatePolicy` 增 `profiles: dict[str, ProfileConfig]`，保留顶层 `thresholds` 向后兼容。
- Gate 从 `run.profile` 取配置：空 profile → 回退 `router_quality_profile`；非空但无对应配置 / 配置缺 `required_metrics` 或 `thresholds` → INCONCLUSIVE（Fail Closed）。
- `router_quality_profile` 的 `safety_required=false`：Safety=NOT_RUN **不阻塞** PASS，与 P0 冻结决策一致。
- `safety_required` 从代码常量迁到配置；`full_agent_profile` 把 `safety_violation` 列为必需指标，但本轮无 Safety Evaluator ⇒ 该 profile 的 Run 恒为 Safety=NOT_RUN → INCONCLUSIVE（这是**刻意保留**的配置位，用于后续接入 Evaluator，不是本轮可 PASS 的 profile）。
- compare 端点的 decision 枚举同 Gate 五态：`PASS / FAIL / INCONCLUSIVE / ERROR / INCOMPLETE`；超时场景 `TIMEOUT` 是 Run 状态，Gate 相应判 `ERROR`。

## 4. 任务分解

> 编号按数据流分组（P1-1 数据 → P1-2 回归 → P1-3 异步 → P1-4 前端 → P1-5 Profile）；**实际执行顺序见 §7**，其中 P1-5 / P1-3 分别作为 P1-2 / P1-4 的依赖提前。

### P1-1 迁移 025 与服务层版本字段

- 新增 `025_evaluation_versioning.up/down.sql`：§3.1 全部列与部分唯一索引。
- `evaluation_service.py`：字段表补列；`create_run()` 接收新字段；`set_baseline()` 事务内切换；`update_run_status()` / `request_cancel()` 统一入口。
- `orchestrator.py`：三层版本从常量升级为参数；`agent_version` 取服务端 `git_rev`；`profile` 从请求进入（白名单校验）。
- 验收：up/down 在隔离库通过；025 存量（024 数据）可读；同一口径重复 baseline 被 DB 拒绝。

### P1-2 Baseline Regression 接入

- `gate.py`：`decide()` 增 `profile_config` 参数；回归分支按 §3.2 插入；`paired_regression()` 复用不重写。
- `evaluation_service.py`：新增 `get_baseline(dataset_sha256, evaluator_version, profile)` 与 `list_case_scores(run_id)`。
- `evaluation_router.py`：新增 `GET /evaluations/compare`、`POST /evaluations/{id}/baseline`；端点统一 tenant 过滤与 `evaluation.view` 能力码。
- `orchestrator.py`：候选 Run 完成时自动取 baseline 并传 `baseline_scores` 给 Gate；comparable 判据在 Gate 内执行。
- 验收：同口径比较返回 bootstrap CI；不同 dataset / evaluator / profile → INCONCLUSIVE；baseline 证据不完整 → 拒绝作为 baseline。

### P1-3 真异步化

- `evaluation_router.py`：`POST /evaluations` 建 Run 后立即起 `asyncio.Task` 并返回 202；任务注册表进程内维护。
- `orchestrator.py`：状态迁移按 §3.3 写 DB；case 边界检查 `cancel_requested` 与 deadline；孤儿任务在启动时标 ERROR。
- `evaluation_service.py`：`request_cancel()`、`update_run_status()`。
- 新增 `evaluation_router.py` `POST /evaluations/{id}/cancel`。
- 验收：创建后立即返回（<1s）；状态流转可在 DB 与 API 读到；取消后不再写新 case score；超时写 TIMEOUT 且 Gate=ERROR；并发上限生效。

### P1-4 前端任务闭环

- `web/src/api/evaluation.ts`：补 `createEvaluation` / `compare` / `setBaseline` / `cancel` 四个写端点类型与调用。
- `EvaluationView.vue`：创建表单、状态轮询、失败筛选、baseline 按钮、取消按钮、对比页接真端点。
- `router/index.ts`：不变（已有三条路由）。
- 验收：前端 lint/typecheck/tokens/events/ui-consistency 全绿；事件门禁新增端点成对性通过；admin 可见、非 admin 不可见。

### P1-5 Quality Profile 配置化

- `policy.py`：`GatePolicy` 增 `profiles` 与 `get_profile(name)`；`policy_hash` 覆盖完整配置。
- `gate.py`：从 `SAFETY_REQUIRED_PROFILES` 硬编码迁到 `profile_config`；未知 profile Fail Closed。
- `eval/gate_policy.json`：填 `profiles` 段。
- 验收：切换 profile 后必需指标与阈值随之变化；未知 profile → INCONCLUSIVE；`full_agent_profile` 的 Safety=NOT_RUN 仍 INCONCLUSIVE。

## 5. 验收总表

### 5.1 正向验收

| 验收项 | 通过标准 |
|---|---|
| 数据模型 | 025 up/down 在隔离库通过；024 存量可读；重复 baseline 被部分唯一索引拒绝 |
| Baseline 标记 | admin 可在详情页设为 baseline；同口径只留一个 active baseline |
| 回归比较 | 同 dataset/evaluator/profile 的两 Run 返回 bootstrap CI；显著下降 → FAIL；无显著变化 → PASS |
| 版本查询 | 列表/详情可查 dataset_version / evaluator_version / agent_version / profile / is_baseline |
| 真异步 | `POST /evaluations` <1s 返回 202 + run_id；状态流转可在 API 读到；不是"202 但同步阻塞" |
| 取消 / 超时 | 取消后不再写新 case score；超时写 TIMEOUT、Gate=ERROR；已写 score 证据链完整 |
| 前端闭环 | 创建 → 轮询状态 → 详情 → 失败筛选 → 设为基线 → 对比，全链路可走通 |
| Profile 配置化 | 改 `gate_policy.json` 后新 Run 按新 profile 判定；无需改代码 |
| 门禁 | ruff / architecture / public-mirror / 前端全门禁绿；`make test` 无新增 failed |

### 5.2 反向故障注入（必须全部不能假 PASS）

| 故障场景 | 预期 |
|---|---|
| baseline 的 evidence_status != COMPLETE | 拒绝作为 baseline；compare 返回 INCONCLUSIVE |
| 两 Run 的 dataset_sha256 不同 | INCONCLUSIVE，不做回归判决 |
| 两 Run 的 evaluator_version 不同 | INCONCLUSIVE |
| 两 Run 的 profile 不同 | INCONCLUSIVE |
| 配对样本 < 5 | INCONCLUSIVE |
| 未知 profile 名 | INCONCLUSIVE（Fail Closed） |
| 取消后继续写 case score | 写入被拒，Run=CANCELLED |
| 超时后继续写 case score | 写入被拒，Run=TIMEOUT，Gate=ERROR |
| 并发超过 `evaluation_max_concurrency` | 新任务排队或拒绝，不突破上限 |
| 前端未带 `evaluation.view` 访问写端点 | 403，不改数据 |
| 跨租户访问 compare / baseline / cancel | 404 或统一拒绝 |
| 025 down 后 024 数据不可读 | 迁移失败，不得发布 |

## 6. 风险与控制

| 风险 | 控制 |
|---|---|
| 真异步引入状态机竞态 | 状态迁移统一走 `update_run_status()`；终态不可回退；测试覆盖并发取消与完成 |
| baseline 自动切换导致口径漂移 | 手动标记 + 部分唯一约束；切换在同事务；记录切换审计 |
| Profile 配置化后阈值误配 | 配置缺项 Fail Closed；`policy_hash` 绑定 Run；未知 profile → INCONCLUSIVE |
| 025 影响 024 现网数据 | 只增列/索引；down 只删新增对象；上线前备份 + 隔离库先跑 |
| 前端轮询造成请求放大 | 仅存在非终态 Run 时轮询，间隔 3s；终态立即停止 |
| P0 真实环境证据未闭环就开工 | §0.3 硬约束；未满足不得开工 |

## 7. 建议执行顺序

1. **P1-0 决策冻结**：确认 §1 全部项，同步本 Plan 状态。
2. **P0 放行检查**：逐条核对 §0.3；未通过则停在此步。
3. **P1-1 迁移 025 + 服务层版本字段**。
4. **P1-5 Quality Profile 配置化**（P1-2 的依赖，提前做）。
5. **P1-3 真异步化**（P1-4 的依赖，提前做）。
6. **P1-2 Baseline Regression 接入**。
7. **P1-4 前端任务闭环**。
8. 全量测试 + 故障注入矩阵 + 真 PG 迁移预检。
9. 按 `docs/operations/evaluation-deploy-checklist.md` 构建分发一次，完成完整 E2E 取证。

## 8. 明确不做

- 多维评测指标与分层分析（RAG / SQL / Tool / Safety Evaluator）——roadmap §3 第 4 项，登记后续评估。
- Trace → Evaluation 失败样本回流——roadmap §3 第 5 项。
- 任务级分布式队列 / 调度 / 重试策略——本轮只有进程内 `asyncio.Task` + `Semaphore` 上限。
- 新 Evaluator 接入（含完整 Safety Evaluator）——`full_agent_profile` 只保留配置位。
- 版本注册表 / 版本提升审批流——P2 候选。
- 把 P0 未闭环的真实环境证据顺延到 P1。

## 9. 实现记录（2026-12-07）

| 项 | 状态 |
|---|---|
| 迁移 025 | 已新增：版本字段、baseline 部分唯一索引、取消/超时字段；静态守门测试绿 |
| 服务层 | 已实现 `set_baseline` / `get_baseline` / `request_cancel` / `is_cancel_requested` / `mark_orphan_runs` / `list_case_scores` |
| Profile 配置化 | `GatePolicy.profiles` + `eval/gate_policy.json` 两 Profile；未知 Profile Fail Closed |
| Baseline Regression | `GET /evaluations/compare` 接 `paired_regression()`，不可比 → INCONCLUSIVE；候选 Run 自动取 baseline 证据 |
| 真异步 | `POST /evaluations` 立即返回 202 + run_id；`asyncio.Task` 注册表 + `Semaphore`；状态机含 PREPARING/RUNNING/SCORING/TIMEOUT/CANCELLED |
| API | 新增 compare / baseline / cancel；cases 支持 `case_status` 筛选；写端点仍受 `evaluation.view` 保护 |
| 前端 | 创建表单、轮询、失败筛选、设为基线、取消、对比页接真后端 |
| 本地审核 | ruff / 架构 / 前端 lint / typecheck / 三前端门禁全绿；专项 57/57；全量 1286 passed / 34 skipped / 5 skill_live 外网超时 |

### 9.1 真实环境验证（2026-12-07）

| 项 | 读数 |
|---|---|
| 部署 rev | `c682731f18c056b1968b5a18f8465cad5504523d`，镜像 `sha256:f37a5fce2a3d79e2820c41ff2c44ae5e66bec1fb2e727990c376c4fbdb758073` |
| Pod | `agent-platform-c4f4584b5-jjjd2` Running/Ready |
| 025 真 PG | 现网 9 个新列与 `uq_evaluation_run_active_baseline` 部分唯一索引存在；隔离库 023 → 024 → 025 up、重复 active baseline 拒绝、025 down 后恢复 024 形状，全部通过 |
| P1 异步烟测 | run `72f14f407b624533adf9dca084f92606`；创建响应 `14.02ms`；状态序列 `CREATED → RUNNING → SCORING → COMPLETED` |
| E2E 数据 | 15 样本：12 success + 3 skipped（`code_execution`）；12 Score / 1 Run Metric；`evidence_status=COMPLETE`；Gate=PASS |
| baseline / compare | 同一 Run 设为 active baseline：`is_baseline=true`；`GET /evaluations/compare` 返回 `comparable=true`、`decision=PASS` |
| 模型额度 | 只执行 1 次完整评测；没有为每次修复重复调用真实模型 |
| 忽略项 | `skill_live_check` 连 `<internal-host>:80` 超时按用户指示忽略；Milvus / 知识库依赖仍单独登记为环境债 |

**结论：P1 在 `c682731f` 完成首轮真环境验证。** 后续审计发现异步状态、Baseline 准入、Compare 结果混写等问题，已由 `2bcf0b89` 修复；修复版尚未重新部署验证。

### 9.2 审计修复（2026-12-07，本地审核通过）

| 问题 | 修复 |
|---|---|
| `GET /evaluations` 调用 `mark_orphan_runs()` 误杀运行中任务 | 已从列表接口移除；补反向测试 |
| 异步路径未回填服务端指纹 | 新增 `update_run_fingerprints()`，Orchestrator `create_record=False` 时回填 |
| 客户端可伪造 `git_commit`，`image_digest` 为空 | 创建 Run 要求服务端 `GIT_REV`，`IMAGE_DIGEST` 只取服务端配置 |
| Regression 未进入默认 Gate | `gate_policy.json` 启用 `paired_regression` 并统一 `route_accuracy max_drop=0.05` |
| Compare API 使用硬编码 0.05 | Compare 与 Orchestrator 共用策略阈值 |
| Compare 只取样本交集，允许 INCOMPLETE Run | Compare 校验 Run=COMPLETED、evidence=COMPLETE、样本集合与指标版本完全一致 |
| Gate=FAIL 的 Run 可被设为 Baseline | `set_baseline()` 要求 COMPLETED + COMPLETE + RUN_GATE=PASS |
| Compare 结果覆盖原始 Gate | 026 增加 `result_type`，列表与详情只读取 `RUN_GATE` |
| Baseline 唯一键缺 tenant_id | 026 重建为 `(tenant_id, dataset_sha256, evaluator_version, profile)` |
| 详情页不轮询终态 | 详情页对非终态 Run 轮询并在终态停止 |

本地审核：专项 65/65，全量 `1294 passed / 34 skipped / 5 skill_live 外网超时（已忽略）`，ruff / 架构 / 前端门禁全绿。

**待办：修复版真环境验证后，才能再次冻结 P1。** P2 Plan 已编制，但不得在 P1 修复版验证前开工。

### 9.3 第二轮审计修复（2026-12-07，本地审核通过）

| 问题 | 修复 |
|---|---|
| Baseline 切换在 autocommit 下先清旧失败会导致无基线 | `set_baseline()` 改为显式事务：先校验资格，再 `pg_advisory_xact_lock`，最后清旧/设新 |
| Compare 只比较两边已有 Score 集合，共同缺失不可见 | Compare 从当前 golden 推导预期样本与应评分样本，要求两边样本集合、Score 集合、Metric 版本完全一致 |
| Compare 无法识别重复/未关联 Score | 逐 Case Score 返回 `score_id` / `langfuse_score_id` / `persist_status`；Compare 校验重复与关联状态 |
| Regression 启用但无 Baseline 时语义隐含 | `RegressionRule.baseline_required` 显式配置；Gate 输出 `regression_status`，要求 Baseline 但缺失时 INCONCLUSIVE |
| 指纹回填 0 行仍继续执行 | Orchestrator 检查 `update_run_fingerprints()` 行数，0 行立即 Fail Closed |
| 026 down 在跨租户 Baseline 情况下不可逆 | down 增加冲突预检，存在重复 active baseline 时拒绝回滚并给出明确错误 |
| P2 Plan 状态与命名不严谨 | 修正 P0/P1 状态、分离 Release Gate 与 Approval、改用 `compare_result_id`、补充环境与部署身份 |

本地审核：专项 68/68，全量 `1297 passed / 34 skipped / 5 skill_live 外网超时（已忽略）`，ruff / 架构 / 前端门禁全绿。

**仍未完成：** 修复版真环境验证、真实 Baseline 切换失败回滚、真实 Candidate 退化触发 Regression FAIL、GitHub Actions 非 Evaluation 项（公开镜像文档门禁、HA schema）。

### 9.4 修复版真环境验证（2026-12-07）

| 项 | 读数 |
|---|---|
| 部署 rev | `2dc09c4b9fb3579e0a4a97d5fd5679145f678366` |
| 镜像 digest | `sha256:72e6a1b64ce0a502bf2f76645fadc2b1d4122497f53ba9ff4b74e14b630f33d4` |
| Pod | `agent-platform-69bbd5795-l2rs8` Running/Ready |
| 026 schema | `evaluation_gate_results.result_type` 存在；baseline 唯一索引含 `tenant_id` |
| 027 schema | `episodic_memories.capability_names jsonb DEFAULT '[]'::jsonb` 存在 |
| Baseline 事务 | 有效 baseline `72f14f407b624533adf9dca084f92606`；尝试用真实 `INCOMPLETE` Run `e2e-7c46d199` 切换失败后，旧 baseline 保持，结果 `ROLLED_BACK` |
| Regression FAIL | Candidate `audit-regression-candidate`：`route_accuracy=0.667`、`evidence_status=COMPLETE`、自身 Gate=FAIL；compare `comparable=true`、`decision=FAIL`、`max_drop=0.05` |
| 模型额度 | 回归验证使用 fake provider + degraded adapter；**未调用真实模型** |
| 文档门禁 | `lint_public_mirror.py` 0 violation（1 个既有 WARN） |
| skill_live | 内网主机超时按用户指示忽略 |

**结论：P1 冻结。** 下一步进入 P2 Plan 评审冻结与实施准备。

