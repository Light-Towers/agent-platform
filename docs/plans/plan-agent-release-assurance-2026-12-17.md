# Plan：Agent 发布质量保障（Agent Release Assurance）产品重构 — 2026-12-17

> 类型：Plan（怎么做）。依赖 Spec：`docs/specs/spec-agent-quality-governance-2026-12-07.md`（P2）、`docs/specs/spec-release-management-2026-12-07.md`（P3）、`docs/specs/spec-evaluation-integration-2026-12-04.md`（P1）。
> 审计基准：`main` HEAD `86b84d826024`（2026-12-17 Merge company baseline snapshot），工作区干净、与 GitHub `Light-Towers/agent-platform` 当前 main 一致。
> 分支：`feat/agent-release-assurance-2026-12-17`。
> 定位：**产品组织方式重构，不是领域模型重写**。以 P0～P3 冻结成果为基础，改变用户围绕"一次发布决策"组织信息的方式，不重新制造质量判决和发布状态机。

## 0. 本 Plan 的由来与设计纪律

两轮产品方案（产品层聚合、"发布候选"一等对象、三个决策问题、评测集是尺子、消灭数据搬运）经代码一致性审计后，发现方案与现有后端在对象边界、数据集版本语义、审批/发布状态上存在差异。本 Plan 先裁定矛盾，再给落地分期。

四条纪律：

1. **产品层聚合，领域层不合并**。用户在一个决策对象上完成发布判断；后端 Evaluation / Gate / Approval / Release 继续保持独立生命周期、证据来源、权限与一致性约束。禁止新建一张"大而全候选表"取代它们。
2. **界面服从已冻结的领域模型**。不得为界面统一改写 Gate 判决不可变、风险接受非 PASS、幂等键、审计 append-only 等不变量。
3. **代码事实优先于方案设想**。下文每条能力标注"代码已支持 / 部分支持 / 需新增 / 设计冲突"，不把设想误判为已有能力。
4. **先只读聚合，后写路径**。D0 先用现有 API 前端聚合，不新增 DB 表；需要长期化的聚合再评只读 Overview API。

## 1. 价值定位与命名

对外概念统一为 **Agent 发布质量保障（Agent Release Assurance）**，不再以"评测管理 / 质量治理 / 发布管理"三个后台名词组织入口。

它要回答用户一个问题：**我准备发布的这个 Agent 版本，经过了什么验证，发现了什么风险，谁做了什么决策，最终发布到了哪里？**

三个决策问题作为信息架构主线：

| 问题 | 用户意图 | 对应领域能力 |
|---|---|---|
| Q1 改了什么 | 确认发布身份 | Artifact 指纹（GitRev / ImageDigest / ConfigVersion）+ 环境 + Profile |
| Q2 变好了还是变差了 | 验证效果 | Evaluation Run / Compare / 逐题证据 |
| Q3 能不能发 | 放行决策 | Gate 判决 / Approval / Release 状态机 |

## 2. 矛盾裁定表（本 Plan 的核心裁决）

| # | 争议点 | 裁定 | 理由 |
|---|---|---|---|
| C1 | "旧数据集版本分数不可比、需重跑"当作产品提示 | **推翻**。这是后端实现缺陷，须修语义：`Comparable(A,B) ⇒ Hash_A == Hash_B`，历史测量绑定原始版本、永远有效 | 当前 `evaluation_router.py:183-184,220-222` 用 `expected_sha256 = snapshot(load_golden())` 强制两侧等于"当前最新 golden.jsonl"，V1 时代两次可比 Run 在升级 V2 后被误判 INCONCLUSIVE。该断的是 V1/V2 跨版本比较，不是历史 V1 内部比较。定性为**修复实现偏离契约**（见 §5），不是契约变更 |
| C2 | "候选 = 版本 + 表现 + 放行结论"把审批写进身份 | **推翻**。放行结论/审批理由不属于候选身份，属独立业务决策维度 | 业务审批不得污染质量证据身份；对应 `QualityDecision ≠ BusinessApproval ≠ ReleaseStatus` |
| C3 | "版本身份全部自动采集、用户不填" | **修正为两阶段**：当前从已绑定 Gate / Run 自动回填，禁止手填；后续接可信 CI/CD 来源。不取消后端身份校验，前端 SHA 不得作为可信来源 | 系统记录指纹 ≠ 能从 CI/CD 可信获取 |
| C4 | "发布结果自动回填 Scorecard" | **补充可信链**：不能因 Release = DEPLOYED 就认定关联 Run 有效；必须经 Verified Provenance 校验（Deployment ID / ImageDigest / ConfigVersion / Environment / Run 身份） | `build_scorecard()` 有 `d.provenance = 'VERIFIED'` 门槛，Release Management 当前未自动建立该关联 |
| C5 | "四张页面对应四个后端服务" | **修正是三个业务入口**（EvaluationView / QualityView / ReleaseView + 工作台）。真正问题是跨上下文手工关联，不是页面数量 | 主三条线各自独立 API，工作台只是任务中心 |
| C6 | "产品层聚合"被误读为"领域合并" | **明确禁止领域合并**。聚合是只读视图层，不改实体、表、状态机 | 保持 P0～P3 冻结成果 |
| C7 | Q2"对比展示远远不够"被读成"对比能力缺失" | **澄清**：后端 `compare` 已有九项可比性前置校验（同 dataset_sha256 / evaluator_version / profile、均 COMPLETED、evidence COMPLETE、样本集一致、逐题 Score 完整、metric_version 一致、外部评分持久化、无执行错误）。缺的是前端呈现与题目证据详情 API | 先证明可比、再判退化，后端地基已严 |
| C8 | 用"拦截次数"衡量成功 | **修正**：须同时看有效拦截 / 误拦截 / 漏拦截；误报变多会降低门禁信任 | — |
| C9 | D0 聚合页把全部操作放一页 = 权限解决 | **不成立**。一个页面不代表一个权限边界，按 capability 字段级裁剪视图；后端既有权限校验不变 | 开发/质量/业务/审计角色边界见 §8 |

