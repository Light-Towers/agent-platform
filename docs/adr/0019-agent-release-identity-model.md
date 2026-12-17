# ADR-0019: Agent Release 身份模型——Candidate / Attempt / Gate / Release / Promotion

- Status: **Proposed**（未批准；属于 `feat/agent-release-assurance-2026-12-17` v4.5 决策，批准前不得按 Accepted 引用）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.5）、ADR-0020/0021/0022、P2/P3 Spec
- v4.3 修订：拆分三类 ConfigVersion；明确跨环境新 Gate 的证据复用边界；定义 Attempt ID / Run 关系 / 重试与重建规则。
- v4.4 修订：跨环境行为一致性拆为"部署前声明式预检"与"部署后实际观测"两阶段；明确 Attempt 的 Run 引用、重试、分片与判决关系。
- v4.5 收缩：Attempt V1 限定**单一正式 Run**（对齐 P2 单 `candidate_run_id` 契约），多 Run 分片/聚合判决延期到独立 ADR；Gate 创建时冻结 Run 选择；Merkle Root 降为可选优化（规范化 Case ID 集合 hash 即可）。

## Context

产品需要一个"发布候选"对象把评测、门禁、审批、发布串成一次决策。但后端已有四个独立实体（Evaluation Run、Release Gate、Approval、Release）及其冻结的状态机与幂等键。必须明确：产品层聚合身份与领域层证据身份如何映射，哪些字段变化产生新候选，哪些只产生新验证尝试。

## Problem

- 同一制品在 staging 与 production 发布时，若把 Environment 放进 Candidate 身份，会被误判为两个不同候选，历史评测证据难以复用。
- Gate 的 `candidate_fingerprint` 实际包含 `environment`（`release_gate_service.py:143-158`），同一 `release_id` 换环境会触发 409，但产品文档未写"跨环境必须新 release_id"。
- Attempt / Run / Candidate 的创建人不能互相代理（详见 ADR-0020）。

## Decision

### 身份定义

| 对象 | 身份 | 性质 |
|---|---|---|
| ArtifactIdentity | `GitRev + ImageDigest + ArtifactConfigVersion` | 不可变制品身份；`ArtifactConfigVersion` = 镜像内构建/制品配置版本 |
| Release Candidate | `ArtifactIdentity + Profile` | 产品层候选版本身份；**不含 Environment、不含评测结果、不含 BehaviorIdentity** |
| Attempt | 独立 `attempt_id`；归集 `Run[] + Baseline + DatasetVersion + BehaviorManifest + Evaluator + Policy` | 对该候选的一次具体验证；见下方"Attempt 身份与生命周期" |
| Gate fingerprint | 服务端 `_candidate_fingerprint()` 结果 | 某次环境下的**验证证据身份**，含 environment/deployment_id/config/policy 等 |
| Release Decision | `Gate + Approval + Release` | 基于某次验证的发布决策 |
| Promotion | `environment + candidate_id + release_id + approval_id + promoted_at + previous_release_id` | 环境指向关系记录，不是新候选 |

### 变化规则（不变式）

1. Artifact 变化 / Profile 变化 → 新 Candidate。
2. Prompt Version / Model / Parameters / RAG 配置或知识库快照 / Skill Version / Tool 配置及权限 / Dataset Version / Baseline / Policy 变化 → **新 Attempt**（原 Candidate 下），禁止沿用旧 PASS。
3. Environment 变化 → **不改变 Candidate**；跨环境发布按规则 4 建新 Gate/Release。
4. **同一 Candidate、同一环境、同一证据身份** → 幂等复用原 Gate；**同一 Candidate、不同环境** → 新 `release_id` + 新 Gate + 新 Approval；**Candidate 制品或评测证据变化** → 新证据身份，不得复用旧 Gate；**不同环境部署配置变化** → 重新验证环境相关证据。
5. Candidate 身份不含 Environment，但环境差异可能改变实际行为：只有制品、行为配置、评测范围及目标环境策略满足复用条件时才能复用原证据，否则新环境重新评测形成新 Attempt。

### 三类 ConfigVersion 拆分（v4.3）

| 配置类型 | 归属 | 变化影响 |
|---|---|---|
| 镜像内构建配置 / 制品配置版本（`ArtifactConfigVersion`） | ArtifactIdentity | 新 Candidate |
| Prompt / Model / Parameters / RAG / Skill / Tool 等行为配置版本 | BehaviorManifest | 新 Attempt |
| 目标环境部署配置（`service_config_version`，参与 `deployment_provenance()`） | Deployment Evidence | 新环境证据验证，不改 Candidate/Attempt 身份 |

代码事实：Gate 请求体 `service_config_version`（`release_gate_router.py:82`）是**部署环境服务配置**，不是制品配置；不得与 ArtifactIdentity 的配置版本混为一谈。若 Prompt/Skill 已打包进 Docker Image，其变化已反映在 ImageDigest 中，不再单独构成身份冲突——以 ImageDigest 为准，BehaviorManifest 记录实际生效值用于行为归因。

