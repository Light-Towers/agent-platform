# ADR-0019: Release Assurance V1 身份模型——以 Evaluation Run 为评测事实权威

- Status: **Accepted**（2026-12-18 用户批准，Agent Release Assurance V1 冻结决策）
- Date: 2026-12-17
- Accepted: 2026-12-18
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v5.1）、ADR-0020/0021/0022、P1/P2/P3 Spec
- v5 重写：**删除 Attempt 实体**（V1 一个正式 Run 与评测事实一对一，Run 已承载 Dataset/Evaluator/Policy/Config/Case 集合）；保留 Candidate 逻辑视图（不建表）；跨环境各自独立 Gate/Approval/Release（无 Promotion 状态管理）。

## Context

V4.x 引入 Attempt 作为"评测归集单元"，但 V1 已收缩为单一正式 Run、不分片、不聚合、不设当前 Run 指针。代码事实：migrations 中**不存在** `attempts` / `attempt_runs` 表；`evaluation_runs`（023/024/025）已含 `dataset_version`、`dataset_sha256`、`case_count`、`case_order_hash`、`evaluator_version`、`policy_version/policy_hash`、`config_fingerprint`、`metadata_snapshot`，`evaluation_cases` 含 `dataset_item_id`、`case_status`、`attempt`、`forensic_snapshot`。Attempt 在 V1 是多余实体。

## Decision

### V1 身份层

| 对象 | 定义 | 是否落库 |
|---|---|---|
| Candidate | `GitRev + ImageDigest + ConfigVersion + Profile` 的**产品聚合视图**；环境不属身份 | 否（服务端规范化身份 + 只读投影） |
| **Evaluation Run** | 唯一正式评测身份；承载 Dataset / Evaluator / Policy / Config Snapshot / Case 集合 | 是（现有 `evaluation_runs`） |
| Gate | 绑定 `candidate_run_id` / `baseline_run_id` / 环境身份，给质量判决 | 是（现有 `release_gates`） |
| Approval | 单 Admin 审批事实，绑定 Gate + Evidence Hash | 是（现有 `quality_approvals`） |
| Release | 某环境的一次授权发布实例 | 是（现有 `releases`） |
| Deployment | 部署执行事实 | 是（现有 `release_deployments`） |

**Attempt 删除**：不新增 `attempts` / `attempt_runs` 表，不定义 attempt_id，不设当前 Run 指针。Gate 引用 Run 的身份维度是现有 `candidate_run_id` / `baseline_run_id`（`release_gate_router.py:76-77`）。

### Run 与证据规则

1. 一次评测 = 一个 Run；重试产生**新 Run**，旧 Run 证据保留，不被覆盖。
2. Gate 创建时**静态绑定**正式 Run；已审批/已终态的 Gate 不得原地改变 Run 绑定、判决与证据身份（**已实现**：`create_release_gate()` upsert 带 `WHERE decision='PENDING'`、`decide_release_gate()` 条件更新、039 DB 触发器兜底）。
3. 同一 Candidate 两次独立评测 = 两个 Run，各自可建 Gate；Gate 的 release_id 幂等冲突（409）保持现有语义。
4. Artifact 变化 / Profile 变化 → 新 Candidate；环境变化 → 新 Candidate 的同制品另一次发布（新 release_id + 新 Gate + 新 Approval），**Candidate 不变**。
5. ConfigVersion 三类语义保留为概念（制品配置 / 行为配置 / 环境部署配置），但 V1 只把"制品身份"写入 Candidate，"行为配置"写入 Run 的 `metadata_snapshot` 并计算 hash，不建注册中心。

行为配置（prompt/model/RAG/skill/tool）变化在 V1 表现为**新 Run**：配置差异进入 Run 的 `config_fingerprint` / `metadata_snapshot` 快照；Gate 引用具体 Run，因此不会沿用旧 Run 的 PASS。

### 跨环境

环境是发布目标，不是 Candidate 身份。staging 与 production 各有独立 Gate / Approval / Release / Deployment；同一 Candidate/Artifact 可被多环境引用。**V1 不做 Promotion 完成管理**：不引入 source/target_environment、source/target_release_id 等关联字段，不用 `kind='PROMOTE'` 承载额外状态（枚举已存在但 V1 不启用该路径）。是否提升由外部决策，平台只记录各环境独立事实。

## Alternatives

- **引入 Attempt 实体**：拒绝（V1 Run 已完整承载评测事实，Attempt 只增加身份与关联成本）。
- **多 Run 分片/聚合判决**：延期（需 P2 判决契约支持，属后续独立 ADR）。
- **Promotion 状态机 / PROMOTE 复用**：拒绝（现有 `release_deployments` 无 source/target 字段，无完整 Promotion API；枚举存在 ≠ 能力具备）。
- **把 Environment 放入 Candidate 身份**：拒绝（同制品跨环境会被理解为两个候选，证据关系割裂）。

## Consequences

- 前端/工作台以 Run 展示"一次评测"，不展示 Attempt 概念。
- Candidate ID 只需稳定身份字段与唯一约束，不预先冻结复杂 hash 算法。
- Gate 终态不可变绑定与 Run 身份/快照冻结已由服务层 + 039 DB 触发器实现（CFG-2 已落地）。

## Implementation Mapping

- 现有：`023_evaluation.up.sql` / `024` / `025`（Run 字段）、`release_gate_service.py:143-158,216-245`（指纹与 Gate 幂等）、`release_gate_router.py:54-80`（从 Run 回填 candidate 字段）、`release_service.py:197-294`（create_release）。
- 不新增：Attempt / Promotion 表与 API。

## Verification

- 同 Candidate 两次评测产生两个 Run，旧 Run 证据保留。
- 重试产生新 Run，Gate 已绑定的 Run 不被替换；已审批 Gate 的原地 evaluate 被拒。
- Profile / Artifact 变化 → 新 Candidate；环境变化 → 同 Candidate 下新 release_id + 新 Gate。
- 跨环境仅存在独立 Gate/Approval/Release/Deployment，无 Promotion 关联字段。

## Related Documents

- Plan v5 §2/§4；ADR-0020（单 Admin 审批）、ADR-0021（Coverage 从 Run/Case 复核）、ADR-0022（发布资格）。
