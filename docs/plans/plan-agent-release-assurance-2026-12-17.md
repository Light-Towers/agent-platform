# Plan：Agent Release Assurance — 核心能力收敛版 v4.1（2026-12-17）

> 类型：Plan（怎么做）。依赖 Spec：P1 `spec-evaluation-integration-2026-12-04.md`、P2 `spec-agent-quality-governance-2026-12-07.md`、P3 `spec-release-management-2026-12-07.md`。
> 审计基准：`main` HEAD `86b84d826024`；分支 `feat/agent-release-assurance-2026-12-17`。
> 轨迹：v1 `e7c77425…` → v2 `9448b085…` → v3 `8c3ded06…` → v4 `bf8063ab…` → 本 v4.1。
> v4.1 性质：**小改收口，不新增功能模块**。把核心架构审查 + 用户代码核验的裁定固化为四个 ADR 摘要与可验证规则，作为冻结前置。
> 定位：面向企业 Agent 的可信版本验证与发布治理平台。核心价值：每次发布有明确版本身份、可信质量证据、独立决策责任、完整发布历史。
> 用户裁定要点：P0-1 成立（双层自审）；P0-2 方向对但审查事实有误（平台已有 deployment_provenance 部署登记校验，缺的是完整制品构建来源证明）；P0-3 完全成立；P1-4~9 均成立。四个 ADR 收敛为：身份模型 / 审批独立性 / 证据与数据覆盖 / 发布资格边界。

## 0. 产品边界（v4 修订 ④，保留）

**它是什么**：Agent 发布前/发布时的可信验证与治理——回答"这个版本凭什么能发、谁批的、发了什么"。

**它不是**：通用 LLM Observability 平台、通用 CI/CD 平台、完整 Agent 运营平台、企业审批流平台、自动灰度与流量治理平台。

| 能力 | 平台原生 | 外部/应用侧组合 | 当前不做 |
|---|---|---|---|
| 不可变制品身份 / 版本历史 | ✓ | — | — |
| 评测 / Compare / Gate 判决 | ✓ | — | — |
| 部署登记可信校验（deployment_provenance） | ✓ | — | 供应链 Attestation |
| 证据链 / replay / 审计 | ✓ | — | — |
| 单级审批 + 双层禁止自审 | ✓ | — | 多级审批流 |
| 环境 Promotion 记录 | ✓ | — | 自动流量切分 |
| 灰度 / Canary 流量 | — | 应用侧/网关 | 平台自动 |
| CI 门禁触发 | — | CI 系统调用 Gate API | 平台内建 runner |
| 线上 Badcase 回流 | 预留关联结构 | 人工复核流程 | 完整在线运营中心 |
| 证据包导出 | 基础 JSON 预留 | — | PDF / Excel / 报表 Portal |

## 1. 五个核心能力（收敛范围，保留 v4）

1. 版本身份与发布流转；2. 可信评测与发布门禁；3. 独立审批与责任追溯；4. 统一证据视图；5. 发布后问题回流（仅预留结构，不把模型输出当 Ground Truth）。

---

## 2. 四个 ADR 摘要（v4.1 新增，冻结前定稿）

### ADR-01：Candidate / Gate / Release 身份模型（P0-3）

**规则表（写进不变量与测试）**：

| 变化维度 | 处理方式 |
|---|---|
| 同一 Candidate、同一环境、同一证据身份 | 幂等复用原 Gate（同 release_id + profile + fingerprint） |
| 同一 Candidate、不同环境 | **新 release_id + 新 Gate + 新 Approval** |
| Candidate 制品或评测证据发生变化 | 新证据身份，不得复用旧 Gate（现有 409 已保证） |
| 不同环境的部署配置变化 | 重新验证环境相关证据 |

**三个概念不得混成一个 ID**：Candidate = 产品层候选版本身份（`ArtifactIdentity + Profile`，**不含 Environment**）；Gate fingerprint = 某次环境下的验证证据身份（代码 `_candidate_fingerprint()` **含 environment**，`release_gate_service.py:143-158`）；Release = 某环境中的发布实例。

**代码依据**：跨环境同 release_id 会因 fingerprint 变化触发 `release_id 已绑定另一份候选指纹；请新建 release_id`（216-222）。编排层 `promote_to_environment()` 必须为跨环境生成新 release_id，Candidate 身份不变。

