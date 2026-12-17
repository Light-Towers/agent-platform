# Plan：Agent 发布质量保障（Agent Release Assurance）产品重构 — 2026-12-17（v2 审核修订版）

> 类型：Plan（怎么做）。依赖 Spec：`docs/specs/spec-evaluation-integration-2026-12-04.md`（P1）、`docs/specs/spec-agent-quality-governance-2026-12-07.md`（P2）、`docs/specs/spec-release-management-2026-12-07.md`（P3）。
> 审计基准：`main` HEAD `86b84d826024`（2026-12-17 Merge company baseline snapshot），与 GitHub `Light-Towers/agent-platform` 当前 main 一致。
> 审核对象：本文件 v1，Blob `e7c77425ccea22340d4ea9a43fe97bef8404adf6`；审核结论"有条件通过"，提出 4 项 P0 + 3 项 P1 + 3 项工程细节。本 v2 逐条收口。
> 分支：`feat/agent-release-assurance-2026-12-17`。
> 定位：**产品组织方式重构，不是领域模型重写**。以 P0～P3 冻结成果为基础，改变用户围绕"一次发布决策"组织信息的方式，不重新制造质量判决和发布状态机。
> v2 变更摘要：新增 Candidate / Attempt / Release Decision 三层身份映射（P0-1）；C1 从"普通 bugfix"升级为"需 Spec 审查的历史恢复机制 + 实现缺陷"双路径（P0-2）；候选身份区分 ArtifactIdentity 与 BehaviorIdentity=RunFingerprint（P0-3）；D0 增加系统内部 ID 生成职责（P0-4）；补 Candidate 查询接口契约、D1 三源数据、权限按现有三角色、Scorecard 时间语义。

## 0. 设计纪律

1. **产品层聚合，领域层不合并**。用户在一个决策对象上完成发布判断；后端 Evaluation / Gate / Approval / Release 继续保持独立生命周期、证据来源、权限与一致性约束。禁止新建一张"大而全候选表"取代它们。
2. **界面服从已冻结的领域模型**。不得为界面统一改写 Gate 判决不可变、风险接受非 PASS、幂等键、审计 append-only 等不变量。
3. **代码事实优先于方案设想**。能力标注"代码已支持 / 部分支持 / 需新增 / 设计冲突"。
4. **先只读聚合，后写路径**。D0.1 用现有 API 前端原型，D0.2 补只读聚合接口；不新增业务表。
5. **三层治理独立**：执行层（Agent 能不能跑）／质量层（表现是否有可验证证据）／治理层（谁基于什么证据批准了哪个版本、部署到哪）。用户沿一个发布候选贯通理解，但三层不互相覆盖。

## 1. 价值定位与命名

对外概念统一为 **Agent 发布质量保障（Agent Release Assurance）**，不再以"评测管理 / 质量治理 / 发布管理"三个后台名词组织入口。它回答：**我准备发布的这个 Agent 版本，经过了什么验证，发现了什么风险，谁做了什么决策，最终发布到了哪里？**

| 问题 | 用户意图 | 对应领域能力 |
|---|---|---|
| Q1 改了什么 | 确认发布身份 | Artifact 指纹 + 行为指纹 + 环境 + Profile |
| Q2 变好了还是变差了 | 验证效果 | Evaluation Run / Compare / 逐题证据 |
| Q3 能不能发 | 放行决策 | Gate 判决 / Approval / Release 状态机 |

## 2. 矛盾裁定表

