# Plan：Agent 发布质量保障（Agent Release Assurance）产品重构 — 2026-12-17（v3 产品与编排修订版）

> 类型：Plan（怎么做）。依赖 Spec：P1 `docs/specs/spec-evaluation-integration-2026-12-04.md`、P2 `docs/specs/spec-agent-quality-governance-2026-12-07.md`、P3 `docs/specs/spec-release-management-2026-12-07.md`。
> 审计基准：`main` HEAD `86b84d826024`，与 GitHub `Light-Towers/agent-platform` 当前 main 一致。分支 `feat/agent-release-assurance-2026-12-17`。
> 审核轨迹：v1 Blob `e7c77425…` → v2 Blob `9448b085…`（HEAD `da87e01a`，评分 8.2/10，有条件通过）→ 本 v3 收口 v2 审核的 5 项 P0 + 6 项 P1。
> 定位：**从"后台功能集合"转为"围绕用户发布决策与任务的产品"，但以 P0～P3 冻结领域为地基**。产品层聚合 + 应用层编排；不合并领域实体、不重造状态机、不改不变量。
> v3 变更摘要：新增任务驱动的工作台信息层（§2）；统一身份定义——Candidate 不含 BehaviorIdentity、BehaviorManifest 属 Attempt（§4）；引入 BehaviorManifest + BehaviorFingerprint + manifest_status（§4.2）；补 Candidate 双来源发现机制与待评测入口（§5）；新增 Release Assurance Application Service（编排层）与命令 API、幂等/重试/并发/部分失败恢复（§7）；聚合结构改为 Attempt 内嵌 release_decisions（§7.3）；Gate 不可变性、INCONCLUSIVE 处置路径、风险接受上下文、证据完整性语义、用户任务验收（§6/§8/§10）；新增 D0.5 编排基础阶段（§9）。

## 0. 设计纪律

1. **产品层聚合、领域层不合并**：Evaluation / Gate / Approval / Release 保持独立生命周期、证据、权限与一致性；候选/尝试/发布决策是**产品视图 + 应用层编排**，不是新大一统表。
2. **界面服从冻结领域模型**：不改 Gate 判决不可变、风险接受非 PASS、幂等键、审计 append-only、Profile 绑定等不变量。
3. **代码事实优先**：全部断言基于当前 main 核查；不把设想当能力（见 §11 代码基线）。
4. **任务驱动，不是状态罗列**：系统根据状态告诉用户"发生了什么、为何在此状态、能做什么、不能做什么、下一步做什么"。
5. **复杂性留在系统内**：用户表达工作意图（选候选/确认尝试/授权），ID 关联、证据组织、状态流转由编排层可靠完成。
6. **三层治理独立**：执行层（能否运行）／质量层（表现是否有可验证证据）／治理层（谁基于什么证据批准了哪个版本、部署到哪）。

## 1. 价值定位：从管理者视角扩展到使用者任务

v2 的问题定义"我准备发布的版本经过了什么验证、有什么风险、谁做了决策、发布到哪"正确，但偏管理者视角。产品必须同时回答**不同使用者真正想完成的工作**：

| 任务角色（非权限角色） | 真正想完成的事 |
|---|---|
| Agent 开发者 | 我改了 Agent，怎么知道有没有引入问题？ |
| 质量负责人 | 哪些版本有风险？哪些证据不足？需要我处理什么？ |
| 发布负责人 | 这个版本能不能发？不能的话卡在哪里？ |
| 审批人 | 我要批准什么？依据充分吗？风险谁承担？ |
| 运维人员 | 实际部署了什么？成功了吗？要不要回滚？ |

> 任务角色只是信息架构依据，**不是权限模型**。权限仍按现有 admin/editor/viewer + capability（§8.5）。

## 2. 任务驱动的工作台信息层（新增，v3 核心产品改动）

v2 的四区信息架构（三维结论 / 三层对比 / 证据时间线 / 审批历史 / 技术详情）全部保留，但它们主要回答"当前状态是什么"。v3 增加一层贯穿产品的**任务层**：