### ADR-02：Approval Independence（P0-1 / P1-8 / P1-9）

**两层独立，不可互相替代**：

| 层 | 校验 | 保护的语义 |
|---|---|---|
| Gate 审批独立性 | `approval.actor != gate.created_by`（或 `initiated_by`） | 防止"发起本次准入判定的人审批自己发起的判定" |
| Release 授权独立性 | `authorized_by != requested_by` | 防止 Release 创建者自己执行最终授权 |

场景证明两层缺一不可：A 发起 Gate 且 A 审批 Gate，之后 B 创建 Release、C 授权。只查 `authorized_by != requested_by`（C≠B 通过）无法发现 A 自审了 Gate。**P3 的双人分离不能弥补 P2 的自审漏洞。**

**身份不得互相替代**：Evaluation Run 创建人 / Candidate 创建人 / Gate 发起人是三个概念，禁止互为代理。应防止的是"发起本次准入判定的人不能审批自己发起的这次判定"，因此 **Gate 必须记录明确 created_by / initiated_by**，不能借用 Candidate/Run 创建者。

**代码落点**：
- Gate 创建入口 `evaluate_release_gate`（`release_gate_router.py:39-81`）当前**未把 `_actor()` 传入服务层**，Gate 表（`GATE_FIELDS:23-29`）无创建人字段 → 需在创建入口和持久化模型补齐（后端契约变更）。
- approve/accept-risk（`release_gate_router.py:163-194`）与 `record_approval`（`release_gate_service.py:694-737`）只校验 Gate 判决与状态，无发起人比对。
- P3 `authorize_release`（`release_service.py:441-475`）已有 requested_by/authorized_by 字段但当前不校验，加校验改动最小。

**审批状态机（P1-8）**：当前 `_gate_approval_state()` 取 `ORDER BY created_at DESC LIMIT 1` 的最新一条审批。规定：一个 Gate **只允许一个有效审批结果**；需要重新审批走显式撤销/重审流程并保留历史；APPROVED 后不得被后续审批静默覆盖；ACCEPTED_WITH_RISK 不得被普通 APPROVED 静默覆盖。

### ADR-03：Evidence Trust & Dataset Coverage（P0-2 / P1-4）

**事实修正（重要）**：我此前审查称"Gate 的制品字段全部来自请求体"是**不准确的**。实际 `release_gate_router.py:71-75`：candidate_git_rev / image_digest / dataset_sha256 / evaluator_version **来自 Candidate Run**；environment / deployment_id / service_config_version 来自请求参数。且平台**已有**服务端部署来源校验 `deployment_provenance()`（`release_gate_service.py:165-196`）：按 `trusted_deployment_registry` 校验 deployment_id、image_digest、service_config_version、environment；UNVERIFIED 会把判决降为 INCONCLUSIVE（560-564）；`required_evidence_types()`（199-205）必需 RUN/RUN_GATE/METRIC/SCORE/POLICY/DEPLOYMENT，按 profile 加 SAFETY、按 compare 加 COMPARE。

**可信三等级（不夸大现有能力）**：

| 等级 | 定义 | 当前状态 |
|---|---|---|
| Artifact Identified | Git Rev / 镜像摘要 / 配置版本身份完整 | 已有（Candidate Run 回填） |
| Deployment Registered | 部署信息与服务端可信部署注册表一致 | **已有**（`deployment_provenance`） |
| Artifact Attested | 来自可信 CI/CD 构建，构建来源/签名/摘要可验证关联 | 未实现，属外部 CI/CD 集成 |

**Full/Sample 权威落点（P1-4）**：**Dataset Version 是唯一权威来源，Gate 只引用不可变 Dataset Manifest 快照**，不自行定义 Full/Sample 等级。Manifest 至少含：

```json
{ "dataset_version": "golden.v2", "dataset_manifest_hash": "sha256:...",
  "coverage_grade": "FULL", "expected_case_count": 1200,
  "executed_case_count": 1200, "missing_case_count": 0, "skipped_case_count": 0 }
```

关键不是 `coverage_grade` 标签，而是能验证"应执行哪些 Case / 实际执行了哪些 / 有无遗漏跳过 / 结果是否对应 Manifest"。仅写 FULL 不能证明跑完整集。等级放单一权威处，禁止 Dataset Version 与 Gate 各维护一份可冲突副本。

