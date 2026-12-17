# Plan：Agent Release Assurance — v4.3（ADR 引用版，未冻结）

> 类型：Plan（怎么实施、分阶段、怎么验收）。**架构决策不在本文重复维护，统一引用 ADR**。
> 审计基准：`main` HEAD `86b84d826024`；分支 `feat/agent-release-assurance-2026-12-17`。
> 轨迹：v1 `e7c77425…` → v2 `9448b085…` → v3 `8c3ded06…` → v4 `bf8063ab…` → v4.1 `23799ac9…` → v4.2 `0f5c2b89…` → 本 v4.3。
> 定位：面向企业 Agent 的可信版本验证与发布治理平台。核心价值：每次发布有明确版本身份、可信质量证据、独立决策责任、完整发布历史。
> v4.3 变更：按四份 ADR 逐份审查的 8 项修订收紧（三类 ConfigVersion、跨环境证据复用、Attempt 身份、Approval DB 约束与当前引用、Manifest 字段三态与 Case 集合核验、Eligibility/Authorize 分离）；补 D0.5 兼容性边界与 Attempt 闭环。四份 ADR 仍为 **Proposed**。

## 1. 文档关系

| 文档 | 回答 | 状态 |
|---|---|---|
| 本 Plan | 怎么实施、分几阶段、怎么验收 | 本文 |
| ADR-0019 `docs/adr/0019-agent-release-identity-model.md` | 身份模型、三类 ConfigVersion、跨环境复用、Attempt 身份 | **Proposed** |
| ADR-0020 `docs/adr/0020-agent-release-approval-independence.md` | 双层禁止自审、Approval DB 约束/当前引用/撤销、Gate 重评边界 | **Proposed** |
| ADR-0021 `docs/adr/0021-agent-release-evidence-trust.md` | 证据三等级、Manifest 字段三态与 Case 集合核验、版本不可变 | **Proposed** |
| ADR-0022 `docs/adr/0022-agent-release-eligibility-boundary.md` | P2/P3 边界、双路径、Eligibility/Authorize Guard 分离 | **Proposed** |
| P1/P2/P3 Spec | 系统契约与不变量 | 冻结 |

**先决**：四个 ADR 从 Proposed 转为 Accepted（用户批准）后才冻结 Plan 并启动 D0.5 契约改动。ADR 不代替 Spec，Plan 不代替 ADR。

## 2. 五个核心能力（范围不变）

1. 版本身份与发布流转；2. 可信评测与发布门禁；3. 独立审批与责任追溯；4. 统一证据视图；5. 发布后问题回流（仅预留结构，不把模型输出当 Ground Truth）。

产品边界（原生 / 外部组合 / 暂不做）沿用 v4.1 §0，不在本文重复。

## 3. 已解决的四项冲突（v4.3 决策摘要，完整理由见 ADR）

v4.3 按四份 ADR 逐份审查收紧 8 项，全部落在对应 ADR 中，本文只留摘要：① 三类 ConfigVersion 拆分（ADR-0019）；② 跨环境新 Gate 的证据复用边界（ADR-0019）；③ Attempt ID / Run 关系 / 重试重建（ADR-0019）；④ Approval DB 不可变约束、当前引用与撤销并发（ADR-0020）；⑤ 风险接受人与授权人角色关系（ADR-0020）；⑥ Manifest 字段 PRESENT/NOT_APPLICABLE/UNKNOWN（ADR-0021）；⑦ Case 集合级核验与版本不可变绑定（ADR-0021）；⑧ Eligibility 与 Authorize Guard 时序分离、风险接受范围/有效期绑定（ADR-0022）。

### 3.1 风险接受语义（P0，ADR-0022）

P3 现有 `_gate_approval_state()`（`release_service.py:370-376`）允许 `FAIL / INCONCLUSIVE + ACCEPTED_WITH_RISK → READY`，v4.1 只写 `Gate PASS` 与之冲突。裁决：**保留双路径**——标准路径 `Gate PASS + APPROVED`；风险例外路径 `FAIL/INCONCLUSIVE + ACCEPTED_WITH_RISK`，独立授权、理由/风险接受人/范围/有效期、发布记录标记 RISK_ACCEPTED、Scorecard 单独统计；风险接受不改 Gate 判决。不取消现有能力（取消属 P3 契约变更）。