## 3. 核心对象：Release Candidate（产品聚合，非领域实体）

### 3.1 定义

**在一次发布决策上下文中，以确定的发布制品身份和评测证据形成的不可变决策视图。** 它不是新表、不是 Run 别名、不是"版本记录"。

- **候选身份（不可变钉子）**：`Artifact = (GitRev, ImageDigest, ConfigVersion)` + `Environment` + `Profile`。
- **一次准入决策**：绑定某个 Gate 及其 Candidate Run / Baseline Run / Compare Result / Candidate Fingerprint（全部来自现有字段，不新建）。
- **一次发布**：绑定 Gate / Approval / Release，沿用现有状态机。

### 3.2 两个关键裁定（回应审计中遗留的两处张力）

**T1：基线是否属于候选身份？—— 不属于。**

基线是"评测尝试（Evaluation Attempt）"的对比上下文，不是身份维度。一个候选下可挂多次评测尝试，每次尝试绑定自己的 Run + Baseline + Compare + 证据。换基线 = 在该候选下新建一次尝试，**不是新候选**；但由于 Gate 消费具体尝试的 Compare 证据，换基线会改变证据绑定，须重新建 Gate / 重新判定，并留审计记录。

这样统一了审计里看似冲突的两条规则（"换基线形成新候选" vs "一个候选关联多个 Run、基线独立管理"）：身份稳定由 Artifact 决定，可比性变化由 Attempt 承载。

- **T1 判据（唯一键）**：候选身份 = `(GitRev, ImageDigest, ConfigVersion, Environment, Profile)`；Attempt 身份 = `(候选身份, RunID, BaselineRunID, DatasetVersion)`。

**T2：修 compare 语义的定性 —— 修复实现偏离契约，不是契约变更。**

现有 Spec 的不变量本就要求 Comparable 由两侧数据集身份决定；当前代码多绑了"当前 golden.jsonl"是实现错误。修完后：V1-V1 历史比较恢复可比；V1/V2 不跨版本比较；不改状态机、不改判决枚举、不改任何冻结不变量 ⇒ 不触发 Spec/ADR 变更流程，可在 D2 直接修，但须补历史可比性回归测试（见 §7 D2）。

### 3.3 身份变化规则

| 场景 | 是否新候选 | 说明 |
|---|---|---|
| 相同 Artifact / 环境 / Profile，重复评测 | 否 | 形成新的 Attempt，不覆盖历史 |
| 代码 / 镜像 Digest / 配置版本变化 | 是 | Artifact 不同 |
| 环境或 Profile 变化 | 是 | 身份维度不同 |
| 评测集版本变化 | 否（候选身份不变）；须新 Attempt | 数据尺子变化，旧分数不跨版本比 |
| 更换对照基线 | 否（候选身份不变）；须新 Attempt + 重新准入 | T1 裁定 |
| 修改审批理由 | 否 | C2：审批不改质量身份 |
| 第一次评测 FAIL，调 Prompt 后第二次 PASS | 同候选下两个 Attempt，失败记录保留不可覆盖 | 注意"调 Prompt"若改变配置指纹则另起候选 |