### ADR-04：Release Eligibility Boundary（P1-7）

**职责边界**：P2 Gate 继续负责质量判决（冻结语义不改）；**P3 编排层新增 Release Eligibility 组合判定**，不把新条件塞进 P2 判决，从而不触碰冻结区与历史 replay。

```
Release Eligible =
    Gate PASS
  AND Approval Valid
  AND Dataset Coverage Valid
  AND Artifact Identity Complete
  AND Environment Evidence Valid
```

- Artifact Attestation（完整 CI/CD 构建可信证明）作为后续独立条件，待外部集成成熟再加，当前不承诺。
- 若未来确需改 P2 判决语义，必须单独立 Spec/ADR 并处理历史 Gate 判决与证据 replay 兼容，不在本 Plan 范围。
- 这条与 v4 §3.3 的旧 8 项公式冲突，**以本 ADR 为准**：`Artifact Trusted` 降为 `Artifact Identity Complete`（等级定义见 ADR-03），`BehaviorVerified / FullDataset / ScoreComplete` 等归入 P3 Eligibility 层或 D1 证据建设，不改 Gate 判决。

---

## 3. 候选来源降级路径（P1-6，D0 落地用）

当前入口实际是 `POST /quality/release-gates/evaluate`，必须提供 `release_id + candidate_run_id`，服务端按 Run 查 git_commit/image_digest/dataset_sha256/evaluator_version（`release_gate_router.py:54-80`）。因此当前真实链路是 `Run → Gate → Approval → Release`，不是"新制品自动发现 Candidate"。

D0 轻量降级路径（不做 CI/CD 自动发现）：① 从已有 Evaluation Run 自动归集 Candidate；② 按制品身份 + Profile 去重；③ 未评测制品允许用户登记，但明确标记 `UNVERIFIED / NOT_EVALUATED`；④ CI/CD 自动发现属后续外部组合能力。

## 4. 版本身份与 Full/Sample（保留 v4 修订 ① ②，细节由 ADR 覆盖）

- Candidate = `ArtifactIdentity + Profile`（不含 Environment、评测结果、BehaviorIdentity）；Attempt = `Run + Baseline + DatasetVersion + BehaviorManifest + Evaluator + Policy`；Release Decision = `Gate + Approval + Release`；Promotion = 环境指向关系记录（environment + candidate_id + release_id + approval_id + promoted_at + previous_release_id）。不新增 Label 管理模块。
- Artifact 变化 / Profile 变化 → 新 Candidate；Prompt / 模型参数 / RAG / Skill / Dataset / Baseline / Policy 变化 → 新 Attempt，禁止沿用旧 PASS；环境变化不产生新 Candidate，但跨环境按 ADR-01 建新 Gate/Release。
- Full 级可入正式 Gate；Sample 级仅预览不可入 Release；两级任务/evaluator/阈值保持一致。Dataset Manifest 从对应 Git revision 恢复，Git 对象不可恢复/hash 不匹配/版本缺失 → fail-closed；该恢复机制（C1 路径二）仍需 Spec/ADR。

## 5. 继承的 v3 已收口设计（不再扩展）

三层身份映射、新 Attempt 独立 release_id、Aggregate API `attempts[].release_decisions[]`；BehaviorManifest + BehaviorFingerprint + manifest_status（当前 `_SETTINGS_WHITELIST:53-62` 仅 7 项，非完整行为身份）；编排层 Release Assurance Application Service（含 `promote_to_environment()`）与 Command Idempotency Key、部分失败恢复、并发去重；任务驱动工作台层；证据状态五值与 INCONCLUSIVE 处置路径；Scorecard 时间语义；权限按现有三角色（admin/editor/viewer + 七能力码，任务角色≠权限角色）。

## 6. 冻结不变量（不可修改，ADR 只补规则不改这些）

Gate 判决不可被审批改写；ACCEPTED_WITH_RISK 不改判决；ERROR 不得风险接受；Approval 与 Gate 独立且绑定证据、时间不早于判决；Candidate Fingerprint 与 Release 一致；Authorize 按 Release→Gate 加锁重校；幂等键 `(tenant, release_id, profile, fingerprint)` / `(tenant, release_id, environment)`；审计 append-only；Profile 绑定真实 Run；部署/回滚只记录事实；Scorecard 只统计 `COMPLETED & evidence COMPLETE & provenance=VERIFIED`。

