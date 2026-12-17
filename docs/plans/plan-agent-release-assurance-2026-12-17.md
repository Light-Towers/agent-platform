# Plan：Agent Release Assurance — v4.5（ADR 引用版，未冻结）

> 类型：Plan（怎么实施、分阶段、怎么验收）。**架构决策不在本文重复维护，统一引用 ADR**。
> 审计基准：`main` HEAD `86b84d826024`；分支 `feat/agent-release-assurance-2026-12-17`。
> 轨迹：v1 `e7c77425…` → v2 `9448b085…` → v3 `8c3ded06…` → v4 `bf8063ab…` → v4.1 `23799ac9…` → v4.2 `0f5c2b89…` → v4.3 `6e8f69f3…` → v4.4 `17b5343d…` → 本 v4.5。
> 定位：面向企业 Agent 的可信版本验证与发布治理平台。核心价值：每次发布有明确版本身份、可信质量证据、独立决策责任、完整发布历史。
> v4.5 收缩（按审计：核心不变量一次设计正确，实现分阶段交付，未来扩展点不阻塞当前闭环）：① 双 admin 收缩为实时身份比较 + 部署期预检，不虚构用户目录（0020/0022）；② Attempt V1 单一正式 Run，分片/聚合判决延期（0019）；③ Deployment Succeeded 与 Promotion Completed 分离、复用现有 PROMOTE（0019/0022）；④ Coverage 当前版本复核 D1 完成、不依赖 D2（0021/0022）；⑤ Merkle Root 降为可选优化（0021）；⑥ 实际观测 D1 定义契约、D3 实现（0021/0022）；⑦ D0.5 拆 A/B/C 三个可独立验收子阶段（Plan）。四份 ADR 仍为 **Proposed**。

## 1. 文档关系

| 文档 | 回答 | 状态 |
|---|---|---|
| 本 Plan | 怎么实施、分几阶段、怎么验收 | 本文 |
| ADR-0019 `docs/adr/0019-agent-release-identity-model.md` | 身份模型、三类 ConfigVersion、声明式/观测分离、Attempt Run 引用 | **Proposed** |
| ADR-0020 `docs/adr/0020-agent-release-approval-independence.md` | 双层禁止自审、双 admin 硬约束、共用当前引用、证据失效处置 | **Proposed** |
| ADR-0021 `docs/adr/0021-agent-release-evidence-trust.md` | 证据三等级、Manifest 三态与 Case 核验、Coverage 权威数据流 | **Proposed** |
| ADR-0022 `docs/adr/0022-agent-release-eligibility-boundary.md` | P2/P3 边界、双路径、Eligibility/Authorize Guard、条件读取入口 | **Proposed** |
| P1/P2/P3 Spec | 系统契约与不变量 | 冻结 |

**先决**：四个 ADR 从 Proposed 转为 Accepted（用户批准）后才冻结 Plan 并启动 D0.5 契约改动。ADR 不代替 Spec，Plan 不代替 ADR。**交叉审计通过标准**：三个 P0（双 admin 前置 / Coverage 数据流 / 声明式与观测分离）全部形成可执行数据流与验收用例，否则不转 Accepted。

## 2. 五个核心能力（范围不变）

1. 版本身份与发布流转；2. 可信评测与发布门禁；3. 独立审批与责任追溯；4. 统一证据视图；5. 发布后问题回流（仅预留结构，不把模型输出当 Ground Truth）。

产品边界（原生 / 外部组合 / 暂不做）沿用 v4.1 §0，不在本文重复。

**三类核心事实（v4.5，全局治本视角）**：所有新数据模型必须能回答"属于哪类事实 / 权威来源 / 是否不可变 / 被谁消费 / 是否已有领域实体承载"，回答不了就不新增实体。

| 事实 | 回答的问题 | 包含 |
|---|---|---|
| **A · Evaluation Evidence（评测事实）** | 评测了什么、结果是否可信 | Candidate 制品身份、BehaviorManifest、Dataset Version/Manifest、正式 Run、结果与证据引用；Attempt 是归集身份，不需复杂状态机 |
| **B · Decision Evidence（决策事实）** | 为什么允许/不允许发布、谁承担责任 | Gate 不可变判决及引用的评测证据、当前有效 Approval、审批历史与撤销事件、STANDARD/RISK_ACCEPTED 路径 |
| **C · Deployment Evidence（部署事实）** | 批准的制品是否真的部署、部署后行为是否一致 | Release/Artifact、目标环境与部署来源、部署执行记录、实际运行配置观测、Promotion 是否完成 |