```text
Release Assurance 工作台
├─ 待处理任务（系统按状态生成，不是静态菜单）
│   ├─ 待评测版本   [需要执行] 新制品无有效评测记录
│   ├─ 待处理质量问题 [需要处理] 证据不完整 / INCONCLUSIVE
│   ├─ 待审批发布   [等待审批] Gate 通过，等待授权
│   └─ 待验证制品   [需要校验] 无可信 Artifact 来源
└─ 选中候选 → 当前状态摘要 + 下一步建议
    ├─ 版本身份：已验证 / 待验证
    ├─ 评测结果：较基线提升 / 退化 / 不可比
    ├─ 证据完整性：必需证据是否满足（语义化，非百分比）
    ├─ 审批状态：待审批 / 已批准 / 风险接受
    ├─ 发布状态：尚未授权 / 已部署
    └─ 建议动作：提交发布审批（可执行）｜直接部署（当前不可执行，缺授权）
```

关键变化：用户不再自己判断该进哪个模块。系统告知"现在发生了什么 / 为什么处于此状态 / 哪些操作可执行 / 哪些不可执行 / 下一步做什么"。这是产品价值，不是视图装饰。

## 3. 三个决策问题（保留）

| 问题 | 用户意图 | 对应领域能力 |
|---|---|---|
| Q1 改了什么 | 确认发布身份与行为配置 | ArtifactIdentity + BehaviorManifest（§4） + 环境 + Profile |
| Q2 变好了还是变差了 | 验证效果 | Run / Compare / 逐题证据（三源，§6.2） |
| Q3 能不能发 | 放行决策 | Gate / Approval / Release 状态机 |

## 4. 身份体系统一（P0-1 / P0-2 核心）

### 4.1 四类身份（消除 v2 §3.1 与 §3.2 的定义矛盾）

v2 的缺陷：§3.1 说"Candidate = 两类身份 + Environment + Profile"，§3.2 又说"Candidate = ArtifactIdentity + Environment + Profile"——不等价。v3 统一定为：

| 对象 | 定义 | 是否含评测结果/行为 |
|---|---|---|
| **ArtifactIdentity** | `GitRev + ImageDigest + ConfigVersion` | 只确定"准备发布什么制品"，不含任何评测 |
| **Release Candidate** | `ArtifactIdentity + Environment + Profile` | 代表具体发布目标，**不含某次评测结果，也不含 BehaviorIdentity** |
| **Attempt** | `Run + Baseline + DatasetVersion + BehaviorManifest + Evaluator + Policy` | 对该候选的一次具体验证，含行为配置 |
| **Release Decision** | `Gate + Approval + Release` | 基于某次验证作出的独立发布决策 |

身份变化规则：Artifact 变化 → 新 Candidate；环境/Profile 变化 → 新 Candidate；Prompt / 模型参数 / RAG / Skill / Dataset / Baseline / Policy 变化 → **新 Attempt**（在原 Candidate 下），禁止沿用旧 Gate 的 PASS。

### 4.2 BehaviorManifest：不把 RunFingerprint 当行为身份（P0-2）

代码事实：`orchestrator._SETTINGS_WHITELIST` 仅 7 项（runtime_mode / default_tenant_id / memory_enabled / memory_extraction_enabled / image_qa_force_deterministic / llm_fallback_model / embedding_mode），**不含 model_id / prompt / temperature / knowledge snapshot / skill / tool / 外部模型服务版本**。`forensic_snapshot` 虽有部分 model/planner/capability/runtime/config_hash，但不是完整行为快照。因此当前 RunFingerprint 不能证明完整行为配置未变。

v3 引入显式 **BehaviorManifest**（每次 Run 启动时解析**实际生效值**形成不可变快照）：

```text
BehaviorManifest {
  agent_version, prompt_manifest, model_manifest, model_parameters,
  routing_manifest, rag_manifest, knowledge_snapshot, skill_manifest,
  tool_manifest, runtime_manifest, policy_manifest, evaluator_manifest
}
BehaviorFingerprint = SHA256(Canonical(BehaviorManifest))
manifest_status ∈ { COMPLETE, PARTIAL, UNVERIFIABLE }
```

