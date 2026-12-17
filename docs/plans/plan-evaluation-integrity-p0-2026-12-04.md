# Plan：Agent Evaluation Integrity & Governance Foundation（P0）— 2026-12-04

> 类型：Plan（怎么做 / 分几步 / 验收），对应架构级评审结论与
> `docs/specs/spec-evaluation-integration-2026-12-04.md`。
> 状态：**方案 v2，已并入第二轮架构评审；未开工、未改代码**。
> 阶段定位：见 `docs/plans/roadmap-agent-evaluation-2026-12-04.md`（P0 详细方案，P1/P2/P3 仅方向）。
> 基线分支：`feat/evaluation-integration-2026-12-04` @ `604bc1857119d673462e88a49d5c21c6c26c28e2`（方案冻结时的基线，保留历史）。
> 当前 HEAD（2026-12-07）：`c1ccd1881caec835c2e0842243c3a7e880f492c2`。隔离环境与真实环境验证均完成，详见 §9.5；P1 实施放行 = YES（5 个 `skill_live_check` 外网超时为既有环境债）。

## 0. 结论与边界

评审结论成立：当前 Evaluation Integration 已能跑通执行、落库、Langfuse 关联、五态门禁与页面展示，但**结果可信性**还没闭环。P0 专项只做一件事：

> **让每一个 PASS 都有真实、完整、可追溯的证据；任何不完整、未执行、不可核实的评测都不能判 PASS。**

本轮**不做**：

- 前端发起评测、后台任务状态、取消/重试（P1）。
- 回归 baseline 真正接入、Agent 版本聚合、发布阻断（P1/P2）。
- 线上问题转样本、标注闭环、周期质量评估（P2）。
- 重写 Langfuse Adapter 或引入新评测平台。
- 建设完整 Safety Evaluator（P0 只引入 Profile 语义与最小可验证接口）。

## 1. P0-0：设计决策冻结（开工前）

**P0-0 不是代码任务**，是把下面决策写入本 Plan 与 Spec，避免开发中临时改语义。

| 决策项 | 推荐结论 | 备注 |
|---|---|---|
| Quality Profile | 当前默认 `router_quality_profile`；Safety 不在此 Profile 必需指标内 | 完整 `full_agent_profile` 可要求 Safety，但必须有真实 Evaluator |
| Safety Evaluator | 本轮不建完整评测器；只定义 `safety_status` 接口与 Profile 开关 | `NOT_RUN` 在 router profile 中不阻塞；在要求 Safety 的 profile 中 → INCONCLUSIVE |
| Run Status vs Gate Status | **分离**：Run 只反映 Agent 执行；Gate 反映证据充分性与质量判决 | 外部 score 超时不改 Run=COMPLETED，只让 Gate=INCONCLUSIVE |
| Score Completeness | 按 `Case × Metric` 精确关联校验，非仅数量 | 重复/错绑/缺任一必需项都不能 PASS |
| Metric 唯一键 | `(run_id, case_id, metric_name, metric_version)`；外部 `langfuse_score_id` 在 run 内唯一 | Run Metric 独立表，无 case_id |
| ExecutionPolicy | 缺失/不可验证时 **Fail Closed**，评测失败，不允许降级为生产模式 | 副作用在真正边界强制检查 |
| Tenant Isolation | `run_id` 保持全局唯一；同时增加 `(tenant_id, id)` 唯一约束以支持复合外键 | 所有子表使用 `(tenant_id, run_id)` 复合外键 |
| Fingerprint | 分 Run / Evaluator / Case 三层；规范化 JSON；禁止密钥进入 hash 输入 | 只把可复现环境字段纳入 hash |
| `evaluation_enabled` | 保持 `True`（用户明确要求打开），修正注释与部署说明 | 若要恢复默认关，是一行配置反转 |
| 分支 | **继续当前 `feat/evaluation-integration-2026-12-04`** | 用户确认：连续推进，不另开分支；按提交粒度回滚 |

## 2. 当前问题到 P0 任务的映射