| # | 争议点 | 裁定（v2） | 理由 |
|---|---|---|---|
| C1 | 旧数据集版本分数不可比 | **双路径**：① "历史 V1/V1 被当前 golden 误伤"是实现缺陷，修可比性判定；② "历史 Dataset 内容恢复与版本管理"是新增机制，**须立 Spec/ADR 审查，不得借 bugfix 名义绕过** | `evaluation_router.py:183-191,220-235` 不只比对 SHA256，还要求 `expected_case_ids` / `expected_scored_ids` 等于当前 golden；`orchestrator.snapshot()` 只固化摘要不存题目内容，P1 Spec §3/§4 明确真值在 git、不做平台 Dataset CRUD |
| C2 | 把放行结论写进候选身份 | **推翻**。审批属独立业务决策维度 | `QualityDecision ≠ BusinessApproval ≠ ReleaseStatus` |
| C3 | 版本身份全部自动采集 | **两阶段**：当前从 Gate / Run 回填；后续接可信 CI/CD。不取消后端校验，前端 SHA 不作可信来源 | 记录指纹 ≠ 可信获取 |
| C4 | 发布结果自动回填 Scorecard | **补可信链**：必须经 Verified Provenance，不能因 DEPLOYED 认定关联 Run 有效 | `build_scorecard()` 有 `provenance='VERIFIED'` 门槛 |
| C5 | 页面数量问题 | 修正是三个业务入口 + 工作台；真问题是跨上下文手工关联 | — |
| C6 | 聚合被误读为合并 | **禁止领域合并**，聚合为只读视图层 | 保持 P0～P3 冻结成果 |
| C7 | 对比能力缺失 | 后端 `compare` 已有九项可比性校验；缺的是前端呈现与题目证据接口 | — |
| C8 | 拦截次数衡量成功 | 须同时看有效 / 误 / 漏拦截 | — |
| C9 | 一页 = 权限解决 | **不成立**。按 capability 字段级裁剪；且当前无四类业务角色（见 §8） | `authorization.py` 仅 admin/editor/viewer |
| C10 | 一个候选多 Attempt 可共用 release_id | **推翻**。新 Attempt 必须新建 release_id；Gate 幂等键 `(tenant, release_id, profile, fingerprint)` 下换 fingerprint 会 409，Release 幂等键 `(tenant, release_id, environment)` 下 artifact/gate 不一致拒绝静默复用 | `release_gate_service.py:216-222`、`release_service.py:251-259` |
| C11 | 候选身份只看三件套 | **补充**行为身份 `RunFingerprint`；配置/prompt 变化未必改变 Artifact，但必须新 Attempt、重新 Gate，不沿用旧 PASS | `orchestrator._fingerprints()` 的 `settings` 子集与 `config_fingerprint` 服务端生成 |

## 3. 核心对象与身份映射（P0-1 / P0-3）

### 3.1 三类身份，两类指纹

- **ArtifactIdentity（发布制品身份）** = `(GitRev, ImageDigest, ConfigVersion)`。决定"发的是什么制品"。
- **BehaviorIdentity（行为配置身份）** = `RunFingerprint`（服务端生成，纳入 git_rev / settings 子集 / dataset_sha256 / dataset_version / evaluator_version / agent_version / image_digest / policy_hash / parser_version / timeout_minutes）。决定"这次评测实际测的是哪套行为配置"。
- **候选（Release Candidate）** 是上述两类身份 + Environment + Profile 的**产品视图**，不是新表。它相对稳定；行为配置变化但 Artifact 未变 → **新 Attempt**（重新评测、重新建 Gate，不沿用旧 PASS）；Artifact 变化 → **新 Candidate**。

### 3.2 三层 ID 职责与唯一映射（P0-1 核心裁定）

| 对象 | 身份来源 | 生命周期 | 复用规则 |
|---|---|---|---|
| Candidate | ArtifactIdentity + Environment + Profile（规范化哈希，服务端计算） | 相对稳定 | 同身份复用；不落库，由规范化身份计算或查询视图标识 |
| Attempt | `(Candidate, RunID, BaselineRunID, DatasetVersion, RunFingerprint)` | 每次评测独立 | 每次评测新建；不覆盖旧 Attempt |
| Release Decision | `release_id`（业务 ID）+ GateID + ApprovalID + ReleaseID | 每次准入决策独立 | **每个 Attempt 对应独立 release_id，禁止复用**；旧 Gate/Approval/Release 完整保留 |

强制规则：

1. 候选可有多个 Attempt；每个 Attempt 最多一个**当前有效** Gate。
2. 每个 Attempt 独立 Release Decision ID；新 Attempt 不得复用旧 `release_id`（否则 Gate 409：`release_id 已绑定另一份候选指纹`）。
3. `create_release` 对同幂等键 artifact_hash / gate_id / gate_fingerprint 不一致直接拒绝（代码已实现，界面不得诱导触发）。
4. 新 Attempt 不得覆盖旧 Attempt 的质量结论；失败记录永久保留。
5. 审批理由修改不改变任何身份（C2）。

本层映射是**应用层规则**，不新增三张同名数据库表；Candidate ID 由服务端按规范化身份计算并绑定多租户，Attempt / Release Decision 通过现有 RunID / GateID / release_id 关联表达。

### 3.3 核心关系图（产品聚合关系，非数据库表）

```text
ArtifactIdentity ─┐
BehaviorIdentity ─┼─> Release Candidate (产品视图, 服务端规范化身份)
Environment/Profile┘         │
                             ├── Attempt 1 ─ Run-001 ─ Baseline-001 ─ Compare-001
                             │       └─ Gate-001 ─ Approval-001 ─ Release Decision-001 (release_id-A)
                             │                                      └─ Deployment + Audit
                             └── Attempt 2 ─ Run-002 ─ Baseline-001 ─ Compare-002
                                     └─ Gate-002 ─ Approval-002 ─ Release Decision-002 (release_id-B)
                                                                    └─ Deployment + Audit
```