硬规则：只记录实际生效值，不记期望值；密钥不参与指纹也不进快照（`_SECRET_KEY_HINTS` 口径）；无法采集的项显式标记；`manifest_status != COMPLETE` 时**不得宣称行为身份可信**，界面与 Gate 证据必须体现该状态。不通过简单扩大 settings 白名单规避此问题。

### 4.3 三层 ID 与唯一映射（承接 v2 P0-1）

| 对象 | 身份来源 | 复用规则 |
|---|---|---|
| Candidate | 规范化身份哈希（服务端计算；算法与版本见 §10 门 1） | 同身份复用；不落业务表 |
| Attempt | `(CandidateID, RunID, BaselineRunID, DatasetVersion, BehaviorFingerprint)`，须定义稳定 Attempt ID 算法与版本 | 每次验证新建，不覆盖 |
| Release Decision | `release_id`（业务 ID）+ GateID + ApprovalID + ReleaseID | 每个 Attempt 独立 release_id，禁止复用（否则 Gate 409 / Release 拒绝静默复用） |

强制规则：候选可多 Attempt；每个 Attempt 最多一个**当前有效** Gate；每个 Attempt 独立 Release Decision ID；新 Attempt 不覆盖旧结论；审批理由不改身份。

核心关系图（产品聚合，非数据库表）：

```text
ArtifactIdentity ─┐
Environment/Profile┴─> Candidate（不含评测结果）
                        ├─ Attempt A ─ Run/Baseline/Compare/BehaviorManifest
                        │    └─ Release Decision A ─ Gate/Approval/Release
                        │         └─ Deployment + Audit
                        └─ Attempt B ─ Run/Baseline/Compare/BehaviorManifest
                             └─ Release Decision B ─ Gate/Approval/Release
                                  └─ Deployment + Audit
```

### 4.4 Gate 不可变性与当前有效状态（P1）

代码事实：`release_gate_service.py:242` 用 `ON CONFLICT (...) DO UPDATE SET`，同幂等键**会覆盖**，不能凭 Plan 文字声称"旧记录永久不可变"。v3 规定：

- 相同幂等键的重复请求**返回原始结果**，不因重复请求覆盖历史判决或证据（需针对性测试，不只是 UI 规则）；
- 需要重算时形成**新 Attempt 或显式新版本**，不在原记录上改判；
- Gate 证据与 Approval 绑定具体 Gate 快照；历史 Release 绑定的 Approval 不得被新审批替换；
- 必须确定性选出"当前有效 Gate / 当前有效 Approval"；历史事实与当前有效状态分离；Policy 变化使原 Gate 失效时，原 Gate 仍作为历史保留，新判定在新 Attempt 上做。

### 4.5 T1/T2（承接 v2）

- T1 基线属 Attempt 对比上下文，不属候选身份；四类基线语义见 §8.2。
- T2 双路径：可比性判定修复（实现缺陷）取两次 Run 自身 dataset 身份 + 原版本恢复样本集；历史 Dataset 恢复走 Git-backed（Spec/ADR 门槛）。V1 升级 V2 后历史 V1/V1 仍可比、V1/V2 不可比；不可恢复 fail-closed。

## 5. Candidate 发现机制与待评测入口（P0-3，v3 新增）

v2 的流程循环：Candidate 由 Run 聚合 → 但用户要先建 Run 才有 Candidate → 产品没有解决原工作流问题。v3 明确两种来源：

| 来源 | 作用 | 可信度 |
|---|---|---|
| CI/CD 或可信制品注册表 | **发现新 Artifact，创建待评测候选**（尚未评测也可见） | 由可信来源决定；无来源时标记"待验证"而非伪装可信 |
| 现有 Evaluation Run | 补充历史候选与评测记录，反向恢复候选 | 按 Run 证据校验 |

- 入口是**待发布版本**，不是已评测版本。新增待评测候选可见于工作台"待评测版本"任务。
- 当前阶段无可信 Artifact 来源时，Candidate 以只读投影呈现、标记 `待验证`，不新增业务表；是否物化视图按查询性能决策。
- Candidate 生命周期：发现（待验证）→ 绑定 Attempt（已评测）→ 有 Effective Gate（已判定）→ 授权/部署（已发布）→ 历史归档；各阶段均保留，不覆盖。

