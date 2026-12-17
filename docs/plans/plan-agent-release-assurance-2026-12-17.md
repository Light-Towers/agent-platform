# Plan：Agent Release Assurance — 核心能力收敛版 v4（2026-12-17）

> 类型：Plan（怎么做）。依赖 Spec：P1 `spec-evaluation-integration-2026-12-04.md`、P2 `spec-agent-quality-governance-2026-12-07.md`、P3 `spec-release-management-2026-12-07.md`。
> 审计基准：`main` HEAD `86b84d826024`；分支 `feat/agent-release-assurance-2026-12-17`。
> 审核轨迹：v1 `e7c77425…` → v2 `9448b085…`（8.2/10）→ v3 `8c3ded06…` → 本 v4。v3 后补做竞品研究（Langfuse / LangSmith / GitHub Deployments / Spinnaker），v4 按"核心能力收敛"取舍，**不把竞品能力展开成功能模块**。
> 定位：**面向企业 Agent 的可信版本验证与发布治理平台**。核心价值一句话：让每次 Agent 发布都有明确的版本身份、可信的质量证据、独立的决策责任和完整的发布历史。
> v4 四项修订：① Candidate 身份去掉 Environment，环境进入 Promotion；② 正式发布证据等级（Full/Sample + Dataset Manifest + 完整执行证明）；③ 生产正式发布禁止发起人自审；④ 产品边界（原生 / 外部组合 / 暂不做）。其余 v3 设计（三层身份、BehaviorManifest、编排层、聚合结构、阶段划分）作为已收口基础保留，不再扩展。

## 0. 产品边界（v4 修订 ④，先写清楚不做什么）

**它是什么**：Agent 发布前/发布时的可信验证与治理——回答"这个版本凭什么能发、谁批的、发了什么"。

**它不是**：

- 通用 LLM Observability 平台（不做全量在线评测、采样与成本治理）；
- 通用 CI/CD 平台（不替代构建与部署执行）；
- 完整 Agent 运营平台、企业审批流平台（不做多级组织审批流、等待计时器）；
- 自动灰度与流量治理平台（不做流量切分、自动 promotion、自动回滚）。

| 能力 | 平台原生 | 外部/应用侧组合 | 当前不做 |
|---|---|---|---|
| 不可变制品身份 / 版本历史 | ✓ | — | — |
| 评测 / Compare / Gate 判决 | ✓ | — | — |
| 证据链 / replay / 审计 | ✓ | — | — |
| 单级审批 + 禁止自审 | ✓ | — | 多级审批流 |
| 环境 Promotion 记录 | ✓ | — | 自动流量切分 |
| 灰度 / Canary 流量 | — | 应用侧/网关 | 平台自动 |
| CI 门禁触发 | — | CI 系统调用 Gate API | 平台内建 runner |
| 线上 Badcase 回流 | 预留关联结构 | 人工复核流程 | 完整在线运营中心 |
| 证据包导出 | 基础 JSON 预留 | — | PDF / Excel / 报表 Portal |

竞品研究发现中，只有三项改变核心设计（Environment 分离、Full/Sample 证据等级、禁止自审），已纳入本文；其余（证据包导出、Badcase 人工闸门、跨环境 Promotion 历史）列为 P1/设计原则，不展开模块。

## 1. 五个核心能力（收敛范围）

1. **版本身份与发布流转**：不可变 ArtifactIdentity；Candidate 不绑定 Environment；Attempt 绑定实际行为配置；Environment 作为 Promotion 目标；版本与环境指向历史可追溯。
2. **可信评测与发布门禁**：正式 Gate 的 PASS = 所有必要前置条件满足（见 §4），不是"分数达标"；FAIL / INCONCLUSIVE / PASS 三态语义严格区分。
3. **独立审批与责任追溯**：发起人与审批人身份明确；生产正式发布禁止自审；审批绑定 Gate；风险接受与质量 PASS 分离；审批历史不可覆盖。
4. **统一证据视图**：一页看到制品身份、Attempt、Baseline/Compare、Dataset 版本与完整性、指标、Gate 结论、审批、Release、Deployment、Trace 入口；每个结论可追溯来源。
5. **发布后问题回流（仅预留结构）**：Production Trace → 人工复核 → Golden Dataset → 回归评测；初期不做完整 UI，但数据模型不得堵死该路径；**不把模型输出直接当 Ground Truth**。