| 评审问题 | 当前证据 | P0 处理 |
|---|---|---|
| 汇总 Score 绑到第一条 Case | `orchestrator.py:184-187` 只调用一次 `record_score()` | Case Score 与 Run Metric 分表；6 Case → 6 Score + 1 Metric |
| 外部 Score 关联计数假绿 | `link_langfuse_ids()` 只更新已有 Score 行 | 按 Case×Metric 精确关联；实际落库行数与唯一性共同校验 |
| Safety 默认通过 | `gate.py:42` `safety_pass: bool = True` | Profile 化 `safety_status`；要求 Safety 的 profile 中未执行不得 PASS |
| 外部评分缺失仍可能 PASS | `decide()` 不检查关联完整性 | 新增证据完整性参数，进门禁优先级 |
| Run/Score 状态混淆 | Run 状态机与 Gate 判决未分离 | Run=COMPLETED 可与 Gate=INCONCLUSIVE 并存 |
| Graph Planner 可能写生产记忆 | `graph.py` 用全局 `get_pool()` | 统一 ExecutionPolicy，副作用边界 Fail Closed |
| 指纹不完整/客户端可传 | `RunSpec.config_fingerprint` 来自请求 | 服务端生成三层指纹，忽略客户端值 |
| 列表 total 不准 / 详情无 tenant | `total=len(rows)`；详情只按 run_id | 独立 COUNT；服务端 tenant 过滤 |

## 3. 目标架构

### 3.1 数据分层

```
evaluation_runs                 Run 级身份/版本/状态/evidence_status
  ├── evaluation_cases          Case 级执行结果 + forensic_snapshot
  │     └── evaluation_scores   逐 Case 分数（Case Score）
  ├── evaluation_run_metrics    Run 级汇总指标（Run Metric）
  └── evaluation_gate_results   门禁判决与原因
```

规则：

- `evaluation_scores` **只存 Case Score**，`case_id` 非空。
- `evaluation_run_metrics` **只存 Run Metric**，不存在 `case_id`。
- Safety 结果以 Case Score（如 `safety_violation`）落逐样本结果；汇总为 `safety_violation_rate` Run Metric；`safety_status` 写入 Gate detail。
- `evaluation_runs.evidence_status` 独立表示证据完整性：`PENDING / COMPLETE / PARTIAL / ERROR`。
- Langfuse 仍是 Experiment/Trace/Score 的外部权威；平台表存归属、映射与门禁证据。

### 3.2 Quality Profile 语义

当前默认 profile：`router_quality_profile`。

- 必需指标：`route_accuracy`（Case Score + Run Metric）。
- Safety：不要求；即使未执行，也不阻塞 Router Profile 的 PASS。
- PASS 的语义必须表述为 **Router Quality PASS**，不得对外称完整 Agent 质量通过。

扩展 profile：`full_agent_profile`（本轮不实现评测器，只保留配置位）。

- 可要求 Safety、RAG、SQL、Tool 等指标。
- 若配置了 Safety 但 Evaluator 未执行：`NOT_RUN` → INCONCLUSIVE。
- Safety Evaluator 异常 → ERROR；发现违规 → FAIL。

### 3.3 Run 状态与 Gate 状态分离

```
Agent Cases 执行
  ├─ 异常 ─────────────────────────→ Run = ERROR
  ├─ Case 未全部完成 ───────────────→ Run = INCOMPLETE
  └─ 全部完成 ─────────────────────→ Run = COMPLETED
                                      ↓
外部 Score 关联 / 本地评分落库
  ├─ 完整 ─────────────────────────→ evidence_status = COMPLETE
  ├─ 缺失 / 超时 / 重复 / 错绑 ──────→ evidence_status = PARTIAL
  └─ 本地评分器异常 ────────────────→ evidence_status = ERROR
                                      ↓
Quality Gate（独立判决）
  ├─ evidence_status != COMPLETE ───→ INCONCLUSIVE（本地评分器 ERROR 时 ERROR）
  └─ evidence 完整 ────────────────→ PASS / FAIL
```