## 7. 分期（v4 阶段划分保留，加入 ADR 落地）

| 阶段 | 目标 | 关键验收 |
|---|---|---|
| **D0 任务与信息架构** | 候选归集（§3 降级路径）；Attempt/Gate/Approval/Release 展示；状态分离与下一步；真实数据验证 | 用户不看其他模块能答六问；Sample Gate 显著标注不可发 |
| **D0.5 关联与编排基础** | ID 生成/恢复；Attempt↔Decision；幂等/重试/并发/部分失败；只读聚合 + 命令 API；**四个 ADR 定稿并实现 ADR-01/02 的后端改动** | 跨环境必新 release_id 且通过；Gate 自审被 409 拒绝；Release 自授权被 409 拒绝；重复审批不静默覆盖 |
| **D1 可信证据与行为身份** | BehaviorManifest；Full/Sample Manifest；历史 Dataset 恢复；逐题三源归因 | Manifest 唯一权威；Behavior 变化触发新 Attempt；Gate 只引用 Manifest hash |
| **D2 评测集与基线治理** | Git-backed Dataset Version；历史可比性；基线分类/切换/审计 | V1→V2 后历史 V1/V1 可比、V1/V2 不可比；不可恢复 fail-closed |
| **D3 自动证据流转** | Artifact Attestation 外部集成；Deployment↔Run 关联；Scorecard 时间语义 | Attestation 未接入前不宣称 Artifact Attested |
| **D4 持续质量闭环** | 线上问题人工复核后回灌；回归与趋势 | 模型输出未经复核不得入 Golden Dataset |

**最小完整闭环**：新制品归集候选 → Full Dataset 正式评测 → Gate PASS/FAIL/INCONCLUSIVE + 依据 → 生产审批（Gate 发起人≠审批人）→ 发布到环境（新 release_id，记录审批与制品）→ 从 Candidate 追溯全流程。

## 8. 指标与验收（保留）

决策时间 P50/P95、人工操作数、数据搬运次数（目标 0）、自动关联成功率/人工补录率、用户正确解释三态比例、必需证据完整且可验证比例、有效/误/漏拦截、风险接受后结果、问题处置 P50/P95、评测集健康度。"3 秒"仅为可用性目标，非生产 KPI。

## 9. 代码基线（本轮核对，含审查事实修正）

- `release_gate_router.py:54-80`：candidate 身份字段来自 Run，environment/deployment_id/config_version 来自请求 → ADR-03 事实修正。
- `release_gate_service.py:165-196,560-564`：deployment_provenance 可信登记校验 + UNVERIFIED 降 INCONCLUSIVE → ADR-03 三等级。
- `release_gate_service.py:199-205`：required_evidence_types 现有必需证据 → ADR-04 不改 P2 判决。
- `release_gate_service.py:143-158,216-222`：fingerprint 含 environment + 跨环境 409 → ADR-01。
- `release_gate_router.py:163-194`、`release_gate_service.py:694-737`、`release_service.py:441-475`：审批/授权无自审校验、Gate 无 initiator 字段 → ADR-02。
- `release_service.py:308-337,413-422`：_gate_approval_state 取最新一条审批 → P1-8 状态机（ADR-02）。
- `orchestrator.py:53-62,142-158`：白名单 7 项、RunFingerprint 非完整行为身份 → BehaviorManifest。
- `authorization.py:49-100`：三角色、七能力码全在 admin → 权限边界。

## 10. 冻结条件与明确不做

**冻结前置**：四个 ADR 定稿（建议同批 ADR 文件落 `docs/adr/` 或 plans 子节）；D0.5 前完成 ADR-01/02 后端契约改动（Gate initiator 字段、自审校验、跨环境规则）；D2 前定 Git-backed Dataset 不可恢复 SOP。

**明确不做**：候选业务表取代实体；改 P0～P3 不变量；自动发布/回滚/灰度；在线评测与采样成本治理；多级审批流；独立 Portal；PDF/Excel 导出；复杂 Label 管理；CI/CD 自动发现与制品签名（外部组合）；把任务角色当权限角色；本轮精细视觉美化。