## 2. v4 修订 ①：Candidate 身份与 Environment 分离

### 2.1 身份定义（替换 v3 §4.1）

| 对象 | 定义 | 说明 |
|---|---|---|
| **ArtifactIdentity** | `GitRev + ImageDigest + ConfigVersion` | 不可变，"准备发布什么制品" |
| **Release Candidate** | `ArtifactIdentity + Profile` | **不含 Environment、不含评测结果、不含 BehaviorIdentity**；相对稳定 |
| **Attempt** | `Run + Baseline + DatasetVersion + BehaviorManifest + Evaluator + Policy` | 对该候选的一次具体验证；记录验证时的环境依赖 |
| **Release Decision** | `Gate + Approval + Release` | 基于某次验证的独立发布决策 |
| **Promotion（v4 新关系）** | `environment + candidate_id + artifact_identity + release_id + approval_id + promoted_at + previous_release_id` | 环境是**发布目标/指针**，不是身份维度；记录环境指向历史 |

> 不新增 Label 管理模块。Promotion 先作为环境指向关系记录（可由只读投影/现有 Release 字段表达），未来确有 Canary/Tenant/A/B 需求再抽象通用 Label。

### 2.2 身份变化规则

- Artifact 变化 / Profile 变化 → 新 Candidate。
- Prompt / 模型参数 / RAG / Skill / Dataset / Baseline / Policy 变化 → 新 Attempt（原 Candidate 下），禁止沿用旧 PASS。
- **环境变化本身不产生新 Candidate**；进入新环境的发布表现为新的 Promotion + Release Decision。
- 但环境差异（知识库快照、权限与工具配置、合规策略）可能改变实际行为：Attempt 必须记录验证时的环境依赖；**只有制品、行为配置、评测范围及目标环境策略要求满足复用条件时，才能复用原证据**，否则在新环境重新评测形成新 Attempt。

### 2.3 与现有代码的接口

- Gate 表 `environment` 字段与 Gate 幂等键 `(tenant, release_id, profile, candidate_fingerprint)` 保持不变（`release_gate_service.py:23-29,216-222`）；Candidate ID 规范化哈希**不含 environment**，Gate/Release 仍绑定目标环境；编排层负责"同一 Candidate 在不同环境形成不同 Promotion/Release"。
- v3 §8 编排层新增 `promote_to_environment()`，复用现有 `create_release`，不新增领域写逻辑。
- 冻结不变量不变（§6）。

## 3. v4 修订 ②：正式发布证据等级

### 3.1 Full / Sample 分级

| 等级 | 用途 | 能否作为正式 Gate 证据 |
|---|---|---|
| **Full（正式全集）** | 正式发布门禁 | 是 |
| **Sample（样本集）** | 快速迭代、demo、调试 evaluator | **否** |

规则：Gate 必须绑定 Full 级 Dataset Version 的 Run；Sample 级 Run 只能生成"预览判决"，UI 显著标注且不可进入 Release。任务、evaluator、阈值在两级保持一致以避免配置漂移。实现上复用 `dataset_version` / `dataset_sha256` / `case_count` / `case_order_hash`（`orchestrator.snapshot()` 已固化），新增一个数据集等级标记（在 Dataset Version 元数据或 Gate 证据中），**不新建大型 Dataset 管理平台**。

### 3.2 Dataset Manifest（正式集的可恢复性）

Dataset Version 由 `git_rev + path + sha256 + case_order_hash + schema_version + parser_version` 索引，题目内容从对应 Git revision 恢复；历史 V1 详情按 V1 内容展示，不随当前 golden 变化；Git 对象不可恢复 / hash 不匹配 / 版本缺失 → fail-closed 返回明确"不可恢复"状态（承接 v3 §4.2、§7 的 C1 双路径；路径二仍需 Spec/ADR）。

### 3.3 Gate 的"发布资格"判定（核心中的核心）

```
Release Eligible =
    Artifact Trusted
  AND Behavior Verified
  AND Full Dataset
  AND Execution Complete
  AND Score Complete
  AND Comparison Valid
  AND Policy Passed
  AND Evidence Verified
```