## 6. 决策详情信息架构（任务驱动版）

1. **顶部三维结论区**（硬隔离）：质量判决（五态人话）／业务决策（APPROVED / ACCEPTED_WITH_RISK / REJECTED，风险接受显式"不改变质量判决"）／发布状态（READY = 已满足业务授权前置，尚未授权/部署）。
2. **Q2 三层对比区**：L1 决策结论；L2 指标变化；L3 逐题归因。L3 三源：Dataset Version 提供输入与期望、Case/Score 提供实际输出与评分、Langfuse Trace 提供执行链；`forensic_snapshot` 非题目源。
3. **证据链时间线**：Run → Gate → Approval → Release → Deployment → Audit，只读聚合。
4. **审批历史与当前生效审批分离**：显示生效审批、历史审批、是否失效、失效原因、Release 绑定的 ApprovalID（后端 validate 取最新 approval，界面不得误导）。
5. **证据状态五值**：`已关联 / 待生成 / 不适用 / 关联失败 / 无法验证`；缺环不阻断展示，但结论标不可验证。
6. **关键指纹**：默认短值 + 人话 + 复制按钮，完整值点击展开；原始 JSON 放高级折叠区，不全藏。

### 6.1 INCONCLUSIVE 与阻塞状态处置路径（P1）

不能只说"证据不足"，每种阻塞给"原因 / 影响 / 责任对象 / 处理建议 / 是否允许继续 / 是否需重评"：

| 系统状态 | 用户看到的原因 | 处理方向 |
|---|---|---|
| Dataset 不可恢复 | 历史评测集版本不存在 | 恢复原始 Git 版本 |
| Score 不完整 | 部分样本缺评分证据 | 重试评分 / 检查外部关联 |
| Compare 不可比 | 两次 Run 用不同评测集 | 选正确基线 / 重新评测 |
| Trace 缺失 | 无法查看执行链 | 检查 Trace 关联 |
| BehaviorManifest 不完整 | 实际生效配置无法完整确认 | 补充配置采集 |
| Artifact 未验证 | 无法确认真实部署制品 | 从可信制品来源重新校验 |

### 6.2 风险接受上下文（P1）

点击"接受风险"不能只弹输入框。必须展示：针对哪个 Candidate / 哪次 Attempt / 哪个 Gate / 违反了哪些要求 / 为何不能 PASS / 该操作影响 / 当前审批人。并明确风险接受 ≠ 质量 PASS，不隐藏质量问题。

### 6.3 证据完整性语义化（P1）

不是 `8/9 = 88.9%`。同时展示：① 必需证据是否满足；② 非必需证据是否完整；③ 是否存在**无法验证的关键证据**。Artifact 身份缺失不能被其他 8 项稀释成"接近完成"。

## 7. Candidate 与聚合查询（代码基线）

**已支持**：`/evaluations` 系列；`/quality/release-gates` 系列（列表/详情/evidence/approvals/approve/accept-risk/replay/scorecards/trends/environments/compare）；`/releases` 生命周期 + deployment-result + rollback-intent + audit。

**部分支持**：`evaluation_cases.output` / `forensic_snapshot` 已存但无题目模型；Release 三件套从 Gate 回填但未接可信 CI/CD；`replay` 后端有、`quality.ts` 未封装。

**需新增（只读）**：`GET /release-assurance/candidates`（按身份筛选、分页）、`GET /release-assurance/candidates/{candidate_id}`（聚合详情）。必须定：Candidate ID 规范化规则与 hash 算法版本、多租户隔离、分页参数与上限、历史兼容、不完整关联表达、查询一致性口径。不让前端拼多个分页列表冒充完整历史。

**Gate 不可变性（P1）**：代码用 `ON CONFLICT ... DO UPDATE SET`（`release_gate_service.py:240-245`），同幂等键的重复请求会覆盖历史。v3 规定：相同幂等键重复请求**返回原始结果，不覆盖历史判决**；需重算则形成新版本/新 Attempt；Gate 证据与 Approval 绑定具体 Gate 快照；历史 Release 绑定的 Approval 不得被新审批替换。此条为**后端契约变更**，须在 D0.5 单独立 Spec/ADR，不改 P2 状态枚举。

