# ADR-0021: Agent Release 证据可信等级与 Dataset Coverage 权威来源

- Status: **Proposed**（未批准；属于 v4.5 决策）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.5）、ADR-0019/0020/0022、ADR-0018（评测基础设施）、P1/P2 Spec
- v4.3 修订：Manifest 字段 PRESENT/NOT_APPLICABLE/UNKNOWN 三态；Dataset Case 集合级核验；Dataset Version ↔ Manifest Hash 不可变绑定。
- v4.4 修订：补 Attempt → Manifest → Case Set → P3 Eligibility 的权威数据流（闭合 P0-B）；区分部署前声明式配置与部署后实际观测的行为取值（配合 ADR-0019）。
- v4.5 收缩：Coverage 当前版本复核在 D1 完成（不等 D2 历史恢复）；Merkle Root 降为可选优化（规范化 Case ID 集合 hash 即可）；实际行为观测的采集链在 D1 定义数据契约、D3 实现，D0.5 不建观测平台。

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

不变量：**BehaviorManifest 不完整（PARTIAL / UNVERIFIABLE）时，可以执行探索性评测，但不能把结果当作完整行为身份下的正式发布证据。** `manifest_status ∈ COMPLETE / PARTIAL / UNVERIFIABLE`。当前 `_SETTINGS_WHITELIST`（`orchestrator.py:53-62`）仅 7 项，不是完整行为身份。

**字段级三态（v4.3）**——避免无 RAG/Skill 的 Agent 被迫填字段导致 Manifest 误判 PARTIAL：

| 字段状态 | 含义 | 对完整性影响 |
|---|---|---|
| PRESENT | 实际生效值可观测 | 完整 |
| NOT_APPLICABLE | 明确不适用，且有可验证依据（如 Agent 未启用 RAG） | 完整 |
| UNKNOWN | 应当存在但无法确认 | 不完整 → PARTIAL/UNVERIFIABLE |

必须采集**实际生效值**而非配置中心期望值（例：配置要求模型 A，运行时因回退实际用 B，正式证据记录 B）；密钥不参与 hash 也不进快照。

**声明式值与实际观测值分离（v4.4，配合 ADR-0019 闭合 P0-C）**：行为配置有两个合法但不同时点的取值，不得混用——① **部署前声明式快照**（可信配置源/服务端注册表，用于跨环境复用预检，回答"目标是否声明了与已评测相同的行为"）；② **部署后实际观测值**（运行时采集，用于验证复用假设是否成立）。BehaviorManifest 的正式证据记录的是**评测/运行时实际生效值**；声明式快照单独存为 `BehaviorContract` 供预检。两者都用 PRESENT/NOT_APPLICABLE/UNKNOWN 三态；声明与观测不一致时不复用旧 PASS（处置见 ADR-0019）。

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
  "skipped_case_count": 0,
  "expected_case_ids_hash": "sha256:...",
  "executed_case_ids_hash": "sha256:...",
  "missing_case_ids_hash": "sha256:..."
}
```

关键不是标签，而是能验证：应执行哪些 Case、实际执行哪些、有无遗漏/跳过、结果是否对应 Manifest。仅写 FULL、或仅比较数量都不能证明跑完整集（Expected `A B C D` vs Executed `A B C E` 数量相等却漏了 D）。

**集合级核验（v4.3，v4.5 降 Merkle）**：保存可验证的 Case ID 集合及其规范化 hash；判定条件至少为 `Expected Case Set == Executed Case Set`、`Missing Case Set == Empty`、`Skipped Case Set == Empty`、`All required execution results complete`；重复执行的 Case 不得计入有效覆盖数量。v4.4 曾写"Merkle Root"，v4.5 降级：当前只需证明集合相等，`canonical_hash(sorted(expected_case_ids)) == canonical_hash(sorted(executed_case_ids))` 已足够；Merkle Tree 只在确有局部证明/增量校验需求时作为可选优化引入（另立决策），不进入 D0.5/D1 必需实现。

**不可变绑定（v4.3）**：`Dataset Version → Immutable Manifest → Manifest Hash → Case Set`。同一 Dataset Version 不能重新绑定到另一个 Manifest Hash；内容变更必须创建新 Dataset Version。`golden.v2` 这类名称本身不保证不可变，必须由 hash + 版本 registry 约束（D2）。

### Coverage 权威数据流：Attempt → Manifest → Case Set → P3 Eligibility（v4.4，闭合 P0-B）

v4.3 只写了"Gate 引用 Manifest Hash"，没有说明 P3 Eligibility 如何取得并独立复核 Coverage，导致 `Dataset Coverage Valid` 不可判定。v4.4 明确完整数据流：

```text
Attempt (attempt_id + dataset_version_id)
   │
   ├─→ Dataset Version Registry
   │      = manifest_hash + expected_case_set (不可变)
   │
   ├─→ Attempt Execution Records
   │      = executed_case_set + result_status（绑定 manifest_hash）
   │
   └─→ Gate (判决时绑定的 attempt_run_current + manifest_hash 锚点)
          │
          ↓ P3 Eligibility 独立复核（不信任前端传入的 coverage 结果）
     校验 manifest_hash == Registry 中该版本 hash
     校验 expected_set == executed_set
     校验 missing_set == ∅、skipped_set == ∅
     校验所有必需 result_status = complete
          ↓
      Coverage Valid / Invalid（可追溯校验结果）