- 全部满足 → PASS；明确违反质量规则 → FAIL；证据不足/不可验证 → INCONCLUSIVE。
- **禁止用默认值、平均分或缺失数据的"通过"混入 PASS**。
- 现有 compare 九项可比性校验（`evaluation_router.py:220-235`）继续作为 `Comparison Valid` 的底座；P1 阶段把"Full Dataset + 必需 Score 完整"显式纳入 Gate 证据。
- 现有 `case_count` / `case_order_hash` 与逐题 Score 已具备基础能力，缺口是"正式全集范围"的显式定义与 Gate 消费。

## 4. v4 修订 ③：独立审批与禁止自评审

### 4.1 规则

**生产正式发布：谁发起，谁不能批准（Prevent Self-review）。**

- 发起人在编排层创建 Release Decision 时记录 `requested_by`；审批时服务端校验 `actor != requested_by`，相同则 409。
- 适用于 APPROVED 与 ACCEPTED_WITH_RISK；staging 等非生产环境可配置豁免（默认生产强制）。
- 例外（如 admin 绕过）必须显式记录 actor、reason 与 bypass 标记，进入审计；默认关闭。
- 不做多级审批、等待计时器、组织架构。

### 4.2 代码事实与落点

- 现状：`release_gate_router.py:163-194` 的 approve / accept-risk 只传 `actor=_actor()` 给 `service.record_approval()`；`release_gate_service.py:694-737` 只校验 Gate 判决与状态合法性，**没有发起人比对** → 禁止自审是新增服务端约束（后端契约变更，随 D0.5 立 Spec/ADR，不在 D0.1 原型阶段实现）。
- 审批仍绑定具体 Gate（现有 `quality_approvals` 含 gate_id/actor/state/reason/evidence_hash），风险接受 ≠ PASS 保持不变。
- 前端在风险接受/审批上下文中展示"本次针对哪个 Candidate/Attempt/Gate、违反哪些要求、当前审批人"，与自审约束一致（v3 §6.2）。

## 5. 继承的已收口设计（v3 基础，不再扩展）

- **三层身份与映射**：Candidate / Attempt / Release Decision；新 Attempt 独立 release_id（Gate 幂等键 409 已由代码保证，`release_gate_service.py:216-222`）；Aggregate API 为 `attempts[].release_decisions[]`（v3 §8.1）。
- **BehaviorManifest**：当前 `_SETTINGS_WHITELIST` 仅 7 项、不含 model/prompt/rag/skill/tool（`orchestrator.py:53-62`），RunFingerprint 非完整行为身份；引入 BehaviorManifest + BehaviorFingerprint + manifest_status(COMPLETE/PARTIAL/UNVERIFIABLE)，记录实际生效值、密钥不入指纹（D1）。
- **Candidate 发现双来源**：可信制品来源发现待评测候选 / 历史 Run 反向恢复；未评测候选也能显示（D0-D0.5）。
- **编排层**：Release Assurance Application Service（discover_candidate / create_attempt / create_or_resolve_gate / create_release_decision / resolve_current_approval / create_release / promote_to_environment / query_decision_timeline），Command Idempotency Key、部分失败恢复、并发去重；所有写操作仍调用原领域服务与权限（D0.5）。
- **任务驱动工作台层**：待评测/待处理质量/待审批/待验证 + 下一步建议；用户不看其他模块能回答六问（D0 + §7 验收）。
- **Gate 不可变性问题**：`release_gate_service.py:240-245` 用 `ON CONFLICT DO UPDATE`，相同幂等键重复请求会覆盖历史判决；v3 §7 的"重复请求返回原始结果"属后端契约变更，与自审约束同批立 Spec/ADR。
- **证据状态五值、INCONCLUSIVE 处置路径、证据完整性语义化、Scorecard 时间语义、权限按现有三角色**：全部保留，不新增内容。

## 6. 冻结不变量（不可修改）

Gate 判决不可被审批改写；ACCEPTED_WITH_RISK 不改判决；ERROR 不得风险接受；Approval 与 Gate 独立且绑定证据、时间不早于判决；Candidate Fingerprint 与 Release 一致；Authorize 按 Release→Gate 加锁重校；幂等键 `(tenant, release_id, profile, fingerprint)` / `(tenant, release_id, environment)`；审计 append-only；Profile 绑定真实 Run；部署/回滚只记录事实；Scorecard 只统计 `COMPLETED & evidence COMPLETE & provenance=VERIFIED`；权限仍为 admin/editor/viewer + 七能力码（任务角色≠权限角色）。

