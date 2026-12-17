# ADR-0020: Agent Release 审批独立性与审批状态机

- Status: **Proposed**（未批准；属于 v4.3 决策）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.3）、ADR-0019/0022、P2/P3 Spec
- v4.3 修订：补 Approval 数据库级不可变约束、当前引用/撤销事件模型与并发、风险接受人与授权人角色关系、Gate 重评边界。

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

### Approval 状态机与数据库不变量（v4.3）

当前 `quality_approvals`（028 migration:68-84）有独立 ID、Gate 外键与状态 CHECK，但**没有**：撤销事件表、当前有效 Approval 引用、阻止同 Gate 多条有效审批的约束、DB 级禁止 UPDATE/DELETE；且外键是 `ON DELETE CASCADE`（Gate 删除会级联删审批历史）。因此"不可变历史"必须落实为以下数据库不变量，不能只靠应用层描述：

| 不变量 | 要求 |
|---|---|
| 审批历史 | Approval 创建后禁止修改和删除（DB 触发器或受限角色） |
| 撤销历史 | 撤销产生独立事件，不修改原 Approval |
| 当前审批 | Gate 只能引用一个当前有效 Approval |
| 审批重做 | 必须先撤销旧审批，再创建新审批 |
| 历史保留 | Gate 归档/删除不得级联删除审批历史（改/去 `ON DELETE CASCADE`） |
| 并发控制 | 并发审批不能产生两个有效审批 |

**推荐数据模型**（示意，非强制三表）：

```text
quality_approvals        (approval_id, gate_id, actor, state, reason, evidence_hash, created_at)  -- 不可变历史
quality_approval_events  (event_id, approval_id, event_type=REVOKE, actor, reason, created_at)    -- 撤销事件
quality_gate_approval_current (gate_id, approval_id, version)                                     -- 可变当前引用
```

`quality_gate_approval_current.gate_id` 唯一约束 + 条件更新（带 version 乐观锁 / `SELECT ... FOR UPDATE`）保证并发下只有一个有效引用；Validate/Authorize 从当前引用读取，不再用 `ORDER BY created_at DESC LIMIT 1`。历史与当前分离、撤销是独立事实。

- 撤销必须带 reason 与操作者；Validate 与 Authorize 必须引用同一份有效 Approval。
- 禁止"A 审批通过后 B 写入新审批，系统自动以 B 覆盖 A"。
- 风险接受是独立路径（见 ADR-0022），不与正常审批混同。

**撤销进入原子校验**：Approval 撤销后当前引用立即失效，Release 不得保持可授权态；并发 `Authorize` 与 `Revoke` 必须沿用 Release → Gate 加锁顺序，并将当前 Approval 引用与撤销状态纳入同一事务，避免"已撤销但已授权"。

### 风险接受人与最终授权人的关系（v4.3）

- Gate 发起人**不得**执行风险接受（与 Gate 审批同等独立）。
- 风险接受必须由具备 `release_gate.accept_risk` 能力的角色完成（现有能力码，admin）。
- Release 请求人不得执行最终授权（ADR-0020 第二层）。
- **风险接受人与最终授权人是否必须不同**，作为显式风险等级策略配置项，默认不强制三人分离；启用时由服务端校验并记录 policy 版本。不得暗中默认。

### Gate 重评边界（v4.3，与 ADR-0019 呼应）

现有 `create_release_gate()` 用 `ON CONFLICT ... DO UPDATE SET`（`release_gate_service.py:240-245`），相同幂等身份重复 evaluate 会更新记录。**已经形成有效 Approval 的 Gate，不允许通过普通 evaluate 静默改变证据或判决**；需重新验证时创建**新 Attempt / 新 Gate / 新 Approval 链路**，旧链路保留供审计。否则会出现"审批人批准旧证据、系统用新证据推进 Release"。旧证据变化导致旧 Approval 失效时，旧 Release 转 BLOCKED 而非继续 READY。

## Alternatives

- **只在 P3 authorize 校验 `authorized_by != requested_by`**：拒绝，无法覆盖 Gate 层自审。
- **复用 Candidate/Run 创建人作为 Gate 发起人**：拒绝，身份语义不同，Run 可由 A 创建、Gate 由 B 发起、审批由 C 完成。
- **后写审批覆盖前审批**：拒绝，破坏审批历史不可变与追责。
- **把 Approval 更新为 REVOKED**：拒绝，当前 Migration 无该状态且需保留不可变历史。

## Consequences

- 需要新增 Gate 创建人字段（Migration + 服务层 + 路由传 actor），属后端契约变更（兼容性扩展，不改判决行为）。
- 需要 Approval 历史不可变 + 当前引用 + 撤销事件的 DB 模型与约束；改 028 的 `ON DELETE CASCADE` 为保留历史。
- Gate 删除/归档不得删除审批历史；重评走新链路，旧 Approval 失效转 BLOCKED。
- 前端审批上下文必须显示：Candidate / Attempt / Gate / 违反要求 / 当前审批人，并在自审时由后端 409 拒绝。

## Implementation Mapping

- `release_gate_router.py:39-81,163-194`；`release_gate_service.py:23-29,240-245,694-737`。
- `release_service.py:308-396`（`_gate_approval_state`）、399-438（validate）、441-475（authorize）。
- `packages/agent-runtime/agent_runtime/migrations/028_release_quality_governance.up.sql`（quality_approvals 结构与级联）；新 Migration（当前引用、撤销事件、不可变约束）。
- 前端 `QualityView.vue` / `ReleaseView.vue` 审批与风险接受交互。

## Verification

- A 发起 Gate、A 审批 → 409；B 审批 → 成功。
- B 创建 Release、B 授权 → 409；C 授权 → 成功。
- A 发起且审批 Gate、B 创建 Release、C 授权 → 被 Gate 层校验拦截（证明双层不可互替）。
- 同一 Gate 第二条审批不静默覆盖；显式撤销后重审保留完整历史；Validate/Authorize 引用同一有效 Approval。
- 并发两审批 → 只有一个有效 Approval（DB 约束）；并发 Revoke 与 Authorize → 不出现"已撤销但已授权"。
- Gate 归档/删除后审批历史仍可查询；有 Approval 的 Gate 普通 evaluate 不改变既有判决。

## Related Documents

- Plan v4.3 §2/§3；ADR-0019（身份模型）、ADR-0022（发布资格边界）。