## 8. 应用层编排：零 ID 的真正实现（P0-4 核心）

v2 只安排只读聚合 API，无法完成"系统生成 release_id / 建 Gate / 取 Compare / 取 Artifact / 关联审批发布"这些写操作。v3 新增 **Release Assurance Application Service**——不合并领域、不新增大一统表，只协调现有领域服务：

```text
Release Assurance Application Service
├─ discover_candidate()          从可信制品来源 / 历史 Run 发现候选
├─ create_attempt()              绑定 Run/Baseline/Dataset/BehaviorManifest
├─ resolve_evaluation_evidence() 取 Compare、逐题证据
├─ create_or_resolve_gate()      幂等建 Gate，恢复既有
├─ create_release_decision()     生成 release_id，Attempt↔Decision 唯一映射
├─ resolve_current_approval()    确定性选出当前生效审批
├─ create_release()              调用 P3 领域服务
└─ query_decision_timeline()     只读聚合
```

写调用关系：用户选 Candidate/Attempt → 编排层生成或恢复 release_id → 取 Run/Baseline/Compare → 建或恢复 Gate → 审批流程 → 建 Release → Validate/Authorize/Deploy/DeploymentCallback。三条硬要求：

1. 用户不需要知道 release_id / gate_id / approval_id。
2. 所有写入仍调用原领域服务，保留原权限与状态机。
3. 编排层必须定义：**Command Idempotency Key**、Attempt→Release Decision 唯一映射、跨领域事务边界、部分成功恢复策略（Gate 成功但 Release 失败时重试应恢复原 Gate 与 release_id，不生成孤立 Gate）、并发下不产生两个 Release Decision、重试时区分已有对象与新对象。

### 8.1 聚合 API 结构修正（P0-5）

v2 的 `attempts[]` 与 `releases[]` 平级，前端需自行按 release_id/gate_id 再关联——把手工搬运从用户转嫁给前端。v3 改为 Attempt 内嵌发布决策：

```text
Candidate {
  identity,
  attempts: [{
    attempt_id, evaluation, baseline, compare,
    release_decisions: [{
      release_id, gate, approvals, release, deployments, audit
    }]
  }]
}
```

`attempt_id` 需明确规范化算法与版本。若业务收敛为"一个 Attempt 仅一个 Release Decision"，则数组退化为对象并写入应用层唯一约束（非 DB 新表）。

## 9. 分期实施（v3 调整：新增 D0.5）

| 阶段 | 目标 | 验收 |
|---|---|---|
| **D0 任务与信息架构验证** | 明确用户任务与关键路径；识别 Candidate；展示 Attempt/Gate/Approval/Release；验证状态分离与下一步操作；真实数据验证（非静态原型） | 用户不看其他模块能答 §10 六问；三维结论不混 |
| **D0.5 关联与编排基础** | 服务端生成/恢复 ID；Attempt↔Decision 关联；幂等/重试/并发/部分失败恢复；只读聚合 API + 必要命令 API；Gate 不可变性 Spec/ADR | 连续两次创建不产生两个 Decision；Gate 成功 Release 失败后重试恢复原对象；零手工 ID |
| **D1 可信证据与行为身份** | BehaviorManifest；逐题三源归因；历史 Dataset 恢复；证据状态与处置建议 | 模型/prompt 变化触发新 Attempt；分数可下钻原题与 Trace；历史 Run 看原版本题目 |
| **D2 评测集与基线治理** | Git-backed Dataset Version；历史可比性；基线分类/切换/审计 | V1→V2 后历史 V1/V1 仍可比、V1/V2 不可比；不可恢复 fail-closed |
| **D3 自动证据流转** | CI/CD 可信 Artifact；Deployment↔Run 关联；Verified Provenance；Scorecard 时间语义 | 不因 DEPLOYED 认定所有关联 Run 可信；缺链 fail-closed |
| **D4 持续质量闭环** | 线上问题收集；Badcase 复核；回归集回灌；持续评测与趋势 | 线上问题沉淀为回归题并在下次门禁拦住 |