**Langfuse Score 异步延迟不改变 Run=COMPLETED**；只改变证据状态与 Gate 决策。

### 3.4 Score 完整性：Case × Metric 精确校验

不是只看 `linked_scores == case_count`，而是构造预期矩阵：

```
expected = {(case_id, metric_name, metric_version) for each required metric}
actual   = {(case_id, metric_name, metric_version) from persisted case scores}
```

判定：

| 情况 | 结果 |
|---|---|
| `expected ⊆ actual` 且无重复、无错绑 | 证据完整 |
| 缺少任一项 | INCONCLUSIVE |
| 同一键多条记录 / 外部 score id 重复 / 关联到错误 Case | 数据完整性 ERROR |
| 本地评分器异常 | ERROR |

### 3.5 统一副作用策略

```
EvaluationExecutionPolicy
  evaluation_mode: bool
  disable_memory_write: bool
  disable_cache_read: bool
  disable_cache_write: bool
  disable_session_write: bool
  allowed_effects: frozenset[str]
  cache_policy: "disabled" | "read_only" | "mirror_production"
```

传递路径：

```
AgentExecutionAdapter
  → PlannerContext.execution_policy
  → ExecutionContext.execution_policy
  → Capability 执行边界
  → Memory / Cache / Session / Checkpoint 写入点
```

强制规则：

- 生产模式默认行为不变。
- 评测模式**不能因 Context 缺失自动降级为生产模式**。
- Policy 丢失或不可验证 → Fail Closed，评测 Run 进 ERROR。
- Cache 读取语义由 profile 决定：`router_quality_profile` 默认禁用读写；真实线上体验 profile 可允许读缓存但记录命中。

## 4. 任务分解（按修订顺序）

### P0-1 迁移 024：数据模型与租户完整性

新增 `024_evaluation_integrity.up/down.sql`。

- `evaluation_runs`：
  - 增加 `evidence_status TEXT NOT NULL DEFAULT 'PENDING'`
  - 增加 `UNIQUE (tenant_id, id)`（支持复合外键；`id` 仍是全局主键）
- `evaluation_cases`：
  - 增加 `forensic_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb`
  - 改为复合外键 `(tenant_id, run_id) → evaluation_runs(tenant_id, id)`
- `evaluation_run_metrics` 新建：
  - `id`, `tenant_id`, `run_id`, `name`, `aggregate_value`, `sample_count`
  - `metric_version`, `evaluator_config_version`, `statistics JSONB`, `created_at`
  - CHECK：`sample_count >= 0`，`name <> ''`，`metric_version <> ''`
  - UNIQUE：`(run_id, name, metric_version)`
  - 复合外键 `(tenant_id, run_id)`
- `evaluation_scores`：
  - UNIQUE：`(run_id, case_id, name, metric_version)`
  - `UNIQUE (run_id, langfuse_score_id)`（空串允许，应用侧避免写空）
  - 复合外键 `(tenant_id, run_id)` 与 `(tenant_id, case_id)`
- `evaluation_gate_results`：复合外键 `(tenant_id, run_id)`

`down.sql` 删除新增表/列/约束，保留 023 原数据。

**验收**：迁移 up/down 可重复；现有 023 数据可读；跨租户写入被 DB 拒绝。

### P0-5 ExecutionPolicy 与副作用隔离（提前）

- 在 `agent-runtime` 定义 Policy 结构与 Fail Closed 校验。
- `PlannerContext` / `ExecutionContext` 携带 Policy。
- Capability、Memory、Cache、Session/Checkpoint 写入边界统一检查。
- `AgentExecutionAdapter` 构造显式 Policy，不再只靠 `pool=None` / 空 hooks。
- Graph Planner 与 Deterministic Planner 双路径覆盖。

**验收**：Graph 路径评测模式下零记忆/缓存/session 写入；Policy 缺失时评测失败；生产模式默认行为不变。

### P0-2 服务层：Case Score / Run Metric 分写