## 7. 分期与最小完整闭环

| 阶段 | 目标 | 关键验收 |
|---|---|---|
| **D0 任务与信息架构** | 用户任务与关键路径；候选识别；Attempt/Gate/Approval/Release 展示；状态分离与下一步；真实数据验证（非静态原型） | 用户不看其他模块能答六问；三维结论不混 |
| **D0.5 关联与编排基础** | 服务端生成/恢复 ID；Attempt↔Decision 关联；幂等/重试/并发/部分失败恢复；只读聚合 + 必要命令 API；**本批立两项 ADR：Gate 不可变性、禁止自审** | 连续两次创建不产生两个 Decision；Gate 成功 Release 失败后重试恢复原对象；生产发布自审被 409 拒绝 |
| **D1 可信证据与行为身份** | BehaviorManifest；Full/Sample 证据分级；Dataset Manifest 与历史恢复；逐题三源归因；INCONCLUSIVE 处置 | 新 Full Gate 绑定 Full 集；Sample Run 不可入 Release；模型/prompt 变化触发新 Attempt |
| **D2 评测集与基线治理** | Git-backed Dataset Version；历史可比性修复；基线分类/切换/审计 | V1→V2 后历史 V1/V1 可比、V1/V2 不可比；不可恢复 fail-closed |
| **D3 自动证据流转** | 可信 Artifact；Deployment↔Run 关联；Verified Provenance；Scorecard 时间语义 | 不因 DEPLOYED 认定所有关联 Run 可信 |
| **D4 持续质量闭环** | 线上问题收集；人工复核后回灌（不把模型输出当真值）；回归与趋势 | 线上问题沉淀为回归题并在门禁拦住 |

**最小完整产品闭环（冻结后第一个端到端验收场景）**：

1. 新 Agent 制品进入平台 → 系统识别 Candidate（用户不拼 ID）；
2. 执行正式 Full Dataset 评测 → 记录实际配置、数据集版本、执行范围、评分与基线；
3. 形成质量 Gate → PASS/FAIL/INCONCLUSIVE + 可追溯依据；
4. 提交生产发布审批 → 发起人与审批人分离、审批绑定 Gate；
5. 发布到目标环境 → 记录制品、环境、Release、Deployment 与结果；
6. 回看完整发布历史 → 从 Candidate 一路追溯到评测、审批、部署与原始证据。

## 8. 指标与验收

沿用 v3 §10/§11：决策时间 P50/P95、人工操作数、数据搬运次数（目标 0）、自动关联成功率/人工补录率、用户正确解释三态比例（可用性测试，"3 秒"非 KPI）、必需证据完整且可验证比例、有效/误/漏拦截、风险接受后结果、问题处置 P50/P95、评测集健康度。

## 9. 代码基线（本轮核对）

- `orchestrator.py:53-62,142-158`：`_SETTINGS_WHITELIST` 7 项、RunFingerprint 非完整行为身份 → §5 BehaviorManifest。
- `orchestrator.snapshot()`：`dataset_sha256` / `case_count` / `case_order_hash` 已固化，无全集等级标记 → §3 Full/Sample。
- `release_gate_router.py:163-194` + `release_gate_service.py:694-737`：approve/accept-risk 未校验发起人与审批人不同 → §4 禁止自审。
- `release_gate_service.py:23-29,216-222,240-245`：Gate 绑定 environment、幂等键与 DO UPDATE 覆盖 → §2.3 / §5。
- `evaluation_router.py:220-235`：compare 九项可比性校验 → §3.3。
- `authorization.py:49-100`：三角色、七能力码全在 admin → §6 权限边界。

## 10. 冻结条件与明确不做

冻结前确认（不阻断 D0）：① Candidate ID 规范化 hash 算法与版本；② 两项后端契约变更（Gate 不可变性、禁止自审）在 D0.5 前完成 ADR；③ Git-backed Dataset 不可恢复 SOP（D2 前）。

明确不做：候选业务表取代实体；改 P0～P3 不变量；自动发布/回滚/灰度；在线评测与采样成本治理；多级审批流；独立 Portal；PDF/Excel 导出；复杂 Label 管理；把任务角色当权限角色；本轮精细视觉美化。