原则：**核心不变量一次设计正确；实现能力分阶段交付；未来扩展点预留但不阻塞当前闭环。** 不把"未来可能需要"升级成"当前发布必须依赖"。

## 3. 已解决的冲突（v4.4 决策摘要，完整理由见 ADR）

- **v4.3（逐份审查 8 项）**：三类 ConfigVersion 拆分、跨环境新 Gate 证据复用边界、Attempt ID/Run 关系（0019）；Approval DB 约束/当前引用/撤销并发、风险接受人角色关系（0020）；Manifest 三态、Case 集合核验与版本不可变绑定（0021）；Eligibility/Authorize Guard 分离、风险接受范围/有效期（0022）。
- **v4.4（交叉审计 8 项）**：① 双 admin 硬约束与部署检查（0020）；② Attempt→Manifest→Case Set→P3 Eligibility 权威数据流（0021/0022）；③ 部署前声明式预检 / 部署后实际观测分离（0019/0021/0022）；④ STANDARD/RISK_ACCEPTANCE 共用当前引用（0020/0022）；⑤ Attempt Run 引用/重试/分片/判决（0019）；⑥ 风险接受字段 D0.5 Migration 与验收（0020/0022/Plan）；⑦ 证据失效按 Release 状态分类处置（0020/0022）；⑧ 修 ADR-0021 版本引用。

### 3.0 三项 P0 的可执行落点（交叉审计关闭条件）

1. **P0-A 权限**：生产环境必须至少两个有效 admin（启用、有审批能力），部署期 + 运行期持续检查，跌破 2 则发布 fail-closed；不引入四类角色（ADR-0020）。
2. **P0-B 数据流**：Eligibility 从权威 Dataset Version Registry + Attempt Execution Records 独立复核 Coverage，Gate 只提供 attempt 定位与 manifest_hash 锚点；不可恢复/缺 Run/hash 不匹配 fail-closed；不新增 P2 判决条件（ADR-0021/0022）。
3. **P0-C 时序**：部署前用声明式配置（可信源）判断是否可复用 Attempt，部署后用实际观测值验证复用假设；两者不一致阻断 Promotion 完成（ADR-0019/0021/0022）。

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
| **D0.5-A 身份与审批安全** | Gate 发起人身份记录；Gate 自审 / Release 自授权实时校验；Approval 不可变历史 + 当前引用（含 type）+ 撤销事件 + 并发保护；Gate 已审批后禁止静默重评 | 审批责任明确、历史不可覆盖、并发不破坏状态；部署期审批人配置预检（不实现运行时 admin 计数） |
| **D0.5-B 评测身份与证据关联** | 轻量 Attempt 绑定单一正式 Run；固化 Dataset Version / Manifest Hash；Gate 与 Attempt 不可变关联；跨环境新 release_id | 从 Release 可反向追溯到唯一 Gate / Attempt / Run / Dataset Manifest；V1 单一正式 Run，无分片/聚合 |
| **D0.5-C 风险接受与部署保护** | Risk Acceptance 字段（scope/expiry/evidence_hash + type）；服务端校验与跨环境误用/过期/证据变化拒绝；Authorize 重校；Deploy 前证据失效检查；证据失效按状态处置 | 风险接受不能跨环境复用；证据失效不能继续部署（READY→BLOCKED、AUTHORIZED→授权失效事件+Deploy 拒绝）；每个子阶段独立 Migration/兼容性验证/回归 |
| **D1 可信证据与行为身份** | BehaviorManifest + BehaviorContract 声明式快照；Dataset Manifest/hash/Full-Sample/执行 Case 集合核验；**当前版本 Coverage 完整复核（D1 即完成，不依赖 D2）**；逐题三源归因；实际观测数据契约定义 | Manifest 唯一权威；PARTIAL 不可作正式证据；P3 当前版本 Coverage 独立复核可用；不宣称历史可复现 |
| **D2 评测集与基线治理** | Git-backed Dataset Version；历史恢复；版本比较；基线分类/切换/审计 | 历史 V1/V1 可比、V1/V2 不可比；不可恢复 fail-closed（历史能力，不影响 D1 当前版本闭环） |
| **D3 自动证据流转与观测** | Artifact Attestation 外部集成；Deployment↔Run 关联；Scorecard 时间语义与风险接受发布统计；**完整运行时 BehaviorManifest 自动采集** | 实际生效值与声明比对，不一致写 PROMOTE 不一致事件（Release 仍 DEPLOYED）；未接入 Attestation 不宣称；风险接受发布统计 |
| **D4 持续质量闭环** | 线上问题人工复核后回灌；回归与趋势 | 模型输出未经复核不得入 Golden Dataset |

