# ADR-0021: Release Assurance V1 证据可信与 Coverage——从 Run / Case 直接复核

- Status: **Accepted**（2026-12-18 用户批准，Agent Release Assurance V1 冻结决策）
- Date: 2026-12-17
- Accepted: 2026-12-18
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v5.1）、ADR-0019/0020/0022、ADR-0018（评测基础设施）、P1/P2/P3 Spec
- v5 重写：**删除独立 Dataset Version Registry、BehaviorManifest 注册系统、Merkle Tree、行为观测平台**。V1 以现有 `evaluation_runs` 快照 + `evaluation_cases` 为权威，Gate 绑定 Run，P3 Eligibility 从 Run/Case 复核 Coverage；Artifact 三等级概念保留为口径，不做注册中心。

## Context

V4.x 的 Coverage 数据流依赖 `Dataset Version Registry`（manifest_hash + expected_case_set）与 Attempt Execution Records，但代码事实：migrations 中**没有**独立 Dataset Registry / Attempt 表；`evaluation_runs` 已保存 `dataset_version` / `dataset_sha256` / `case_count` / `case_order_hash`，`evaluation_cases` 已有逐 Case 的 `dataset_item_id` / `case_status` / `forensic_snapshot`。把不存在的 Registry 写成权威是设计超前。

## Decision

### V1 Coverage 权威数据流

```text
Evaluation Run（Gate 绑定的 candidate_run_id）
  ├─ dataset_version / dataset_sha256 / case_count / case_order_hash
  └─ Evaluation Cases
        ├─ dataset_item_id
        ├─ case_status
        └─ forensic_snapshot
              ↓
        Coverage Validator（P3 Eligibility 调用）
              ├─ expected_case_set  = Run 快照固化范围（dataset_sha256 + case_count + case_order_hash 锚定）
              ├─ executed_case_set  = 实际 cases 的 dataset_item_id 集合
              ├─ missing_case_set   = expected - executed
              ├─ skipped_case_set   = status 异常/未完成集合
              └─ result completeness
              ↓
        Coverage Valid / Invalid（可追溯结果）
```

核心校验：`expected_case_set == executed_case_set`，且 `missing == ∅`、`skipped == ∅`、必需结果完整、Run 的 dataset_sha256 与 Gate 绑定的 hash 一致。

**边界**：
- 若当前 Run/Case 快照还不足以给出完整 Case ID 集合，补 Run 快照或 Case 记录字段即可，**不引入独立 Registry**。
- Dataset Version 历史不可变性仍是真问题，但 V1 只承诺**当前版本可验证**（靠 Run 保存的不可变 dataset_sha256 + case 快照）；历史 Git 恢复、跨版本比较延期到 D2/后续。
- 重复 Case 不计入有效覆盖。

### 证据可信口径（三等级，概念保留、不建系统）

| 等级 | 定义 | 当前状态 |
|---|---|---|
| Artifact Identified | Git Rev / Image Digest / Config Version 身份完整 | 已有（Candidate Run 回填） |
| Deployment Registered | 部署信息与可信部署注册表一致 | 已有（`deployment_provenance()`，含 UNVERIFIED 降 INCONCLUSIVE） |
| Artifact Attested | 可信 CI/CD 构建、签名、源码→摘要关联 | 未实现；外部集成，V1 不承诺 |

V1 Eligibility 要求 **`Artifact Identity Complete` + `Deployment Registered`（`deployment_provenance = VERIFIED`）** 两项——代码在 `UNVERIFIED` 时把判决降为 `INCONCLUSIVE`（`release_gate_service.py:639-640`），因此部署登记可信是发布资格的必要条件，与 ADR-0022 中"Gateway 环境证据有效"一致。**不要求、也不宣称 `Artifact Attested`**（签名 / 可信构建链，属外部 CI/CD 集成）。不使用笼统的 `Artifact Trusted` 一词，避免与前两项混淆。

### 行为配置证据（简化）

V1 把 prompt/model/RAG/skill/tool 等实际生效配置写入 Run 的 `config_fingerprint` / `metadata_snapshot` 并计算 hash（现有字段）；**不建 BehaviorManifest / BehaviorContract 注册系统、不做 PRESENT/NOT_APPLICABLE/UNKNOWN 三态、不做部署前声明式预检与部署后运行时自动观测**。配置变化体现为新 Run；Gate 引用具体 Run，因此不会沿用旧配置结论。

## Alternatives

- **独立 Dataset Version Registry**：拒绝（当前不存在，Run 快照已足够支撑 V1 当前版本可验证）。
- **Merkle Tree**：拒绝（V1 只需集合相等，规范化 sorted case-id 集合 hash 足够；无局部证明需求）。
- **运行时 BehaviorManifest 自动采集平台**：延期（D3 后按真实需求评估）。

## Consequences

- P3 Eligibility 的 Coverage 复核必须**服务端独立执行**，不接受前端或 Gate 传入的布尔值；不可恢复/缺 Case/hash 不匹配 → fail-closed。
- 历史可复现能力不承诺，D2 前不宣称历史 Full Dataset 证据可完整复现。

## Implementation Mapping

- `orchestrator.py:118-128`（snapshot）、`evaluation_runs` / `evaluation_cases` 表（023/024/025 migration）。
- `release_gate_service.py:165-196,560-564`（deployment_provenance）。
- 已实现：`evaluation_service.validate_run_coverage()`（从 Run/Case 复核，仅 `success` 计入 executed；skipped/error/未知 fail-closed），不新增表。

## Verification

- 篡改前端 coverage 值仍被服务端从 Run/Case 复核判 Invalid；expected≠executed / missing 非空 / hash 不匹配 → fail-closed。
- 同一 Run 的 Case 集合核验可重复得到同一结论；重试产生新 Run 不影响已绑定 Gate 的 Coverage 结论。
- 历史数据集恢复能力在 V1 不宣称；Artifact Attested 未接入不宣称。

## Related Documents

- Plan v5 §2/§3；ADR-0019（Run 权威身份）、ADR-0022（V1 只允许 Gate PASS）、ADR-0018（Langfuse 基础设施）。