### 跨环境新 Gate 与证据复用（v4.3）

- 新环境**必须**创建新 Release、Gate、Approval；Candidate 可保持不变。
- 原 Attempt 的**行为评测证据在满足复用条件时可被新 Gate 引用**（不是必须重跑全部评测）。
- **环境相关的 Deployment Evidence 必须针对新环境重新核验**，不得继承旧环境结论。
- 若目标环境运行配置影响 Agent 实际行为（不同模型服务/知识库/权限工具/策略），必须新建 Attempt，不能仅复用旧评测结果。

```text
Candidate A
  ├── Attempt 1
  │    └── staging Gate → Release（staging 环境证据）
  └── production Gate → Release
       ├── 可引用 Attempt 1 的行为评测证据（满足复用条件时）
       └── 必须有 production 环境证据（不可继承 staging）
```

### 跨环境行为一致性：两阶段分离（v4.4，闭合 P0-C）

v4.3 把"目标环境影响行为则新建 Attempt"与"BehaviorManifest 记录实际生效值"混在同一个时点，形成循环：未部署无法取得实际生效值，而部署又需要先决定能否复用 Attempt。v4.4 拆成两阶段：

**阶段一：部署前声明式预检（Decision Time）**

- 比较目标环境的**声明式配置快照**与已评测 Attempt 的 `BehaviorContract`：模型服务标识、知识库快照版本、Skill 版本、Tool 权限清单、关键运行参数。
- 声明式配置必须来自**可信配置源 / 服务端注册表**，不接受客户端自报值。
- 声明式不一致 → 直接新建 Attempt，不复用旧行为评测证据。
- 声明式一致 → 可复用旧 Attempt 的行为评测证据，进入新 Gate/Approval/Release。

**阶段二：部署后实际观测（Observation Time）**

- 实际部署后采集**实际生效值**：模型回退、实际知识库版本、实际 Skill/Tool 版本、关键参数。
- `TargetDeclaredBehavior == TargetObservedBehavior` 才允许 Promotion 完成。
- 不一致 → 阻断 Promotion 完成、目标环境标记"行为身份不一致"、必要时新建 Attempt 重评；**不允许沿用旧环境 PASS 作为目标环境行为一致的证明**。

```text
staging 已评测
  ↓ production 声明式配置预检（可信源）
  ↓ 复用旧 Attempt 或新建 Attempt
  ↓ 新 Gate / Approval / Release → Authorize
  ↓ 目标环境部署
  ↓ 实际行为配置观测
  ↓ 一致性校验
  ↓ Promotion 完成 / 阻断 + 新 Attempt
```

关键规则：**部署前用声明值判断是否可复用；部署后用观测值验证复用假设是否成立**。不要求部署前取得尚不存在的运行时事实。BehaviorManifest 的 PRESENT/NOT_APPLICABLE/UNKNOWN 三态见 ADR-0021；声明式快照与实际观测都按该三态记录。

**两种部署事实必须分离（v4.5）**：Release `DEPLOYED` 只表示"部署系统确认部署动作成功"（现有 `record_deployment_result()` 成功即置 `DEPLOYED`，`release_service.py:608-618`）；**Promotion Completed** 是独立的环境流转事实，表示"目标环境实际行为与已批准行为身份一致"。观测不一致时 Promotion 不完成、留独立"行为身份不一致"事件，但**不改 Release 的 DEPLOYED 状态**、不自动回滚（属部署策略）。Promotion 记录**复用现有 `release_deployments.kind='PROMOTE'`**（031 migration:62），不新建重复状态机。

### Attempt 身份与生命周期（v4.3，v4.5 收缩为单一正式 Run）

**定义**：一次具有确定输入配置与验证范围的评测尝试，是 Run / Baseline / Dataset / BehaviorManifest / Evaluator / Policy 等证据的逻辑归集单元。**Attempt 不需要复杂状态机**，它是证据归集身份，不是执行编排器。

- `attempt_id` 是独立逻辑身份（规范化算法与版本在 D0.2 定稿，先明确稳定身份字段与唯一约束，不预先冻结复杂 hash 算法）。
- Candidate Run / Baseline Run / Compare Result 是 Attempt 归集的**证据**，不是三个独立 Attempt。
- 改变 Dataset / Baseline / Policy / BehaviorManifest 等关键输入 → 新 Attempt；同一组关键输入重复执行（重试）→ 原 Attempt 下的新 Run。
- 失败重跑保留原 Run 证据；**Gate 创建时冻结 Run 选择**，不设可变的 `attempt_run_current`（见下方 V1 规则）。

**V1 单一正式 Run 规则（v4.5，闭合"多 Run 与 P2 单 Run 契约冲突"P0）**：

代码事实：P2 Gate 当前只绑定单个 `candidate_run_id` / `baseline_run_id`（`release_gate_router.py:76-77`），P3 Coverage 必须验证与 Gate 判决**同一评测范围**。v4.4 的"多有效 Run 并集"会让 Gate 判决对象（单 Run）与 Coverage 对象（多 Run 并集）不一致，属真实冲突。因此收缩：