**最小完整闭环（v4.5）**：

```
Candidate 归集
→ 创建 Attempt（固化 BehaviorManifest + Dataset Manifest，V1 单一正式 Run）
→ 执行评测（Gate 创建时冻结 Run，重试不覆盖）
→ Gate 判决 + 依据
→ Approval / Risk Acceptance（实时身份比较，不可静默覆盖）
→ Release Eligibility（Eligibility 与 Authorize Guard 分离；Coverage D1 当前版本复核）
→ Release Authorization（校验授权人 ≠ 请求人）
→ 目标环境部署（Release = DEPLOYED，仅表示部署动作成功）
→ 部署后行为观测（D3 完整采集；D0.5/D1 仅声明式预检）
→ Promotion Completed（PROMOTE 记录 + 一致性验证事件；不一致则阻断）
→ 同一 Candidate 进入新环境：新 release_id / 新 Gate / 新 Approval
→ 从 Candidate 追溯全流程
```

**端到端场景推演（v4.5，冻结前必做）**：主链 `A 发起评测→Gate PASS→B 审批→A 建 Release→B 授权→staging 部署→观测通过→Promotion 完成→同 Candidate 进 production（新 release_id/Gate/Approval）→production 独立验证`；反例 `风险接受 / 审批撤销 / 证据失效 / 并发授权 / 单审批人 / 运行时配置漂移`。每条都必须用现有领域模型与明确数据来源跑通。

**D0.5 兼容性边界（v4.3，v4.5 重申）**：P2/P3 已冻结的**业务判决语义、状态转换、证据契约、幂等语义不变**。D0.5-A/B/C 只允许增加**治理元数据与约束**——Gate `created_by`、Attempt 与正式 Run 的不可变关联、Approval 当前引用/撤销事件、跨环境 ID 规则、实时双层自审、风险接受字段与部署 Guard。这些是兼容性扩展（不改 Gate 判决行为）；任何改变既有状态转换或证据判决的改动，必须单独走 Spec/ADR 变更流程。Gate `created_by` 触及 P2 表结构与 API，作为兼容性扩展单列。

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

**冻结前置**：① v4.5 三项 P0 闭合（可信身份实时比较而非虚构用户目录 / V1 单一正式 Run 对齐 P2 单 Run 契约 / Deployment 与 Promotion 事实分离且不改 Release 状态机）；② 端到端场景与反例推演通过；③ 四个 ADR 由用户批准转 Accepted；④ 批准后按 D0.5-A → B → C 顺序启动（每子阶段独立 Migration/验收）；⑤ D2 前定 Git-backed Dataset 不可恢复 SOP。

**交叉审计通过标准（v4.5）**：`P0` 双 admin → 实时身份比较 + 部署期预检，无虚构用户目录；`P0` 多 Run → V1 单一正式 Run、Gate 冻结绑定、分片延期；`P0` 部署后观测 → DEPLOYED 与 Promotion Completed 分离、复用 PROMOTE、不改状态机；`P1` Coverage D1 当前版本完整复核、Merkle 可选；`P1` 观测 D1 契约/D3 实现；`P1` D0.5 拆 A/B/C。任一未闭合则不转 Accepted、不启动 D0.5。

**明确不做**：不新增候选业务表取代实体；不改 P0～P3 冻结不变量；不自动发布/回滚/灰度；不做在线评测与采样成本治理、多级审批流、独立 Portal、PDF/Excel 导出、复杂 Label 管理、CI/CD 自动发现与制品签名、本轮精细视觉美化。