### 3.2 ArtifactIdentity 与 BehaviorManifest 边界（P0，ADR-0019/0021）

明确归属：应用代码 / Docker Image / **ArtifactConfigVersion（镜像内构建/制品配置）** / Profile → ArtifactIdentity 或 Candidate 身份（变化→新 Candidate）；Prompt Version / Model / Parameters / RAG 配置与知识库快照 / **Skill Version** / Tool 配置及权限 → BehaviorManifest（变化→新 Attempt）；Dataset Version / Baseline / Policy → Attempt（变化→新 Attempt）；**目标环境部署配置 `service_config_version`（参与 `deployment_provenance`）→ Deployment Evidence（变化→新环境证据验证，不改 Candidate/Attempt）**。三类 ConfigVersion 不得混同；Prompt/Skill 已打包进镜像时以 ImageDigest 为准。**Skill 明确纳入 BehaviorManifest**。不变量：BehaviorManifest 不完整（PARTIAL/UNVERIFIABLE）时可探索性评测，但不能作为正式发布证据；字段级 PRESENT/NOT_APPLICABLE/UNKNOWN 三态见 ADR-0021。

### 3.3 D1/D2 Dataset Manifest 依赖（P1，ADR-0021）

D1 只做 Manifest 契约 / hash / Full-Sample 判定 / 实际执行 Case 集合核验；D2 做 Git-backed Dataset Version / 历史恢复 / 版本比较 / fail-closed。**D2 验收前不得宣称历史 Full Dataset 证据具备完整可复现性**，只承诺当前版本完整评测。

### 3.4 Approval 撤销与重审状态机（P1，ADR-0020）

Approval 是不可变历史；Gate 维护当前有效 Approval 引用；撤销是独立事件（不把 Approval 改成 REVOKED，028 migration 无该状态且需保留历史）；重审带原因与操作者；Validate/Authorize 引用同一有效 Approval；禁止后写审批静默覆盖。双层禁止自审：Gate 发起人≠审批人、Release 请求人≠授权人。

## 4. 身份与证据规则（一句话版，完整见 ADR-0019/0021）

- Candidate = `ArtifactIdentity + Profile`，不含 Environment；环境是 Promotion 目标。跨环境 → 新 `release_id` + 新 Gate + 新 Approval（ADR-0019）。
- 跨环境新 Gate 可引用原 Attempt 的行为评测证据（满足复用条件），但环境证据必须针对新环境重新核验；目标环境影响行为时新建 Attempt（ADR-0019）。
- Attempt 是独立 `attempt_id` 的逻辑归集单元，含多次 Run（重试/分片）；改 Dataset/Baseline/Policy/BehaviorManifest → 新 Attempt；同输入重试 → 原 Attempt 下新 Run，不覆盖原证据（ADR-0019）。
- Gate fingerprint 含 environment，是证据身份；与 Candidate 产品身份不同（ADR-0019）。
- 可信三等级：Artifact Identified（已有）/ Deployment Registered（已有 `deployment_provenance`）/ Artifact Attested（外部集成，当前不承诺）（ADR-0021）。
- Dataset Version 是 Full/Sample 与 Manifest 唯一权威且不可变绑定 Manifest Hash；Gate 只引用 Manifest hash；Case 集合级核验（expected/executed/missing ids hash）见 ADR-0021。

## 5. 分期实施（引用 ADR 的落地顺序）