D0 的低保真信息架构是产品本身，先做原型 + 真实数据验证；精细视觉美化仍后置。

## 10. 用户任务验收（P1）

找实际使用者，在不查看其他模块的情况下回答：① 当前 Candidate 是什么版本？② 本次评测相对哪个基线？③ 质量结论是什么？④ 是否有无法验证的证据？⑤ 当前能否授权发布？⑥ 不能的话下一步做什么？若还需回原三个模块查信息，则重构未达标。"3 秒可回答性"仅为体验目标，须经用户测试，不作为已成立 KPI。

## 11. 冻结不变量、业务边界与指标

**冻结不变量**：Gate 判决不可被审批改写；ACCEPTED_WITH_RISK 不改判决；ERROR 不得风险接受；Approval 与 Gate 独立且绑定证据、时间不早于判决；Fingerprint 与 Release 一致；Authorize 加顺序锁重校；幂等键 `(tenant, release_id, profile, fingerprint)` / `(tenant, release_id, environment)`；审计 append-only；Profile 绑定真实 Run；部署/回滚只记事实；Scorecard 只统计 `COMPLETED & evidence COMPLETE & provenance=VERIFIED`。

**业务边界**：基线四类（当前生产 / 上次准入 / 人工认可 / 数据集升级重测），详情页写明对比对象并留审计；发布后观察属 D4；权限按现有 admin/editor/viewer + 七能力码（**不引入四类任务角色作为权限**），Gate 读取依赖 `evaluation.view` 的缺口在权限专项解决；聚合页按 capability 字段裁剪，子接口 403 只隐藏字段不整页失败。

**指标**：决策时间 P50/P95、页面跳转数、**一次完整发布决策的人工操作数**、数据搬运转数（目标 0）、用户正确解释三态的比例、自动关联成功率/人工补录率、必需证据完整且可验证比例、有效/误/漏拦截、风险接受后结果、问题处置 P50/P95、评测集健康度。

## 12. 代码基线与代码事实（本轮核对）

- `orchestrator.py:53-62` `_SETTINGS_WHITELIST` 仅 7 项，无 model/prompt/temperature/knowledge/skill/tool → 支撑 §4.2 BehaviorManifest 必要性。
- `orchestrator.py:142-158` RunFingerprint 纳入 git_rev/settings 子集/dataset/evaluator/policy/timeout → 非完整行为身份。
- `schemas.py:265-275` Gate evaluate 契约 `release_id` + `candidate_run_id` 必填；`schemas.py:288-293` ReleaseCreate 需 release_id/environment/gate_id → 支撑 §8 编排层。
- `release_gate_service.py:216-222,240-245` Gate 幂等键与 `ON CONFLICT DO UPDATE` → 支撑 §3.2 与 §7 Gate 不可变性。
- `release_service.py:251-259` 同幂等键 artifact/gate 不一致拒绝静默复用 → 支撑 Attempt 独立 release_id。
- `evaluation_router.py:183-191,220-235` compare 依赖当前 golden 的 SHA/样本集 → 支撑 D2 历史版本恢复。
- `authorization.py:49-100` 三角色、七能力码全在 admin → 支撑 §11 权限边界。

## 13. 冻结条件

v3 已按 v2 审核的 5 项 P0 收口。冻结前确认三扇门（不阻断 D0）：① Candidate ID 规范化 hash 算法与版本（D0.5 前定）；② Gate 不可变性属契约变更，须立 Spec/ADR（D0.5 前定）；③ Git-backed Dataset 不可恢复时的 fail-closed SOP（D2 前定）。

## 14. 明确不做

- 不新增候选业务表取代实体；不改 P0～P3 不变量；不自动发布/回滚/灰度。
- 不在 D0～D2 引入在线 Trace 采样、用户反馈、Badcase 回灌（D4）。
- 不造第二套评分器或质量门禁；不引入未批准的四类权限角色；本轮不做精细视觉美化。
- 不把任务角色当权限角色；不把 RunFingerprint 当完整行为身份；不让前端拼接分页列表冒充完整历史。