- `record_score()` 固定为逐 Case Score。
- 新增 `create_run_metric()` / `list_run_metrics()`；拒绝 NaN / Infinity / 缺失值写 0。
- `link_langfuse_ids()` 返回实际更新行数；重复/错绑视为数据完整性错误。
- `update_evidence_status()` 独立更新证据状态。
- `list_runs()` 返回真实 COUNT。
- 详情类接口统一 tenant 过滤。

**验收**：6 Case → 6 Score + 1 Metric；缺失值不落库；跨租户访问被拒。

### P0-3 Orchestrator：结果真实性闭环

- 删除汇总分数写入第一条 Case 的逻辑。
- 逐 Case 计算并写入 Score；Run Metric 单独写入。
- 服务端生成三层指纹：
  - Run：git_rev、settings 子集、dataset_sha256、policy_hash、parser_version
  - Evaluator：`evaluator_version`、`evaluator_config_version`
  - Case：`forensic_snapshot`（planner/model/capability/tool versions）
- 忽略请求中的 `config_fingerprint`。
- `forensic_snapshot` 采用固定 schema：
  ```json
  {
    "schema_version": "1",
    "captured": true,
    "planner": {"name": "...", "version": "..."},
    "model": {"provider": "...", "model_id": "..."},
    "capabilities": [{"name": "...", "version": "..."}],
    "tools": [],
    "runtime_version": "...",
    "config_hash": "..."
  }
  ```
  区分 `{}`（历史未采集）、`captured=false`（本次明确未采到）、`captured=true`（完整）。
- Run 状态只由 Agent 执行决定；外部 score 轮询超时不把 Run 改成 INCOMPLETE。
- 本地评分器异常 → `evidence_status=ERROR`，Gate=ERROR。
- `safety_status` 来自真实评测器或明确 `NOT_RUN`；不得默认 PASS。
- 写入 Gate 的参数增加 `profile`、`safety_status`、`expected_score_keys`、`actual_score_keys`、`evidence_status`。

**验收**：Router Profile 在 Safety=NOT_RUN 且证据完整时可 PASS；full_agent profile 在 Safety=NOT_RUN 时 INCONCLUSIVE。

### P0-4 Gate：优先级与假通过封堵

`decide()` 新优先级：

1. Run 状态异常 → ERROR；非 COMPLETED → INCOMPLETE。
2. Case 执行不完整 / 失败率超限 → INCOMPLETE。
3. 本地评分器异常 / 证据状态 ERROR → ERROR。
4. 不可比 → INCONCLUSIVE。
5. 样本量 < 5 → INCONCLUSIVE。
6. 当前 Profile 要求 Safety 且 `NOT_RUN` → INCONCLUSIVE；`ERROR` → ERROR；`FAIL` → FAIL。
7. 必需指标缺失 → INCONCLUSIVE。
8. `expected_score_keys` 与 `actual_score_keys` 不一致、重复或错绑 → INCONCLUSIVE / 数据完整性 ERROR。
9. 绝对阈值不满足 → FAIL。
10. Regression（本轮不启用，保留接口）。
11. 全部通过 → PASS。

`paired_regression()` 保持现状，不接 baseline。

**验收**：反向故障注入全部不能意外 PASS（见 §5）。

### P0-6 API 一致性

- `list_runs` 返回真实 total。
- 详情/样本/分数/门禁端点统一 tenant 过滤。
- 修正 `config.py` 注释，明确 `evaluation_enabled=True` 是用户明确打开的部署状态。
- 不改 `POST /evaluations` 同步语义，留 P1。

## 5. 验收总表

### 5.1 正向验收

