# Plan：Agent Release Assurance D0 — 工作台信息架构、页面交互与现有 API 集成（2026-12-18）

> 类型：Plan（怎么做）。前置：V1 后端已冻结（`docs/operations/release-assurance-v1-freeze-record-2026-12-18.md`）。
> 定位：把已冻结的后端可信闭环做成**可操作、可观察、可追溯**的产品页面。用户从一次 Run 一路追到最终 Deployment，不必读 API / 数据库。
> 设计原则（用户裁定）：① 复用现有 API 与实体，不新建重复领域模型；② 前端展示状态，不自己计算 Gate / Eligibility；③ Evidence / Replay / Approval 都能追溯到具体 Run；④ 失败状态解释原因，不只显示红色；⑤ UI 操作与后端权限、事务、审计一致。
> 当前状态：**方案稿（未实施）**。

## 1. 现状事实（调研结论，决定方案边界）

### 1.1 已有 API 足够覆盖 D0 主链

| 层 | 前端 API 模块 | 关键函数 | 后端端点 |
|---|---|---|---|
| 评测 | `web/src/api/evaluation.ts` | `listEvaluations` / `getEvaluation` / `getCases` / `getScores` / `getGate` / `compareEvaluations` / `setBaseline` | `GET /evaluations*`、`POST /evaluations/compare` 等（能力码 `evaluation.view`） |
| 质量 | `web/src/api/quality.ts` | `listReleaseGates` / `getReleaseGate` / `getGateEvidence` / `getGateApprovals` / `approveGate` / `evaluateReleaseGate` / `listScorecards` / `listTrends` / `compareEnvironments` | `GET/POST /quality/release-gates*`、`/quality/scorecards` 等（`evaluation.view`；approve 用 `release_gate.approve`） |
| 发布 | `web/src/api/release.ts` | `listReleases` / `createRelease` / `validateRelease` / `authorizeRelease` / `deployRelease` / `recordDeploymentResult` / `rollbackRelease` / `listReleaseAudit` | `/releases*`（`release.view` / `release.deploy` / `release.deployment_callback` / `release.rollback`） |

**唯一 API 缺口**：后端 `GET /quality/release-gates/{id}/replay`（只读复算）尚未封装到 `quality.ts`。D0 必须补 `replayGate(token, id)` 一个函数——这是"历史可验证性"在 UI 上的落点，不是新业务能力。

**没有也不需要**：Candidate 聚合端点。V1 的 Candidate 是产品视图（不建表、无独立 ID），D0 用"Artifact 身份 + Profile"在前端把 Run 聚合展示即可，不新增后端端点；跨环境通过现有 Release `environment` 字段区分。

### 1.2 已有页面与路由

- `QualityWorkbench.vue`（`/quality-workbench`）：只读任务中心，四类卡片（待处理 Gate / 最近评测 / 活跃 Release / 质量趋势），只跳转、不写操作。
- `EvaluationView.vue`（`/evaluations`、`/evaluations/:id`、`/evaluations/compare/:a/:b`）：建评测、看 Run/Case/Score/评测 Gate、对比、设 baseline、跳转到质量页建 Release Gate。
- `QualityView.vue`（`/quality`）：Gate 列表/详情、Evidence、Approval、Scorecard；仅 PASS 可审批；跳转到 `/releases?gate_id=...`。
- `ReleaseView.vue`（`/releases`）：建 Release、Validate/Authorize/Deploy/Rollback、部署结果登记、审计事件。
- 路由守卫按 `feature`/`anyFeature` 与 `session.hasFeature()`；菜单在 `App.vue` 的 `VIEW_LABELS` 与"质量与发布"分组。

### 1.3 前端约束（视觉门禁）

- 样式必须用 `.ry-card/.ry-table/.ry-btn/.ry-tag` 等标准类与 `tokens.css`；禁止硬编码色值/裸间距/非 400/500/600 字重（`check-tokens.mjs`）；
- 选中态复用全局 `.is-active`（`check-ui-consistency.mjs`）；
- 新路由需配 `feature`/`anyFeature`，`App.vue` 同步菜单与标题；
- 事件/健康字典与后端一致（`check-events.mjs`）；浏览器存储白名单仅 `auth.ts`/`theme.ts`，凭据头只在 `auth.ts` 装配。

## 2. D0 信息架构（五个核心页面能力）

不新增五个"独立页面文件"作为硬要求——按现有路由结构，落在**改造现有四页 + 强化工作台 + 补一个发布追踪详情视图**上。用户要的五个能力对应如下：

### 2.1 Run 列表与 Run 详情（改造 `EvaluationView.vue`）

- 列表：Run ID / 制品身份（GitRev/ImageDigest 短值）/ Profile / Dataset 版本+hash 短值 / 状态 / Gate 结论 / 时间；
- 详情：现有元数据 + 指标分数 + Case 明细（**只 success 计入有效执行**，skipped/error 区分显示并解释）+ 评测 Gate；
- 增加"发布追踪"入口：从该 Run 跳到绑定它的 Release Gate / Release（见 2.5）。

### 2.2 Gate 判决与 Evidence 证据详情（改造 `QualityView.vue`）

- Gate 详情顶部：判决（PASS/FAIL/INCONCLUSIVE/ERROR）+ **人话原因**（`reasons` 逐条展示，不只颜色）；
- Evidence 列表：类型 / 源表 / 源 ID / hash 短值；虚拟证据（POLICY/DEPLOYMENT）标注"含历史快照"；
- 不可解证据：缺快照显示 `LEGACY_UNVERIFIABLE`，明确"无法验证"而非"通过"。

