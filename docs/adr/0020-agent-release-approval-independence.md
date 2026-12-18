# ADR-0020: Release Assurance V1 审批规则——单 Admin 审批，保留审计

- Status: **Accepted**（2026-12-18 用户批准，Agent Release Assurance V1 冻结决策）
- Date: 2026-12-17
- Accepted: 2026-12-18
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v5.1）、ADR-0019/0022、P2/P3 Spec
- v5 重写：**删除**双人职责分离、自审禁止、双 admin 检查、Approval 当前指针、撤销状态机、Approval Type。V1 仅 Admin 审批、1 人即可、允许发起人与审批人相同；审批事实、Evidence Hash 绑定与不可变历史保留。

## Context

V4.x 按多角色治理设计了"Gate 发起人≠审批人""Release 请求人≠授权人""至少两个有效 admin"及一整套 Approval 当前引用/撤销/重审机制。代码事实：`authorization.py` 只有静态 `ROLE_FEATURES`（admin/editor/viewer，七能力全在 admin），无用户目录、无启用状态、无人员独立性判定；`quality_approvals` 只有 approval_id/gate_id/actor/state/reason/evidence_hash/created_at。V1 用户决定采用**单 Admin 审批**，上述多人机制均非必需。

## Decision

### V1 审批规则

| 项目 | V1 规则 |
|---|---|
| 审批角色 | 仅 `admin`（复用现有 `release_gate.approve` / `release_gate.accept_risk` 能力，V1 只用 approve） |
| 审批人数 | 1 人即可 |
| 发起人与审批人 | 允许相同 |
| 不同自然人要求 | 不要求 |
| 有效 admin 人数检查 | 不检查 |
| 审批历史 | 保留（不可变事实） |
| 审批依据 | 绑定 Gate 判决 + Evidence Hash（现有 `quality_approvals.evidence_hash`） |
| Release 绑定 | 记录使用的 `approval_id`（现有 `releases.approval_id`） |
| 审批失效 | Gate 判决或证据变化时由 Validate/Authorize/Deploy 重校，失败即 BLOCKED/拒绝 |

**单 Admin 审批 ≠ 取消审计**：仍记录审批人（服务端断言 actor）、时间、结果（APPROVED）、理由、Gate、Evidence Hash。Release Authorization 保留为一次明确的部署确认动作（`authorize_release` 写 `authorized_by`），但**不强制**授权人 ≠ 请求人。

### Approval 数据规则（保留必要、删除复杂）

- 保留：`quality_approvals` 作为审批历史；审批时绑定 Gate + 证据 hash；Release 记录 `approval_id`；Validate/Authorize/Deploy 重校。
- 删除：Gate 当前 Approval 指针、审批优先级、复杂撤销事件、重审流程引擎、独立 Approval Service、STANDARD/RISK_ACCEPTANCE 双类型共用引用。
- 若存在同时间审批：`_gate_approval_state()` **已实现** `ORDER BY created_at DESC, id DESC`（CFG-3），避免不确定选择；不引入完整撤销状态机。
- 已审批/终态 Gate 的原地 evaluate 保护见 ADR-0019（CFG-2 已实现）；审批历史不可因 Gate 删除而级联丢失——039 已把 `quality_approvals` FK 改 RESTRICT + append-only 触发器（CFG-4 子表部分）。

### 风险接受

V1 **不启用** `ACCEPTED_WITH_RISK` 作为发布路径（见 ADR-0022）；`release_gate.accept_risk` 能力保留但不进入 V1 产品流程。

## Alternatives

- **双人职责分离 / 自审禁止**：拒绝（V1 单 Admin，无第二审批角色；当前权限模型无人事目录支撑）。
- **Approval 当前引用 + 撤销状态机**：拒绝（为多人/重审场景设计，V1 用审批历史 + 三个检查点即可）。
- **取消审批审计**：拒绝（审批责任与证据绑定是发布可信性的核心，不随人数简化而删除）。

## Consequences

- 工作台只显示"管理员审批"一步，不显示"发起人/审批人分离"等概念。
- P2/P3 的审批与授权端点、权限码保持不变；V1 不使用 accept-risk。
- 审计 append-only 已由 039 DB 触发器落实（CFG-4）：`release_audit_events` / `quality_approvals` 禁止 UPDATE/DELETE，`release_deployments` 禁删但允许状态流转；Artifact→Release 的 CASCADE 由 040 补 RESTRICT + 禁删。

## Implementation Mapping

- `release_gate_router.py:163-177`（approve）、`release_gate_service.py:694-737`（record_approval）。
- `release_service.py:308-396`（_gate_approval_state）、441-475（authorize）。
- `authorization.py:49-100`（admin 能力集合，V1 不扩展）。
- `028_release_quality_governance.up.sql`（quality_approvals 结构）。

## Verification

- Admin A 发起 Gate 且 Admin A 审批 → 成功（不再要求不同人）。
- 审批记录含 actor / 时间 / 理由 / gate_id / evidence_hash，且不可被后续审批静默覆盖。
- Gate 判决或证据变化后 Validate/Authorize 重校失败 → BLOCKED/拒绝。
- 无"有效 admin 人数"检查逻辑；无 PROMOTE/风险接受审批分支。

## Related Documents

- Plan v5 §2/§3；ADR-0019（Run 身份）、ADR-0022（V1 只允许 Gate PASS 发布）、ADR-0021（Coverage 复核）。