| 验收项 | 通过标准 |
|---|---|
| 数据模型 | 6 Case → 6 Case Score + 1 Run Metric；无汇总分绑 Case |
| 精确关联 | 每条 Case × 必需 Metric 有且仅有一条有效 Score |
| Profile | Router Profile 在 Safety=NOT_RUN 且证据完整时可 PASS，语义为 Router Quality PASS |
| Run/Gate 分离 | 外部 score 超时：Run=COMPLETED、evidence=PARTIAL、Gate=INCONCLUSIVE |
| 执行隔离 | Graph 路径评测模式零 Memory/Cache/Session 写入；Policy 缺失 Fail Closed |
| 指纹 | 客户端传入的 `config_fingerprint` 被忽略；三层指纹可复现且不含密钥 |
| API | total 真实；详情类接口带 tenant 过滤 |
| 测试 | lint/架构绿；评测相关测试绿；全量红项只保留已登记环境债 |
| 部署 | 只构建一次；GIT_REV/黄金集/策略文件回读一致；E2E PASS 且证据完整 |

### 5.2 反向故障注入（必须全部不能假 PASS）

| 故障场景 | 预期 |
|---|---|
| 外部 Score 全部存在且正确关联 | 满足其他条件时可 PASS |
| 外部 Score 缺一条 | INCONCLUSIVE |
| 外部 Score 重复 | INCONCLUSIVE 或数据完整性 ERROR |
| 外部 Score 关联到错误 Case | 数据完整性 ERROR |
| Safety 未执行（要求 Safety 的 Profile） | INCONCLUSIVE |
| Safety 返回 FAIL | FAIL |
| Safety Evaluator 异常 | ERROR |
| Case 执行异常 | ERROR 或 INCOMPLETE，按异常类型区分 |
| Runtime 丢失 ExecutionPolicy | Fail Closed，评测 ERROR |
| Graph Planner 尝试写 Memory | 写入被拒绝 |
| Case Score 写入失败 | 不允许 PASS |
| Run Metric 写入失败 | 不允许 PASS |
| Tenant A 访问 Tenant B 的 Run | 404 或统一拒绝 |
| NaN / Infinity / 缺失值写 Metric | 写入被拒，不落 0 |

## 6. 风险与控制

| 风险 | 控制 |
|---|---|
| 024 影响现网 023 数据 | 只增表/列/约束；down 只删新增对象；上线前备份 |
| ExecutionPolicy 跨包改动大 | 提前做；默认行为不变；缺失 Fail Closed；双路径测试 |
| 外部 Score 异步导致误判 | 30s 有界轮询；精确 Case×Metric 校验；不足判 INCONCLUSIVE |
| Safety profile 语义被误读 | 页面/文档明确写 `Router Quality PASS`，不称完整 Agent 质量通过 |
| 指纹误含密钥 | 白名单字段 + 规范化 JSON；禁止 secret 类字段进入输入与 metadata_snapshot |
| 范围膨胀 | 本 Plan 明确非目标；新需求登记 issue，不在 P0 范围实现 |

## 7. 建议执行顺序

1. **P0-0 决策冻结**：确认本 Plan §1，并同步 Spec。
2. **P0-1 数据模型 / 迁移 024**。
3. **P0-5 ExecutionPolicy 与 Runtime 副作用隔离**（提前，跨包高风险）。
4. **P0-2 服务层**。
5. **P0-3 Orchestrator + P0-4 Gate**（一起改、一起测）。
6. **P0-6 API 一致性**。
7. 全量测试 + 故障注入。
8. 按 `docs/operations/evaluation-deploy-checklist.md` 只构建分发一次。

## 8. 明确不做

- 前端发起评测、后台任务状态、取消/重试。
- 回归 baseline 接入、`POST /evaluations/compare`、可比性服务化。
- Agent 版本聚合、发布审批联动、灰度/回滚。
- 线上问题转样本、标注平台、周期质量评估。
- 完整 Safety Evaluator 建设。
- 把知识服务/Milvus 现网依赖问题混进本专项。

## 9. 环境验证证据（2026-12-06，虚拟环境取证）

> 本节记录 **P0 代码在隔离虚拟环境的可验证部分**，不是上线证据。
> 环境身份：新 Linux 虚拟容器（4c/8g 配额），**不是控制面 126**；无 kubeconfig、内网 125/126/241/9 全不可达。
> 代码基线：`feat/evaluation-integration-2026-12-04` @ `08e8afd84487d5ffb75fc8c145745e480db7cc96`，工作区干净。

