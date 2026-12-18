# ADR-0022: Release Assurance V1 发布资格——只允许 Gate PASS，P2/P3 边界保留

- Status: **Accepted**（2026-12-18 用户批准，Agent Release Assurance V1 冻结决策）
- Date: 2026-12-17
- Accepted: 2026-12-18
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v5.1）、ADR-0019/0020/0021、P2/P3 Spec
- v5 重写：**删除风险接受双路径**（FAIL/INCONCLUSIVE + ACCEPTED_WITH_RISK）。V1 发布资格 = Gate PASS + 单 Admin APPROVED + Coverage Valid + Artifact Identity Complete + 三个确定性检查点重校；P2 Gate 判决语义冻结不改。

## Context

P2 Gate 冻结质量判决（PASS/FAIL/INCONCLUSIVE/ERROR），P3 Release 管发布状态机。历史上 `state_ok` 曾允许 `FAIL/INCONCLUSIVE + ACCEPTED_WITH_RISK → READY`；V1 聚焦"可信发布闭环"，风险接受例外路径不是必需品——**已实现**：Router / Service / `state_ok` / 前端全链路删除风险接受，`state_ok = PASS and APPROVED`（`release_service.py:374`），历史 `ACCEPTED_WITH_RISK` 记录仅供审计读取，不再构成有效发布凭据。

## Decision

### V1 发布资格（单路径）

```text
Gate PASS
  + Admin APPROVED（绑定 Gate + Evidence Hash）
  + Coverage Valid（P3 从 Run/Case 复核，ADR-0021）
  + Artifact Identity Complete（ADR-0021）
  + Gateway 环境证据有效（deployment_provenance VERIFIED）
  + 三个检查点重校通过
  → Release READY → Authorize → Deploy
```

| Gate 状态 | V1 行为 |
|---|---|
| PASS | 允许审批、发布 |
| FAIL | 阻止发布 |
| INCONCLUSIVE | 阻止发布 |
| ERROR | 阻止发布 |

**不启用** `ACCEPTED_WITH_RISK` 产品路径：不提供风险接受入口、不实现 scope/expiry/evidence_hash 风险字段、不做风险接受单独统计。`release_gate.accept_risk` 能力保留在权限码中但 V1 不接入产品流程。

### 三个检查点（确定性重校，非事件总线）

| 检查点 | 操作 |
|---|---|
| Validate | 复核 Gate 判决 + Approval 绑定 + Evidence Hash + Artifact + Coverage |
| Authorize | 再次校验，确认 Gate/Approval/Artifact 未变化、approval_id 与 Release 绑定一致（现有 `authorize_release` 已做） |
| **Deploy** | **已在 `start_deployment()` 事务内实现最终重校**（CFG-1）：锁 Release→Gate → `_gate_approval_state()` → approval_id 一致 → Artifact/Evidence/Coverage → 才建 Deployment Intent |

Deploy 重校步骤（在现有事务内，不新增服务）：① 锁 Release；② 锁 Gate；③ 调 `_gate_approval_state()`；④ 校验 approval_id 一致；⑤ 校验 Artifact/Evidence；⑥ 全部通过才创建 Deployment Intent。失败直接拒绝并记录原因/审计。

### 证据失效处理（复用检查点，不建事件系统）

- READY 发现证据失效 → BLOCKED；
- AUTHORIZED 发现失效 → 不继续部署（Deploy Guard 拒绝），不改写历史状态；
- 记录失败原因与审计信息；
- 不实现 Event Bus / 失效传播服务 / 撤销事件状态机。

### P2/P3 边界

- P2 Gate 判决枚举与证据契约冻结不改；**R1 已实现历史快照复算**：Replay 使用持久化 Policy（hash/regression_enabled/baseline_required）与 Deployment（provenance）快照，不读当前策略文件或可信注册表；缺快照、hash 不匹配或必要字段缺失（`LEGACY_UNVERIFIABLE`）时拒绝可信复算。判决规则本身未变；Replay 的 `baseline_required` 与 DECIDE 使用同一公式 `regression_enabled AND baseline_required`。
- **三种证据验证语义（B1 收口，不强行统一）**：
  - `DECIDE`（`decide_release_gate`，`strict_virtual=False`）：基于**当前**可信事实重判——重新加载 Policy、重跑 `deployment_provenance`；有快照时校验 hash，无快照时允许用当前事实重算。产出的是"当前判决"，不是历史重放。
  - `VERIFY`（`verify_gate_evidence_sources`）：确认已有证据**仍然可信**——虚拟证据缺快照 fail-closed。
  - `REPLAY`（`replay_release_gate_decision`，`strict_virtual=True, replay=True`）：仅基于**历史持久化快照**重放——**已实现**：Policy 快照（hash/regression_enabled/baseline_required）与 Deployment 快照（provenance）参与复算，不再读取当前 Policy/Registry；缺快照即 `EVIDENCE_INVALID`/`LEGACY_UNVERIFIABLE`，绝不给可信 MATCH。
  - 约束：新 Gate 必须保存完整快照；Decide 结果不得冒充历史重放；Authorize/Deploy 不接受缺快照的虚拟证据。用 `verification_mode` 或拆分小函数替代布尔参数可读性更好，属后续小重构，不改业务预期。
- Release Eligibility 是 P3 组合判定，不塞进 Gate 判决。
- 不得因部署成功反向改 Gate 判决；不得把 FAIL/INCONCLUSIVE 算成 PASS。
- 本 ADR 取代 v4.x 所有"双发布路径"表述；V1 以单路径为准。

## Alternatives

- **保留风险接受**：拒绝（V1 不要求"质量未通过仍发布"，其字段/授权/统计机制是额外复杂度）。
- **把 Eligibility 塞进 Gate 判决**：拒绝（破坏 P2 冻结语义与 replay 兼容）。
- **Deploy 只凭 AUTHORIZED 状态**：拒绝（T1 授权后 T6 证据可能变化，必须事务内重校）。

## Consequences

- 工作台只显示标准发布路径；FAIL/INCONCLUSIVE 显示"阻止发布 + 原因"。
- 代码修复已完成：Deploy 入口重校（CFG-1）、审计级联删除保护（039/040）、Gate 重评保护（CFG-2）。
- P3 `state_ok` 已删除 ACCEPTED_WITH_RISK 发布分支，仅 `PASS + APPROVED` 有效；历史记录仅供审计。

## Implementation Mapping

- `release_service.py:308-396`（_gate_approval_state）、441-475（authorize）、478-508（start_deployment：已实现事务内重校）。
- `release_gate_service.py:165-196,370-396`（provenance / decision）、216-245（Gate 幂等）。
- 不新增：风险接受字段、Event Bus、Promotion 状态管理。

## Verification

- Gate FAIL / INCONCLUSIVE / ERROR → 不可发布（无风险接受入口）。
- AUTHORIZED 后篡改 Gate/Approval/Evidence → Deploy 被拒。
- AUTHORIZED 后无变化 → Deploy 成功并落不可变审计。
- Gate 原始判决规则不因 V1 改变；**历史 Replay 的可验证性规则已收紧**（R1 修复后：Policy/Deployment 快照参与复算，缺快照的 Gate 不再获得可信 MATCH）。

## Related Documents

- Plan v5 §2/§3；ADR-0019（Run 权威）、ADR-0020（单 Admin 审批）、ADR-0021（Coverage 复核）。