### 3.4 T1：基线归属（维持 v1 裁定）

基线属 Attempt 的对比上下文，**不属候选身份**。换基线 = 新 Attempt（须重新建 Gate / 重新判定 / 留审计），不是新候选。四类基线语义见 §8.2。

### 3.5 T2：C1 双路径修订

- **路径一（实现缺陷，D2 修）**：可比性判定从"等于当前 golden"改为"由两次 Run 自身的 dataset 身份决定 + 原版本恢复的完整样本集校验"。修后 V1/V1 恢复可比、V1/V2 不可比；不改状态机/判决枚举/不变量。
- **路径二（新增机制，须 Spec/ADR）**：历史 Dataset 内容恢复与版本管理。P1 Spec 已冻结"真值在 git"——采用 **Git-backed Dataset Version**：版本由 `git_rev + path + sha256 + case_order_hash` 索引，题目内容从对应 Git revision 恢复；Git 对象不可恢复、内容 hash 不匹配、版本缺失分别 fail-closed，返回明确"不可恢复"状态，不假装历史可复现。
- 历史 V1 的详情（题目原文、期望结果）查看时**必须取 V1 内容**，不得随当前 golden 变化（P1-2）。
- 不同 Dataset Version 不允许直接 Compare；`expected_scored_ids` 由恢复出的版本内容重新计算，不取当前工作区。

### 3.6 身份变化规则（修订）

| 场景 | 新候选 | 新 Attempt | 说明 |
|---|---|---|---|
| 相同 Artifact/环境/Profile，重复评测 | 否 | 是 | 历史不覆盖 |
| GitRev / ImageDigest / ConfigVersion 变化 | 是 | 是 | Artifact 不同 |
| 环境或 Profile 变化 | 是 | 是 | 身份维度不同 |
| Prompt / 模型参数 / 路由策略 / RAG / Skill / 工具配置变化，但 Artifact 未变 | 否 | 是 | **P0-3**：RunFingerprint 变化，必须重新评测与准入，禁止沿用旧 PASS |
| 评测集版本变化 | 否 | 是 | 尺子变化，旧分数不跨版本比 |
| 更换对照基线 | 否 | 是 | T1，须重新准入 |
| 修改审批理由 | 否 | 否 | C2，不改任何身份 |

## 4. 决策详情信息架构（D0 目标形态）

1. **顶部三维结论区**（硬隔离）：质量判决（五态人话，INCONCLUSIVE 不得折叠成红色"不通过"）／业务决策（APPROVED / ACCEPTED_WITH_RISK / REJECTED，风险接受显式标注"不改变质量判决"）／发布状态（READY 明确为"已满足业务授权前置，尚未授权/部署"）。
2. **Q2 三层对比区**：L1 决策结论；L2 指标变化；L3 逐题归因（输入 / 期望 / 实际输出 / 评分依据 / 状态 / Trace）。L3 的数据来自三个源：Dataset Version 提供输入与期望、Case/Score 提供实际输出与评分、Langfuse Trace 提供执行链（P1-2）；`forensic_snapshot` 只含 planner/model/capability/runtime/config_hash，**不含题目原文**，不得当作题目快照。
3. **证据链时间线**：Run → Gate → Approval → Release → Deployment → Audit，只读聚合。
4. **审批历史与当前生效审批分别展示**（工程细节 2）：显示当前生效审批、历史审批、是否失效、失效原因、Release 绑定的 ApprovalID。后端 validate 取最新 approval，界面不得让用户把旧 APPROVED 当成当前授权。
5. **证据状态枚举**（工程细节 1）：关联链路可不完整，用 `已关联 / 待生成 / 不适用 / 关联失败 / 无法验证` 五态表达，严格区分"没有发生"与"系统没有找到"。缺环不阻断 Candidate 展示，但对应结论标 INCONCLUSIVE/不可验证。
6. **技术详情**：关键指纹（Dataset SHA256、Candidate Fingerprint、Image Digest、Config Version、Evaluator Version、Policy Hash、Deployment Provenance）默认展示**短值 + 人话解释 + 复制按钮**，点击展开完整值；原始 JSON 放高级折叠区，不全藏（工程细节 3）。

## 5. 冻结不变量与禁止修改边界