## 4. 决策详情信息架构（D0 目标形态）

一个候选详情页，完整故事一条时间线：

1. **顶部三维结论区**（硬隔离，禁止合并）：
   - 质量判决：`PASS / FAIL / INCONCLUSIVE / ERROR / PENDING`，人话分别为 验证通过 / 发现质量退化 / 证据不足无法判断 / 验证执行异常 / 尚未完成。**INCONCLUSIVE 不得折叠成红色"不通过"**——样本不全、基线缺失、证据不可验证、部署身份不可信的处置方式各不相同。
   - 业务决策：`APPROVED / ACCEPTED_WITH_RISK / REJECTED`，风险接受须显式标注"这是人的商业决定，不改变质量判决"，并展示审批人/时间/理由。
   - 发布状态：`READY / AUTHORIZED / DEPLOYED / ...`，READY 明确为"已满足业务授权前置，尚未授权/部署"。
2. **Q2 三层对比区**（聚合分数回答"发生了什么"，逐题证据回答"为什么"）：
   - L1 决策结论：整体表现、回归判定、必须关注项数量；
   - L2 指标变化：基线 / 候选 / 差值；
   - L3 逐题归因：输入 / 期望 / 实际输出 / 评分依据 / 状态（错误/失败/评分不确定区分）/ Trace 下钻。L3 依赖新增只读证据接口（§6）。
3. **证据链时间线**：Run → Gate → Approval → Release → Deployment → 审计事件，来自现有对象的只读聚合。
4. **技术详情折叠**：原始 JSON 收进 `<details>`，不再前置。

## 5. 冻结不变量与禁止修改边界

以下来自 P2/P3 Spec，任何阶段不得改写：

- Gate 的 PASS / FAIL / INCONCLUSIVE / ERROR 不能被人工审批改写；ACCEPTED_WITH_RISK 不修改 Gate 判决；ERROR Gate 不得风险接受。
- Approval 状态与 Gate 独立保存；非 PASS 不得 APPROVED；Approval 时间不得早于 Gate 判决时间；Approval 必须与 Gate 判决和证据集合绑定。
- Gate Candidate Fingerprint 必须与 Release 绑定一致；Authorize 时按 Release → Gate 顺序加锁并重新校验；Approval ID 变化须重新 Validate。
- 幂等键 `(tenant_id, release_id, profile, candidate_fingerprint)` / `(tenant_id, release_id, environment)`；同 release 指纹变化返回 409。
- 审计 append-only，不提供 UPDATE / DELETE。
- Profile 必须绑定候选 Run 真实 Profile；client 不能指定更高 Profile 放大 PASS。
- 部署/回滚只记录事实，不自动决策、不自动回滚。
- `scorecard` 只统计 `run_status=COMPLETED & evidence_status=COMPLETE & provenance=VERIFIED`，环境来自 scope 不臆断。

C1 的 compare 修正限定在"可比性判定取两侧 run 自身 dataset_sha256"，不触碰上述任一不变量。

## 6. API 复用清单与缺口

**代码已支持（直接复用）**：

- `/evaluations`、`/evaluations/{id}`、`/cases`、`/scores`、`/gate`、`/evaluations/compare`、`/baseline`、`/cancel`
- `/quality/release-gates` 列表/详情/evidence/approvals、`/approve`、`/accept-risk`、`/scorecards`、`/trends`、`/environments/compare`、`{id}/replay`
- `/releases` CRUD 生命周期、`/deployment-result`、`/rollback-intent`、`/audit`

**部分支持**：

- `evaluation_cases.output` / `forensic_snapshot` 已存，但前端样本表未展示、API 未提供稳定题目详情模型（L3 归因需补）。
- Release 创建时 `git_rev` / `image_digest` / `config_version` 已从 Gate 回填（readonly），但未接可信 CI/CD 来源。
- `replay` 后端已实现，`web/src/api/quality.ts` 未封装。

**需新增**：

- 只读 `Candidate Overview` 聚合接口（D0 后期，前端先用现有 API 聚合）；
- 题目/评分证据详情只读接口（D1）；
- Dataset Version 只读清单与内容接口（D2）；
- 部署结果 → Verified Provenance → Scorecard 关联（D3）。

## 7. 分期实施（D0～D4）

