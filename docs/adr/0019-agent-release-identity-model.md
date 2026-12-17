# ADR-0019: Agent Release 身份模型——Candidate / Attempt / Gate / Release / Promotion

- Status: **Proposed**（未批准；属于 `feat/agent-release-assurance-2026-12-17` v4.2 决策，批准前不得按 Accepted 引用）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.2）、ADR-0020/0021/0022、P2/P3 Spec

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
| ArtifactIdentity | `GitRev + ImageDigest + ConfigVersion` | 不可变制品身份 |
| Release Candidate | `ArtifactIdentity + Profile` | 产品层候选版本身份；**不含 Environment、不含评测结果、不含 BehaviorIdentity** |
| Attempt | `Run + Baseline + DatasetVersion + BehaviorManifest + Evaluator + Policy` | 对该候选的一次具体验证；含行为配置，不含 Environment 作为身份（环境依赖作为验证记录） |
| Gate fingerprint | 服务端 `_candidate_fingerprint()` 结果 | 某次环境下的**验证证据身份**，含 environment/deployment_id/config/policy 等 |
| Release Decision | `Gate + Approval + Release` | 基于某次验证的发布决策 |
| Promotion | `environment + candidate_id + release_id + approval_id + promoted_at + previous_release_id` | 环境指向关系记录，不是新候选 |

### 变化规则（不变式）

1. Artifact 变化 / Profile 变化 → 新 Candidate。
2. Prompt Version / Model / Parameters / RAG 配置或知识库快照 / Skill Version / Tool 配置及权限 / Dataset Version / Baseline / Policy 变化 → **新 Attempt**（原 Candidate 下），禁止沿用旧 PASS。
3. Environment 变化 → **不改变 Candidate**；跨环境发布按规则 4 建新 Gate/Release。
4. **同一 Candidate、同一环境、同一证据身份** → 幂等复用原 Gate；**同一 Candidate、不同环境** → 新 `release_id` + 新 Gate + 新 Approval；**Candidate 制品或评测证据变化** → 新证据身份，不得复用旧 Gate；**不同环境部署配置变化** → 重新验证环境相关证据。
5. Candidate 身份不含 Environment，但环境差异可能改变实际行为：只有制品、行为配置、评测范围及目标环境策略满足复用条件时才能复用原证据，否则新环境重新评测形成新 Attempt。

### 边界澄清

- ArtifactIdentity 只覆盖"应用代码 + 容器镜像 + 配置版本"这类制品身份；Prompt / Skill / Model / RAG / Tool 归属 BehaviorManifest（见 ADR-0021）。
- Candidate 是**产品聚合视图**，不新建"候选表"；Gate fingerprint 与 Release 仍是领域实体字段，三个 ID 不合并。

## Alternatives

- **把 Environment 放入 Candidate 身份**：拒绝。staging 提升到 production 会变成"新候选"，用户无法理解是同一版本提升还是新版本发布，证据关系被割裂。
- **跨环境复用 release_id**：拒绝。`_candidate_fingerprint` 含 environment 会触发 409（`release_id 已绑定另一份候选指纹；请新建 release_id`），且与 Release 幂等键 `(tenant, release_id, environment)` 语义冲突。
- **合并 Candidate/Gate/Release 为一张新表**：拒绝。破坏 P0～P3 冻结领域模型。

## Consequences

- 前端需要一个 Candidate ID 规范化算法（服务端计算、版本化 hash）；本 ADR 只定规则，不定算法值。
- 编排层 `promote_to_environment()` 必须为新环境生成新 `release_id`，Candidate 不变。
- 所有跨环境规则必须写进测试（见 Verification）。

## Implementation Mapping

- `applications/agent_server/api/release_gate_service.py`：`_candidate_fingerprint()`、Gate 幂等键与 409 冲突检查（216-222）。
- `applications/agent_server/api/release_service.py`：`create_release()`（跨环境新 release_id）。
- `applications/agent_server/api/release_router.py`：可能的只读 Candidate 聚合入口（D0.2）。
- 前端：`QualityWorkbench.vue` / 新候选详情页（D0），Candidate ID 作为查询标识。

## Verification

- 同 Candidate 同环境重复 evaluate → 复用原 Gate，无新记录。
- 同 Candidate 换 environment → 返回 409 若复用 release_id；编排层生成新 release_id 后成功建 Gate/Release。
- Profile 变化 → 新 Candidate；Prompt/Skill/Model 变化 → 同 Candidate 新 Attempt。
- Candidate ID 算法与 hash 版本冻结后，同输入稳定、跨租户隔离。

## Related Documents

- Plan v4.2 §2/§4；ADR-0020（审批独立性）、ADR-0021（证据与数据覆盖）、ADR-0022（发布资格边界）。