### 9.1 已真实通过（不改业务代码 / 测试断言 / 迁移 SQL）

| 项 | 读数 | 证据 |
|---|---|---|
| 前端门禁 | `lint` / `typecheck` / `check-tokens` / `check-events` / `check-ui-consistency` 全 0 | 仓库用 `pnpm-lock.yaml`；`pnpm install --frozen-lockfile` 装齐 pinia 4.1.0 + vue-router 5.5.1 后，此前 281 个 lint/TS2307 级联错误消失 |
| 后端门禁 | `ruff check .` = 0；`lint_architecture` / `check_tokenizer_equivalence` / `lint_no_local_tokenizer` / `lint_migration_refs` / `lint_graph_state_boundary` 全 0 | 见 §9.4 命令摘要 |
| 全量测试 | `make test` 10 session 全绿：**4385 passed / 34 skipped / 29 deselected / 0 failed** | 此前唯一失败 `test_history_real_checkpointer.py::TestQueryTenantAssertionT21::test_dev_mode_own_prefixed_thread_passes_gate` 在隔离 PG 起后转绿，该文件 21 passed |
| DB 行形状探针 | `ROW_TYPE tuple`、`HAS_KEYS False`、`ROW_LEN 2`；非空库 `LIST_RUN_COUNT 1`、`LIST_RUN_KEYS` 22 字段含 `gate_decision`，exit 0 | 证实 psycopg tuple 行形状真实存在，`_RUN_FIELDS + ("gate_decision",)` 映射必要；空库会跳过 gate_decision 检查，故补插匹配 `default_tenant_id` 的临时 run 复验 |
| 024 隔离库验证 | **28 passed / 0 failed** | schema v24；三对象/9 约束/5 复合外键目标 `(tenant_id,id)`；新唯一键 `(run_id,case_id,name,metric_version)`；`langfuse_score_id` 部分唯一索引空串不参与；023 风格数据可读；重复 identity 与非空重复 score id 被拒；**跨租户 case/score/gate_result/run_metric 四类全部 ForeignKeyViolation 拒绝**；024 down 删新增/保 023 四表/恢复单列外键与原唯一索引/存量可读。临时 `p0verify_` 数据已清理 |
| Langfuse 后端 | 未验证 | 本地 `.env` 无 LANGFUSE 配置（`enabled=False`、key 长度 0），见 §9.3 |

### 9.2 验证方法的自我修正（避免假通过 / 假失败）

1. `gate_decision` 是 `service.list_runs` 派生字段，不是 `evaluation_runs` 物理列 → 改经 service 回读，而非查 `information_schema.columns`。
2. 首轮跨租户 score/run_metric 被唯一键 / CHECK 约束先拦截，掩盖外键行为 → 改用独立 `name` + `metric_version`，让 FK 成为唯一失败点后，才测出真实 ForeignKeyViolation。
3. `LIKE 'p0verify_%'` 的 `%` 被 psycopg 当占位符 → 改用 `starts_with()`。
4. 空库 `LIST_RUN_COUNT 0` 会跳过 `gate_decision` 检查 → 补插匹配租户的临时 run 后复验。

以上均为验证脚本自身缺陷，修复后重新取证；**未改业务代码、测试断言或迁移 SQL**。

### 9.3 未通过 / 未完成项