1. **当前版本：一个 Attempt 只有一个用于正式 Gate 判决的 Candidate Run**（单一完整评测）；整体 Attempt 不引入分片执行与聚合判决。
2. Gate 创建时**显式选定并冻结**正式 Run（与 Baseline Run）；证据绑定后不随后续重试改变。
3. 重试产生新 Run（`run_type=RETRY`），原 Run 保留；重试**不能**自动替换 Gate 已绑定 Run——更换正式 Run 必须走新 Attempt / 新 Gate 决策链。
4. 禁止 `ORDER BY created_at DESC LIMIT 1` 自动选 Run；Run 由 Gate 显式引用。
5. **分片 / 多 Run 聚合判决延期**：确需分片时另立 ADR，定义 `Shard Runs → Aggregate Evaluation Result → P2 Gate` 契约并处理 P2 兼容性；不由 P3 自行拼接多个 Run 后声称 Gate 判决覆盖整个集合。
6. Attempt 与 Run 的关联用轻量 `attempt_runs`（`attempt_id/run_id/run_type/execution_status`）表达即可；**当前不建 `attempt_run_current` 可变引用表**（无可变选择状态，Gate 固化绑定）。

### 边界澄清

- ArtifactIdentity 只覆盖"应用代码 + 容器镜像 + 制品配置版本"；Prompt / Skill / Model / RAG / Tool 归属 BehaviorManifest（见 ADR-0021）；环境部署配置归属 Deployment Evidence。
- Candidate 是**产品聚合视图**，不新建"候选表"；Gate fingerprint 与 Release 仍是领域实体字段，三个 ID 不合并。
- Candidate 是产品身份，不是某次评测记录；Gate 是环境相关的决策证据，不是 Candidate 本身。

## Alternatives

- **把 Environment 放入 Candidate 身份**：拒绝。staging 提升到 production 会变成"新候选"，用户无法理解是同一版本提升还是新版本发布，证据关系被割裂。
- **跨环境复用 release_id**：拒绝。`_candidate_fingerprint` 含 environment 会触发 409（`release_id 已绑定另一份候选指纹；请新建 release_id`），且与 Release 幂等键 `(tenant, release_id, environment)` 语义冲突。
- **合并 Candidate/Gate/Release 为一张新表**：拒绝。破坏 P0～P3 冻结领域模型。

## Consequences

- 前端需要稳定 Candidate / Attempt 身份（先明确身份字段与唯一约束，不预先冻结复杂 hash 算法）；本 ADR 只定规则。
- 编排层 `promote_to_environment()` 必须为新环境生成新 `release_id`，Candidate 不变；Promotion 记录复用 `release_deployments.kind='PROMOTE'`，不新建状态机。
- 所有跨环境规则必须写进测试（见 Verification）。

## Implementation Mapping

- `applications/agent_server/api/release_gate_service.py`：`_candidate_fingerprint()`、Gate 幂等键与 409 冲突检查（216-222）。
- `applications/agent_server/api/release_service.py`：`create_release()`（跨环境新 release_id）。
- `applications/agent_server/api/release_router.py`：可能的只读 Candidate 聚合入口（D0.2）。
- 前端：`QualityWorkbench.vue` / 新候选详情页（D0），Candidate ID 作为查询标识。

## Verification

- 同 Candidate 同环境重复 evaluate → 复用原 Gate，无新记录。
- 同 Candidate 换 environment → 返回 409 若复用 release_id；编排层生成新 release_id 后成功建 Gate/Release。
- Profile 变化 → 新 Candidate；Prompt/Skill/Model 变化 → 同 Candidate 新 Attempt；`service_config_version` 变化 → 环境证据重新核验，不改 Candidate/Attempt。
- 同 Candidate 跨环境：新 Gate 可引用 Attempt 1 行为证据；production 环境证据独立存在且不可继承 staging；目标环境影响行为时新建 Attempt。
- 同关键输入重复执行 → 原 Attempt 下新 Run，原 Run 证据保留；改 Dataset/Baseline/Policy/BehaviorManifest → 新 Attempt。
- **V1 单一正式 Run**：Gate 创建时冻结 Candidate/Baseline Run；重试不替换已绑定 Run；更换正式 Run → 新 Attempt/新 Gate；无 `attempt_run_current` 可变引用、无多 Run 并集判决。
- 跨环境：生产未部署时以声明式快照预检（可信源）决定复用/新 Attempt；部署后观测值与声明不一致 → 阻断 Promotion 完成，旧 PASS 不得作为行为一致证明；Release 仍为 DEPLOYED，PROMOTE 记录为未完成/不一致事件。
- Candidate / Attempt 身份字段与唯一约束冻结后同输入稳定、跨租户隔离；不宣称复杂 hash 算法已冻结。

## Related Documents

- Plan v4.5 §2/§4；ADR-0020（审批独立性）、ADR-0021（证据与数据覆盖）、ADR-0022（发布资格边界）。