| 阶段 | 目标 | ADR 落地 / 验收 |
|---|---|---|
| **D0 任务与信息架构** | 候选归集（Run 自动归集 + 用户登记 UNVERIFIED，不做 CI/CD 发现）；Attempt/Gate/Approval/Release 展示；状态分离；真实数据验证 | 用户不看其他模块能答六问；Sample Gate 标注不可发 |
| **D0.5 关联与编排基础** | ID 生成/恢复；Attempt↔Decision；幂等/重试/并发/部分失败；只读聚合 + 命令 API | **ADR-0019/0020 契约改动**：Gate 加 created_by、跨环境新 release_id、双层自审 409、审批不可静默覆盖；Approval 历史不可变 + 当前引用 + 撤销事件 DB 约束、并发唯一性、Gate 重评保护、历史保留 |
| **D1 可信证据与行为身份** | BehaviorManifest；Dataset Manifest 契约/hash/Full-Sample 判定/执行 Case 集合核验；逐题三源归因 | **ADR-0021 前半**：Manifest 唯一权威；PARTIAL 不可作正式证据；不宣称历史可复现 |
| **D2 评测集与基线治理** | Git-backed Dataset Version；历史恢复；版本比较；基线分类/切换/审计 | **ADR-0021 后半**：V1→V2 后历史 V1/V1 可比、V1/V2 不可比；不可恢复 fail-closed |
| **D3 自动证据流转** | Artifact Attestation 外部集成；Deployment↔Run 关联；Scorecard 时间语义与风险接受发布统计 | ADR-0021/0022：未接入 Attestation 不宣称；风险接受发布单独统计 |
| **D4 持续质量闭环** | 线上问题人工复核后回灌；回归与趋势 | 模型输出未经复核不得入 Golden Dataset |

**最小完整闭环（v4.3 补 Attempt）**：

```
Candidate 归集
→ 创建 Attempt（固化 BehaviorManifest + Dataset Manifest）
→ 执行评测（Run 归集到 Attempt，重试不覆盖）
→ Gate 判决 + 依据
→ Approval / Risk Acceptance（双层独立性、不可静默覆盖）
→ Release Eligibility（Eligibility 与 Authorize Guard 分离）
→ Release Authorization（校验授权人 ≠ 请求人）
→ Promotion（跨环境新 release_id）
→ 从 Candidate 追溯全流程
```

**D0.5 兼容性边界（v4.3）**：P2/P3 已冻结的**业务判决语义、状态转换、证据契约、幂等语义不变**。D0.5 只允许增加**治理元数据与约束**——Gate `created_by`、Attempt ID、Approval 当前引用/撤销事件、跨环境 ID 规则、双层自审校验。这些是兼容性扩展（不改 Gate 判决行为）；任何改变既有状态转换或证据判决的改动，必须单独走 Spec/ADR 变更流程。Gate `created_by` 触及 P2 表结构与 API，作为兼容性扩展在 D0.5 验收中单列。

## 6. 冻结不变量（不可修改；ADR 只补规则不改这些）

Gate 判决不可被审批改写；ACCEPTED_WITH_RISK 不改判决；ERROR 不得风险接受；Approval 与 Gate 独立且绑定证据、时间不早于判决；Candidate Fingerprint 与 Release 一致；Authorize 按 Release→Gate 加锁重校；幂等键 `(tenant, release_id, profile, fingerprint)` / `(tenant, release_id, environment)`；审计 append-only；Profile 绑定真实 Run；部署/回滚只记录事实；Scorecard 只统计 `COMPLETED & evidence COMPLETE & provenance=VERIFIED`。

## 7. 指标与验收（保留）

决策时间 P50/P95、人工操作数、数据搬运次数（目标 0）、自动关联成功率/人工补录率、用户正确解释三态比例、必需证据完整且可验证比例、有效/误/漏拦截、风险接受后结果、问题处置 P50/P95、评测集健康度。"3 秒"仅为可用性目标，非生产 KPI。

## 8. 代码基线

- `release_service.py:308-396`（风险接受 state_ok 与最新审批）、441-475（authorize）。
- `release_gate_router.py:39-81,163-194`；`release_gate_service.py:23-29,143-158,165-205,216-222,560-564,694-737`。
- `orchestrator.py:53-62,118-128,142-158`；`authorization.py:49-100`。
- `packages/agent-runtime/agent_runtime/migrations/028_release_quality_governance.up.sql`、`031_release_management.up.sql`。

## 9. 冻结条件与明确不做

**冻结前置**：四个 ADR 由用户批准转 Accepted；批准后才启动 D0.5 契约改动（Gate created_by、双层自审、跨环境规则、审批不可覆盖）。D2 前定 Git-backed Dataset 不可恢复 SOP。

**明确不做**：不新增候选业务表取代实体；不改 P0～P3 冻结不变量；不自动发布/回滚/灰度；不做在线评测与采样成本治理、多级审批流、独立 Portal、PDF/Excel 导出、复杂 Label 管理、CI/CD 自动发现与制品签名、本轮精细视觉美化。