```

硬约束：

1. **Gate 必须能定位到唯一 Attempt**（或通过不可变证据记录建立确定性等价关联）；定位不到 → Coverage Invalid，fail-closed。
2. **Attempt 执行结果必须绑定 `manifest_hash`**；未绑定或 hash 不匹配 → Invalid。
3. **Eligibility 必须重新读取权威 Manifest 与执行记录复核**，不得只信任 Gate 引用或前端传入的 coverage 布尔值。
4. **Manifest / Case Set 不可恢复、执行不完整、hash 不匹配 → fail-closed**，返回 Invalid 及原因，不默认 Valid。
5. 分片执行时，多个有效 Run 的 `executed_case_set` 并集才构成完整覆盖（见 ADR-0019 Run 引用规则）。
6. **边界**：Coverage 完整性检查在 **P3 Eligibility 层**做复核，不新增为 P2 Gate 判决条件；P2 证据契约与 replay 保持不变（见 ADR-0022 冻结区保护）。

### 事实修正声明

本 ADR 替代早期审查中"Gate 制品字段全部来自请求体、平台无部署来源校验"的错误表述；以本 ADR 的代码基线为准。

## Alternatives

- **把 Artifact Attested 当作当前能力**：拒绝，现有仅覆盖部署登记，不包含供应链证明。
- **Gate 与 Dataset Version 各存一份 coverage_grade**：拒绝，双权威会冲突。
- **manifest_status=PARTIAL 也允许正式 PASS**：拒绝，会把不可观测配置当成已验证行为。
- **简单扩大 `_SETTINGS_WHITELIST` 充当 BehaviorManifest**：拒绝，白名单是服务端指纹口径，无法覆盖 prompt/skill/tool/knowledge。

## Consequences

- **D1 完成当前版本的完整 Coverage 复核**：Manifest 契约/hash/Full-Sample 判定、当前 Attempt 的 Case 集合核验、P3 对当前版本的独立复核全部在 D1 可用——**不依赖 D2 历史恢复**，发布资格系统无需等到 D2 才能运行。
- **D2 扩展历史能力**：Git-backed Dataset Version、历史版本恢复与跨版本复现。D2 验收前不宣称历史 Full Dataset 证据具备完整可复现性。
- 实际行为观测：D1 定义数据契约与可信来源边界（谁采集、如何绑定 Deployment、防伪造要求）；完整自动采集在 D3，**D0.5 不建观测平台**。
- 后续接 CI/CD Attestation 时新增独立证据类型，不改现有 required_evidence_types（P2 冻结区）。

**实际行为观测的可信来源边界（v4.5）**：普通部署回调 `record_deployment_result()` 的 `detail` JSON（`release_service.py:608-618`）**不是可信的运行时事实**；不得把其中自报的配置当作实际生效值。完整观测链（采集者身份认证、采集时间绑定 Deployment、多实例/滚动更新覆盖范围、防伪造）在 D1 定义契约、D3 实现；D0.5 只保证"声明式预检"可用，不承诺运行时观测已完成。

## Implementation Mapping

- `release_gate_service.py:165-196,199-205,560-564`（部署来源校验、必需证据、判决降级）。
- `release_gate_router.py:54-80`（candidate 字段来源）。
- `orchestrator.py:53-62,118-128,142-158`（settings 白名单、snapshot、fingerprints）。
- 新：Dataset Manifest 契约与 BehaviorManifest 快照（D1/D2）；P3 Coverage 复核函数（D1 接口 / D2 完整）。

## Verification

- deployment_id 不在可信注册表 / 摘要或配置或环境不匹配 → provenance=UNVERIFIED，判决降为 INCONCLUSIVE。
- Manifest hash 与 Case 集合核验：缺 Case / 跳过 Case / 数量不符时 coverage invalid，Sample Run 不可进入正式 Release。
- P3 Eligibility 独立复核：篡改前端 coverage 值为 true 仍被服务端按权威 Manifest/执行记录判为 Invalid；Gate 定位不到 Attempt / 执行记录未绑定 manifest_hash → fail-closed。
- V1 单一正式 Run 的 expected set == executed set 才 Valid（无多 Run 并集判定；分片延期）。
- D1 当前版本 Coverage 复核可用且完整（不依赖 D2）；历史 V1/V1 恢复比较在 D2 后可用，D1 不宣称历史可复现。
- 部署回调自报配置不作为实际生效值；D0.5 不承诺运行时观测完成。

## Related Documents

- Plan v4.5 §3/§4/§5；ADR-0018（Langfuse 基础设施）、ADR-0019（身份模型）、ADR-0022（发布资格边界）。