### 2.3 Replay 历史复算结果（新增 UI 区块，复用 Gate 详情页）

- 在 Gate 详情加"复核判决"按钮 → 调 `replayGate()`；
- 结果卡：`stored_decision` / `replay_decision` / `verdict`（MATCH / DECISION_MISMATCH / EVIDENCE_INVALID / LEGACY_UNVERIFIABLE / POLICY_VERSION_MISMATCH / REPLAY_ERROR）+ 复算原因；
- 明确显示"复算基于历史快照，不读取当前 Policy/Registry"；失败状态给处置方向（见 §4）；
- 这是只读操作，不改变 Gate 判决。

### 2.4 Admin 审批操作与审批历史（改造 `QualityView.vue`）

- Gate PASS 时显示"批准发布"按钮 + 理由输入；审批人取服务端身份，不展示可编辑 actor 字段；
- 审批历史：actor / 时间 / 状态 / 理由 / Evidence Hash 短值；
- V1 规则说明：单 Admin、允许自审、无撤销状态机；历史记录只读。

### 2.5 Release 生命周期与审计（改造 `ReleaseView.vue`）

- Create（从 Gate 带入上下文）/ Validate / Authorize / Deploy / Rollback / 部署结果登记；
- 每一步显示前置条件与当前状态，失败显示 `status_reason`（如 `coverage invalid: ...`、`gate=FAIL approval=NONE`）；
- 审计事件时间线（复用 `Timeline.vue`）；
- **新增"发布追踪详情"视图**：以 release_id 为轴，一屏聚合 Run → Gate → Approval → Release → Deployment → Audit；提供从任一环节跳回 Run 详情的链接。这是用户"从一次 Run 追到最终 Deployment"的落点。

## 3. 任务驱动工作台（强化 `QualityWorkbench.vue`）

v4.x 设计过"待处理任务"层，但 V1 保持只读、不写操作：

| 卡片 | 数据来源 | 呈现 |
|---|---|---|
| 待评测 / 待处理质量 | `listEvaluations` + `listReleaseGates` | Gate `PENDING/INCONCLUSIVE`、Run 未完成；点进详情看原因 |
| 待审批 | `listReleaseGates` | Gate PASS 且无有效 Approval；一键跳到审批区 |
| 活跃发布 | `listReleases` | READY/AUTHORIZED/DEPLOYING/FAILED；显示下一步动作 |
| 质量趋势 | `listScorecards`/`listTrends` | 环境/Profile 维度；不解释成线上运行质量 |

**下一步建议**：每张卡片给出"当前可执行动作"和"当前不可执行原因"（如"缺 Coverage → 不可 READY"），由后端状态推导，前端只 mapping 文案，不自行计算资格。

## 4. 失败状态的解释（产品要求 4）

所有失败态必须给"原因 + 影响 + 下一步"，至少覆盖：

| 状态 | 解释 |
|---|---|
| Gate FAIL | 质量退化；列出退化指标/样本；不可审批 |
| INCONCLUSIVE | 证据不足或不可比；列出缺失证据类型；需补评测或证据 |
| Coverage Invalid | 缺 Case / skipped / hash 不匹配；显示具体 Case ID 集合差异 |
| Replay EVIDENCE_INVALID | 历史快照缺失/被篡改；不可作可信复算 |
| Deploy 被拒 | 授权后证据变化；显示变化字段；需重新 Validate/Authorize |
| Artifact 未验证 | provenance UNVERIFIED；需核对部署登记 |

## 5. API 集成清单（实施时的最小改动）

1. `web/src/api/quality.ts` 新增 `replayGate(token, gateId, fetchImpl?) → { verdict, stored_decision, replay_decision, replay_reasons }`，对应 `GET /quality/release-gates/{id}/replay`；
2. `web/src/api/release.ts` 新增 `getRelease(token, id)`（后端已有 `GET /releases/{id}`，前端缺封装），供发布追踪详情使用；
3. 其余复用现有函数，不改后端端点，不改 `schemas.py`；
4. 新路由/组件按 `feature` 复用现有 `evaluation.view` / `release.view`；不新增权限码。

## 6. 分期与验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| D0.1 | 补 `replayGate` / `getRelease` 前端封装 + Gate 详情 Replay 区块 + 失败状态解释文案 | 点击复核能显示 verdict 与原因；缺快照显示 LEGACY_UNVERIFIABLE；typecheck/lint 过 |
| D0.2 | 强化 Workbench 四类卡片 + 下一步建议；Run 详情增加发布追踪入口 | 工作台能跳到 Run/Gate/Release；不可执行动作有原因；视觉门禁过 |
| D0.3 | 发布追踪详情视图（Run→Gate→Approval→Release→Deployment→Audit 一屏聚合） | 从任一 Release 可追到 Run 与原始证据；不新建后端端点 |

**端到端验收场景**（D1 的前置）：UI 走通 Run → Gate PASS → Admin Approval → Release Validate → Authorize → Deploy → Deployment Result；反例：FAIL / INCONCLUSIVE / Coverage 不完整 / Evidence 篡改 → 状态正确且原因可读。

## 7. 明确不做（D0 边界）

- 不新建 Candidate 表 / 聚合 API / attempt 概念；
- 前端不计算 Gate 判决、Eligibility、Coverage——只展示后端结果；
- 不恢复风险接受入口（V1 已删）；
- 不做多人审批 / 撤销状态机 / Promotion 管理；
- 不做精细视觉美化（复用现有 tokens 与标准类即可）；
- D2/D3/D4（历史数据集恢复、Artifact Attestation、Badcase 回灌）按实际需求另行启动。