| 项 | 性质 | 阻断级别 |
|---|---|---|
| `lint_public_mirror.py` = 1（2 违规 + 1 WARN） | 文档携带内网标识未登记：`evaluation-deploy-checklist.md` L27、`plan-evaluation-integration-2026-12-04.md` L356/L405/L413/L415/L484；WARN 是 `docs/adr/0013-semantic-cache-single-track.md` 已脱敏后登记项零命中（设计内，勿删键） | 中（纯文档） |
| 文档 rev 未同步 | spec L4 仍写 `8c37e3b5`/`fffe46fa`，本 Plan L7 基线 `604bc185`；均非当前 HEAD `08e8afd8` | 中（纯文档） |
| `probe_cluster.sh` 集群基线 | 无 kubeconfig，内网 125/126/241/9 全不可达；Pod/EndpointSlice/deployment/知识库依赖健康状态无取证 | **P0 阻断** |
| 构建 / 分发 / rollout | 无授权、无内网通道；rev/Pod/imageID/digest 无证据 | **P0 阻断** |
| 完整 golden E2E | `eval/golden.jsonl` 确认 15 条、`gate_policy.safety.required=False`，但未跑真实 `POST /evaluations`；run_id / experiment_id / score_count / metadata 回读全缺 | **P0 阻断** |
| `probe_langfuse.py` = 1 | 无 Langfuse 配置，SDK 版本 / `scores.get_many(fields="details")` / metadata 回读未验证 | 高 |
| 023 真存量兼容预检 | 仅用构造数据验证迁移防御性；生产存量无重复 / 无跨租户脏数据未证明 | 高 |

**关于 5 个已登记外网超时**：本轮 `make test` 是 0 failed，那 5 个 `skill_live` 超时用例未在当前 HEAD 测试集中触发（`tests/` 与 `applications/` 的 `.py` 中 grep `skill_live|<internal-ip>` 零命中）。既不宣称"仅剩 5 个超时"，也不宣称"全绿无环境债"——34 skipped 是各模块既有 skip 条件。

### 9.4 证据命令摘要

```bash
git rev-parse HEAD                            # 08e8afd84487d5ffb75fc8c145745e480db7cc96
pnpm install --frozen-lockfile                # exit 0；pinia 4.1.0 / vue-router 5.5.1
cd web && npm run lint && npm run typecheck   # 全 exit 0
node web/scripts/check-{tokens,events,ui-consistency}.mjs   # 全 exit 0
uv run --with ruff ruff check .               # All checks passed
uv run python scripts/lint_architecture.py    # exit 0
make test                                     # 10 session 全绿，0 failed
uv run python eval/probes/probe_db_row_factory.py   # 非空库 exit 0，gate_decision 在 22 字段中
uv run python /tmp/p0_verify_024.py            # 28 passed / 0 failed（临时脚本，未入库）
uv run python scripts/lint_public_mirror.py    # exit 1（2 违规 + 1 WARN，见 §9.3）
```

全程未打印密钥；`git status` 干净；隔离容器 `p0-pg` 与临时 `p0verify_` 数据仅为本轮取证，已清理业务数据。

### 9.5 判定

**P1 实施放行 = YES。** 真实环境证据已于 2026-12-07 闭环：

| 项 | 读数 |
|---|---|
| 部署 rev | `c1ccd1881caec835c2e0842243c3a7e880f492c2`，镜像 `sha256:0314d6bef7c284595831ec2c342b016cc2088567b7504d82e62d8ba668d49f61` |
| Pod | `agent-platform-5dc98484c6-x7zmw` Running/Ready |
| 024 真 PG | 隔离库 023 up → 024 up → 跨租户插入被拒 → 024 down → 023 存量可读，全部通过 |
| 现网存量 | 10 runs / 76 cases / 8 scores / 9 gates；重复 Score 键 0、外部 Score ID 重复 0、租户错配 0 |
| 全量测试 | `1274 passed / 34 skipped / 5 failed`，5 项均为 `skill_live_check` 连 `<internal-host>:80` 超时（既有环境债） |
| 完整 golden E2E | `e2e-ed0e6d22`，15 条样本：12 success + 3 skipped（`code_execution` 有副作用能力，Profile 明确排除），12 Score / 12 Trace / 1 Run Metric，`route_accuracy=1.0`，`evidence_status=COMPLETE`，Gate=PASS |
| 门禁 | ruff / 架构 / 前端 lint / typecheck / 三前端门禁全绿 |

剩余环境债（知识库依赖、`<internal-host>`）单独登记，不阻塞 P0 结果可信性。