- Gate PASS / FAIL / INCONCLUSIVE / ERROR 不可被人工审批改写；ACCEPTED_WITH_RISK 不修改 Gate 判决；ERROR Gate 不得风险接受。
- Approval 状态与 Gate 独立；非 PASS 不得 APPROVED；Approval 时间不得早于 Gate 判决；必须与 Gate 判决和证据绑定。
- Gate Candidate Fingerprint 必须与 Release 绑定一致；Authorize 按 Release → Gate 加锁重校；Approval ID 变化须重新 Validate。
- 幂等键 `(tenant, release_id, profile, candidate_fingerprint)` / `(tenant, release_id, environment)`；同 release 指纹变化 409；artifact/gate 不一致拒绝静默复用。
- 审计 append-only；Profile 绑定候选 Run 真实 Profile；部署/回滚只记录事实。
- `scorecard` 只统计 `COMPLETED & evidence COMPLETE & provenance=VERIFIED`，环境来自 scope。
- C1 路径一只改"可比性判定取两次 Run 自身身份"，不触碰以上任何一条；路径二走 Spec/ADR。

## 6. API 复用清单与缺口（P1-1 / P1-2）

**代码已支持**：`/evaluations` 系列（列表/详情/cases/scores/gate/compare/baseline/cancel）；`/quality/release-gates` 系列（列表/详情/evidence/approvals/approve/accept-risk/replay/scorecards/trends/environments/compare）；`/releases` 生命周期 + deployment-result + rollback-intent + audit。

**部分支持**：`evaluation_cases.output` / `forensic_snapshot` 已存但无题目模型；Release 的 git_rev/image_digest/config_version 已从 Gate 回填但未接可信 CI/CD；`replay` 后端已有、`web/src/api/quality.ts` 未封装。

**需新增**：

- **D0.1 前端原型**：用现有 API，限定在明确选择的 Run/Gate/Release 上验证信息架构；不把分页第一页当完整历史。
- **D0.2 只读聚合接口**（不新增业务表）：
  - `GET /release-assurance/candidates`（按身份筛选，分页）
  - `GET /release-assurance/candidates/{candidate_id}` 聚合结构：
    ```text
    Candidate { identity, attempts:[
      { evaluation, baseline, compare, gate { approvals[] } }
    ], releases:[ { artifact, deployments[], audit[] } ] }
    ```
  - 必须明确：Candidate ID 规范化规则与 hash 算法版本、多租户隔离、分页参数与上限、历史数据兼容、不完整关联表达（§4.5）、查询时数据一致性口径。候选 ID 服务端按规范化身份计算，不让前端拼多个分页列表冒充完整历史。
- **D1 三源只读接口**：Dataset Version 内容（Git-backed）、逐题 Case/Score 证据、Langfuse Trace 跳转；历史 Run 详情按原 Dataset Version 取内容。
- **D2**：Git-backed Dataset Version 索引与内容读取；历史可比性修复；基线管理（见 §8.2）。
- **D3**：Verified Provenance 关联（Deployment ↔ Run），Scorecard 更新。

## 7. 分期实施（D0～D4，v2 调整）

| 阶段 | 目标 | 前端独立度 | 后端工作 | 验收 |
|---|---|---|---|---|
| **D0 决策工作台** | 先低 fidelity 原型 + 真实数据验证；候选详情聚合；三维结论分离；完整时间线；系统自动生成内部 ID，用户零搬运 | 中（D0.1 现有 API 原型 → D0.2 聚合接口） | D0.2 只读聚合 API；不新增业务表 | 一页答 Q1/Q2/Q3；三维结论不混；用户零 ID 输入；按 capability 裁剪；部分 403 不整页失败 |
| **D1 证据可归因** | 三层对比；逐题三源归因；错误/失败/评分不确定区分 | 中 | 三源只读接口；核对 `forensic_snapshot` 非题目源 | 任一分数可下钻到原题与 Trace；历史 Run 看到原版本题目 |
| **D2 评测集版本化** | **Git-backed Dataset Version 优先**；版本不可变；历史按原版本复现；路径一可比性修复 + 路径二 Spec/ADR；基线管理 | 低 | Dataset 版本索引/读取；compare 恢复原版本样本集；基线管理 | V1 升级 V2 后历史 V1/V1 仍可比、V1/V2 不可比；不可恢复 fail-closed；历史不可篡改 |
| **D3 自动证据流转** | 服务端自动关联 Run/Compare/Gate；Artifact 可信来源；Verified Provenance；Scorecard；发布后审计链 | 低 | 可信身份；Deployment↔Run 可信关联；时间语义（§8.5） | 不能因 DEPLOYED 认定所有关联 Run 可信；缺链 fail-closed |
| **D4 持续质量治理** | Badcase 收集/复核/回灌/回归/趋势 | 低 | Badcase 与持续评测机制 | 线上问题沉淀为回归题并在下次门禁拦住 |