| 阶段 | 目标 | 前端独立度 | 后端工作 | 验收 |
|---|---|---|---|---|
| **D0 决策工作台** | 候选详情页；聚合 Evaluation/Compare/Gate/Approval/Release；三维结论分离；历史时间线；"从已有对象关系自动带入" | 高（先用现有 API） | 暂不新增表；后期只读 Overview API | 一页可答 Q1/Q2/Q3；三维结论不混；零手工搬 ID；权限按字段裁剪 |
| **D1 证据可归因** | 三层对比；逐题输入/期望/实际/评分依据/Trace；错误/失败/评分不确定区分 | 中 | 补题目与评分证据只读接口；核对 `forensic_snapshot` 内容 | 任一分数可下钻到具体题；MATCH/DECISION_MISMATCH 等 replay 结果可呈现 |
| **D2 评测集版本化** | Dataset / Dataset Version / Run / Evidence 四对象；版本不可变；历史按原版本复现；修 C1 可比性；基线版本管理 | 低 | Dataset Version 模型；`compare` 语义修正（定位为 bugfix）；基线管理 | V1/V2 升级后历史 V1-V1 比较仍可比、V1-V2 仍不可比；历史结果不可篡改 |
| **D3 自动证据流转** | 服务端自动关联 Run/Compare/Gate；Artifact 可信来源；Verified Provenance 关联；Scorecard 更新；发布后审计链 | 低 | 可信身份校验；Deployment↔Run 可信关联 | 不能因 DEPLOYED 自动认定所有关联 Run 可信；可信链缺一环节 fail-closed |
| **D4 持续质量治理** | Badcase 收集 / 人工复核 / 回灌评测集 / 回归自动执行 / 趋势与风险分析 | 低 | Badcase 与持续评测机制 | 线上问题沉淀为回归题并在下次门禁拦住 |

**前端样式统一后置**：D0～D4 只做功能与信息架构，视觉优化在全部功能完成后统一一轮。

## 8. 五个必须保留的业务边界

1. **一个候选可多次评测**：每次 Run 独立、不可覆盖；失败记录保留。关键配置/Artifact/证据变化须重建有效准入证据（T1 的 Attempt 承载）。
2. **基线语义四类**：当前生产版本 / 上次通过准入版本 / 人工认可基线 / 数据集升级后重测基线。详情页须写明"本次对比基线是哪个版本、哪次 Run、哪个 Dataset Version、为什么"，切换留审计。`is_baseline` 单字段不足以表达，D2 补基线管理。
3. **缺失证据 ≠ 质量不合格**：五状态人话分离（§4），INCONCLUSIVE 的多种成因分别给处置入口。
4. **发布后观察属 D4**：P3 明确不做自动灰度/部署/回滚/在线 Trace 反馈，不把"Badcase 回灌"当作当前能力或 D0～D2 范围。
5. **权限模型**：保留 `evaluation.view`、`release_gate.approve`、`release_gate.accept_risk`、`release.view`、`release.deploy`、`release.deployment_callback`、`release.rollback` 七个能力码；聚合页按角色字段级裁剪（开发看评测、质量审批、业务接受风险、审计只读），后端校验不放宽。

## 9. 衡量指标（治本验收）

| 指标 | 口径 |
|---|---|
| 决策时间 | 从发起候选到完成发布决策的 P50 / P95 |
| 页面跳转 | 完成一次决策所需页面数与跨页面操作数 |
| 数据搬运 | 人工输入 ID / 复制版本信息的次数（目标 0） |
| 可回答性 | 用户能否准确说明发布判决及其证据来源（可用性测试，"3 秒"仅作目标非 KPI） |
| 证据完整性 | 候选中必需证据完整且可验证的比例 |
| 准入有效性 | 有效拦截 / 误拦截 / 漏拦截三者同时统计，不以拦截总量论成败 |
| 风险接受 | 次数、原因、审批人及后续结果 |
| 评测集健康度 | 题目版本覆盖率、逐题证据完整率、标注质量 |

## 10. 开工前必须确认的两扇门

1. **T1（基线归属）**：本 Plan 已裁定基线属 Attempt 上下文、非候选身份。若业务要求"换基线即新候选"，D0 的唯一键与 D2 的基线管理均须返工——开工前确认一次。
2. **C1（compare 语义修正定性）**：本 Plan 定性为 bugfix（实现回归契约），故不触发 P2 Spec 变更流程；若审计认定为契约变更，须先立 Spec/ADR 再动 D2。D0/D1 不受此门影响，可先行。

## 11. 明确不做

- 不新增"候选"数据库表取代现有实体；不改任何 P0～P3 冻结不变量。
- 不实现自动发布 / 自动回滚 / 自动灰度决策。
- 不在 D0～D2 引入在线 Trace 采样、用户反馈、Badcase 回灌（属 D4）。
- 不为界面统一造第二套评分器或质量门禁。
- 本阶段不做样式美化。
