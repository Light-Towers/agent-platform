# ADR-0020: Agent Release 审批独立性与审批状态机

- Status: **Proposed**（未批准；属于 v4.2 决策）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.2）、ADR-0019/0022、P2/P3 Spec

## Context

当前审批链路时序是：Gate 创建/判决 → approve/accept-risk 写 `quality_approvals` → create_release → validate → authorize。生产发布需要"发起人不能审批自己"，且必须区分 Gate 层的自审与 Release 层的自授权。

## Problem

- `release_gate_router.py:163-194` 的 approve/accept-risk 只传 `actor=_actor()`；`release_gate_service.py:694-737` 的 `record_approval()` 只校验 Gate 判决与状态合法性，**没有 Gate 发起人与审批人的比对**。
- Gate 创建入口 `evaluate_release_gate`（`release_gate_router.py:39-81`）未把 `_actor()` 传入服务层，Gate 表 `GATE_FIELDS`（23-29）无 created_by/initiated_by 字段。
- `releases.requested_by` 在 create_release 时才写入，比 approve 晚；P3 `authorize_release`（`release_service.py:441-475`）有 requested_by/authorized_by 但当前不校验。
- `_gate_approval_state()` 用 `ORDER BY created_at DESC LIMIT 1` 取最新审批，当前允许"后写一条静默覆盖前一条"，没有显式撤销/重审状态机。
- 三种"创建人"不得互替：Evaluation Run 创建人、Candidate 创建人、Gate 发起人是不同角色。

## Decision

### 两层独立（不可互相替代）

1. **Gate 审批独立性**：`approval.actor != gate.created_by`（或 `initiated_by`）。保护"发起本次准入判定的人不能审批自己发起的判定"。
2. **Release 授权独立性**：`authorized_by != requested_by`。保护"Release 创建者不能执行最终授权"。

反例证明两层缺一不可：A 发起 Gate 且 A 审批 Gate，B 创建 Release，C 授权。仅查 `authorized_by != requested_by`（C≠B 通过）无法发现 A 自审了 Gate。

### 身份规则

- Gate 必须在创建时记录 `created_by / initiated_by`（服务端断言，不接受请求体 actor）；审批时比对。
- 禁止用 Run/Candidate 创建人代理 Gate 发起人。
- 两个校验均适用于生产强制；非生产环境是否豁免由配置决定，默认生产强制。
- 例外（紧急授权绕过）必须显式记录 actor、reason、bypass 标记并进入审计，默认关闭。

### Approval 状态机

- Approval 记录是**不可变审批历史**；Gate 维护"当前有效 Approval 引用"。
- 一个 Gate 只允许一个有效审批结果；需要重审走显式撤销事件 + 重新审批，历史记录不修改不删除。
- 撤销事件是独立事件（不把原 Approval 更新成 REVOKED；当前 `quality_approvals` 的 CHECK 不含 REVOKED，见 028 migration）。
- 撤销必须带 reason 与操作者；Validate 与 Authorize 必须引用同一份有效 Approval。
- 禁止"A 审批通过后 B 写入新审批，系统自动以 B 覆盖 A"。
- 风险接受是独立路径（见 ADR-0022），不与正常审批混同。

## Alternatives

- **只在 P3 authorize 校验 `authorized_by != requested_by`**：拒绝，无法覆盖 Gate 层自审。
- **复用 Candidate/Run 创建人作为 Gate 发起人**：拒绝，身份语义不同，Run 可由 A 创建、Gate 由 B 发起、审批由 C 完成。
- **后写审批覆盖前审批**：拒绝，破坏审批历史不可变与追责。
- **把 Approval 更新为 REVOKED**：拒绝，当前 Migration 无该状态且需保留不可变历史。

## Consequences

- 需要新增 Gate 创建人字段（Migration + 服务层 + 路由传 actor），属后端契约变更。
- 需要 Approval 引用/撤销事件模型（可在 Gate 或 Release 上维护当前有效 Approval 指针，优先 DB 唯一约束或显式指针，不能完全依赖应用层 `LIMIT 1`）。
- 前端审批上下文必须显示：Candidate / Attempt / Gate / 违反要求 / 当前审批人，并在自审时由后端 409 拒绝。

## Implementation Mapping

- `release_gate_router.py:39-81,163-194`；`release_gate_service.py:23-29,694-737`。
- `release_service.py:308-396`（`_gate_approval_state`）、441-475（authorize）。
- `packages/agent-runtime/agent_runtime/migrations/028_release_quality_governance.up.sql`（quality_approvals 结构）。
- 前端 `QualityView.vue` / `ReleaseView.vue` 审批与风险接受交互。

## Verification

- A 发起 Gate、A 审批 → 409；B 审批 → 成功。
- B 创建 Release、B 授权 → 409；C 授权 → 成功。
- A 发起且审批 Gate、B 创建 Release、C 授权 → 被 Gate 层校验拦截（证明双层不可互替）。
- 同一 Gate 第二条审批不静默覆盖；显式撤销后重审保留完整历史；Validate/Authorize 引用同一有效 Approval。

## Related Documents

- Plan v4.2 §2；ADR-0019（身份模型）、ADR-0022（发布资格边界）。
