# ADR-0021: Agent Release 证据可信等级与 Dataset Coverage 权威来源

- Status: **Proposed**（未批准；属于 v4.2 决策）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.2）、ADR-0019/0020/0022、ADR-0018（评测基础设施）、P1/P2 Spec

## Context

产品需要证明"这次发布有可信证据"。但"制品身份明确"、"部署信息与服务端登记一致"、"制品来自可信 CI/CD 构建"是三种不同强度的可信度。同时 Full/Sample 评测范围必须有一个权威来源，不能由 Dataset Version 和 Gate 各维护一份。

## Problem

- 早期审查误判"平台完全没有可信来源校验"：实际 `release_gate_service.py:165-196` 的 `deployment_provenance()` 已按 `trusted_deployment_registry` 校验 deployment_id / image_digest / service_config_version / environment，UNVERIFIED 会把判决降为 INCONCLUSIVE（560-564）。
- 但平台不验证 Git Commit 是否由可信 CI 构建、镜像签名、源码→构建→摘要的可验证关联。
- Branch：candidate 身份字段从 Candidate Run 读（`release_gate_router.py:71-75`），environment/deployment_id/config_version 来自请求参数；不能把"身份完整"夸大为"来源可信"。
- Full/Sample 等级若双写，会出现 Dataset Version 说 FULL、Gate 证据说 SAMPLE 的冲突；仅写 `coverage_grade=FULL` 不能证明真的跑完整集。

## Decision

### 可信三等级

| 等级 | 定义 | 当前状态 |
|---|---|---|
| Artifact Identified | Git Rev / 镜像摘要 / 配置版本身份完整 | 已有（Candidate Run 回填） |
| Deployment Registered | 部署信息与服务端可信部署注册表一致 | 已有（`deployment_provenance`） |
| Artifact Attested | 来自可信 CI/CD 构建，构建来源/签名/摘要有可验证关联 | 未实现；外部 CI/CD 集成能力，当前不承诺 |

`Release Eligible` 使用 `Artifact Identity Complete`，不写 `Artifact Trusted`；Attestation 未接入前不得宣称 Artifact Attested（见 ADR-0022）。

### BehaviorManifest 边界（回应 ADR-0019 未覆盖部分）

归 **BehaviorManifest**（非 ArtifactIdentity）：Prompt Version、Model / Parameters、RAG 配置 / 知识库快照、Skill Version、Tool 配置及权限。

不变量：**BehaviorManifest 不完整（PARTIAL / UNVERIFIABLE）时，可以执行探索性评测，但不能把结果当作完整行为身份下的正式发布证据。** 必须记录实际生效值（非期望值），密钥不参与 hash，不可观测配置显式标记；`manifest_status ∈ COMPLETE / PARTIAL / UNVERIFIABLE`。当前 `_SETTINGS_WHITELIST`（`orchestrator.py:53-62`）仅 7 项，不是完整行为身份。

### Dataset Coverage 权威来源

**Dataset Version 是 Full/Sample 与数据范围的唯一权威来源；Gate 只引用不可变 Dataset Manifest 快照，不自行定义等级。** Manifest 最小字段：

```json
{
  "dataset_version": "golden.v2",
  "dataset_manifest_hash": "sha256:...",
  "coverage_grade": "FULL",
  "expected_case_count": 1200,
  "executed_case_count": 1200,
  "missing_case_count": 0,
  "skipped_case_count": 0
}
```

关键不是标签，而是能验证：应执行哪些 Case、实际执行哪些、有无遗漏/跳过、结果是否对应 Manifest。仅写 FULL 不能证明跑完整集。

### 事实修正声明

本 ADR 替代早期审查中"Gate 制品字段全部来自请求体、平台无部署来源校验"的错误表述；以本 ADR 的代码基线为准。

## Alternatives

- **把 Artifact Attested 当作当前能力**：拒绝，现有仅覆盖部署登记，不包含供应链证明。
- **Gate 与 Dataset Version 各存一份 coverage_grade**：拒绝，双权威会冲突。
- **manifest_status=PARTIAL 也允许正式 PASS**：拒绝，会把不可观测配置当成已验证行为。
- **简单扩大 `_SETTINGS_WHITELIST` 充当 BehaviorManifest**：拒绝，白名单是服务端指纹口径，无法覆盖 prompt/skill/tool/knowledge。

## Consequences

- D1 实现 Manifest 契约/hash/Full-Sample 判定/实际执行 Case 集合核验；D2 才实现 Git-backed Dataset Version 与历史恢复（依赖顺序见 Plan v4.2 §7）。
- 在 D2 验收前，不得宣称历史 Full Dataset 证据具备完整可复现性；只能承诺当前版本完整评测。
- 后续接 CI/CD Attestation 时新增独立证据类型，不改现有 required_evidence_types（P2 冻结区）。

## Implementation Mapping

- `release_gate_service.py:165-196,199-205,560-564`（部署来源校验、必需证据、判决降级）。
- `release_gate_router.py:54-80`（candidate 字段来源）。
- `orchestrator.py:53-62,118-128,142-158`（settings 白名单、snapshot、fingerprints）。
- 新：Dataset Manifest 契约与 BehaviorManifest 快照（D1/D2）。

## Verification

- deployment_id 不在可信注册表 / 摘要或配置或环境不匹配 → provenance=UNVERIFIED，判决降为 INCONCLUSIVE。
- Manifest hash 与 Case 集合核验：缺 Case / 跳过 Case / 数量不符时 coverage invalid，Sample Run 不可进入正式 Release。
- BehaviorManifest PARTIAL/UNVERIFIABLE 的 Attempt 不能作为正式 Gate 证据；密钥不出现在快照或 hash 输入。
- 历史 V1/V1 恢复比较在 D2 后可用；D1 阶段不宣称历史可复现。

## Related Documents

- Plan v4.2 §3/§4；ADR-0018（Langfuse 基础设施）、ADR-0022（发布资格边界）。