**P0-4 的 D0 硬约束**：用户只选择候选与 Attempt；系统负责创建/恢复 Gate 关联、获取 Compare、获取 Artifact、**生成唯一 release_id**、关联现有审批与发布。所有有副作用的操作仍走后端原有 API 与权限校验。目标是消灭**用户的数据搬运**，不是消灭系统内部 ID。

D0 的低保真信息架构（哪个结论最重要、哪些证据优先、哪些操作受限、什么状态告警）是产品本身，先做原型与真实数据验证；精细视觉美化仍统一后置。

## 8. 必须保留的业务边界

1. **多 Attempt 与幂等**：见 §3.2 五条强制规则；新 Attempt 独立 release_id，旧结论永久保留。
2. **基线四类语义**：当前生产版本 / 上次通过准入版本 / 人工认可基线 / 数据集升级后重测基线。详情页写明"本次对比基线是哪个版本、哪次 Run、哪个 Dataset Version、为什么"；切换留审计。`is_baseline` 单字段不足，D2 补基线管理。
3. **缺失证据 ≠ 质量不合格**：五态人话分离；INCONCLUSIVE 多种成因分别给处置入口；证据状态五值见 §4.5。
4. **发布后观察属 D4**：P3 明确不做自动灰度/部署/回滚/在线 Trace 反馈。
5. **权限按现有模型**（P1-3 修订）：`authorization.py` 当前只有 `admin / editor / viewer` 三角色，七个能力码（`evaluation.view`、`release_gate.approve`、`release_gate.accept_risk`、`release.view`、`release.deploy`、`release.deployment_callback`、`release.rollback`）全部仅 admin 持有；**不引入未批准的开发/质量/业务/审计四类角色假设**。D0 保持现有权限不变；角色与 capability 映射属后续权限专项。注意 Gate 读取接口依赖 `evaluation.view`——若未来某角色有 `release_gate.accept_risk` 但无 `evaluation.view`，将无法读取 Gate 详情，须在权限专项中解决。聚合页按 capability 字段裁剪；任一子接口 403 只隐藏对应字段，不整页失败；不得前端绕过后端校验。
6. **Scorecard 时间语义**（P1-4）：离线评测质量趋势用 Run 创建时间；发布成功率用 Release/Deployment 完成时间；上线版本质量表现用 Deployment 生效时间 + 对应可信评测；回滚率用 Rollback 完成时间。不得把 Scorecard 的离线评测统计解释成线上运行质量。
7. **审批历史**：见 §4.4；当前生效审批与历史审批分离展示。

## 9. 衡量指标（治本验收）

| 指标 | 口径 |
|---|---|
| 决策时间 | 发起候选到完成发布决策的 P50 / P95 |
| 页面跳转 | 完成一次决策所需页面数与跨页面操作数 |
| 数据搬运 | 人工输入 ID / 复制版本信息次数（目标 0） |
| 可回答性 | 用户能否准确说明判决及证据来源（"3 秒"为可用性目标非生产 KPI） |
| 证据完整性 | 必需证据完整且可验证的比例 |
| 准入有效性 | 有效拦截 / 误拦截 / 漏拦截同时统计，不以拦截总量论成败 |
| 风险接受 | 次数、原因、审批人及后续结果 |
| 评测集健康度 | 题目版本覆盖率、逐题证据完整率、标注质量 |

## 10. 冻结条件与两扇门

本 Plan 经 v2 收口 P0/P1 后可冻结。仍保留两扇业务确认门（不影响 D0.1 原型）：

1. **Candidate ID 规范化规则**（P0-2 衍生）：服务端按身份计算 ID 的 hash 算法与版本、多租户隔离、历史兼容口径，须在 D0.2 实现前定稿。
2. **Git-backed Dataset 可恢复性承诺**（C1 路径二）：历史 Git revision 不可恢复时的 fail-closed 文案与 SOP，须在 D2 立 Spec/ADR 时确认。

D0.1 不受两门影响，可先行。

## 11. 明确不做

- 不新增"候选"业务表取代现有实体；不改 P0～P3 冻结不变量。
- 不实现自动发布 / 自动回滚 / 自动灰度决策。
- 不在 D0～D2 引入在线 Trace 采样、用户反馈、Badcase 回灌（属 D4）。
- 不为界面统一造第二套评分器或质量门禁。
- 不在本轮做精细视觉美化（低保真信息架构验证属 D0，见 §7）。
- 不引入未批准的四类业务角色（见 §8.5）。
