# ADR-0022: Agent Release Eligibility 边界——P2 Gate 判决与 P3 发布资格分离

- Status: **Proposed**（未批准；属于 v4.3 决策）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.3）、ADR-0019/0020/0021、P2/P3 Spec
- v4.3 修订：分离 Eligibility 与 Authorize Guard；定义 Risk Acceptance 与 Release Authorization 职责及范围/有效期绑定；区分质量判决与发布结果统计。

## Context

P2 Gate 已冻结质量判决语义（PASS/FAIL/INCONCLUSIVE/ERROR + 证据契约 + replay），P3 Release 管理发布状态机（READY/AUTHORIZED/...）。产品需要"发布资格"这一组合判定，但不能把新条件塞进 P2 判决，否则破坏冻结区、历史 Gate 与 replay 兼容。

## Problem

- v4.1 的 `Release Eligible = Gate PASS AND Approval Valid AND ...` 与 P3 现有风险接受语义冲突：`_gate_approval_state()`（`release_service.py:370-376`）允许 `FAIL / INCONCLUSIVE + ACCEPTED_WITH_RISK → READY`。
- `required_evidence_types()`（`release_gate_service.py:199-205`）现有必需证据是 RUN/RUN_GATE/METRIC/SCORE/POLICY/DEPLOYMENT（按 profile 加 SAFETY、按 compare 加 COMPARE），没有 FULL_DATASET / BEHAVIOR_VERIFIED / ARTIFACT_ATTESTATION。
- 若把新条件写进 Gate 判决，会改变冻结语义并导致历史 replay 与新判决不一致。

## Decision

### 职责分离

- **P2 Gate 继续负责质量判决**：现有证据契约、判决枚举、replay 语义不变。
- **P3 编排层新增 Release Eligibility 组合判定**：不修改 P2 判决函数、不改 P2 证据契约。

### 双发布路径（保留现有风险接受，不改变 P2 判决）

**标准路径**：

```
Gate PASS → Approval APPROVED → Release Eligible(STANDARD) → Authorize
```

**风险例外路径**：

```
Gate FAIL / INCONCLUSIVE → ACCEPTED_WITH_RISK
  → 独立风险接受授权（理由、风险接受人、适用范围/有效期如业务需要）
  → Release Eligible(RISK_ACCEPTED) → Authorize
```

- 风险例外**不得把 FAIL 改成 PASS**，不得与普通审批混同；发布记录标记 RISK_ACCEPTED；Scorecard 对风险接受发布单独统计。
- 若未来生产环境禁止风险接受，属 P3 契约变更，须同步 Spec / 服务层 / 测试，不在本 ADR 批准范围。
- 风险接受人的身份与其审批独立性按 ADR-0020 双层校验执行。

### Release Eligibility 与 Authorize Guard 分离（v4.3）

`authorized_by` 只在 `authorize_release()` 执行时写入；在 Eligibility 计算阶段授权人尚不存在。把 `Release 请求人 != 授权人` 放进 Eligibility 会形成"无授权人 → 无法判 Eligible → 无法 Authorize → 永无授权人"的循环。因此拆为两层：

**第一层 Release Eligibility（发布是否具备被授权资格）**：

```
STANDARD:
  Gate PASS
  AND Approval Valid (APPROVED)
  AND Gate 发起人 != Gate 审批人        [ADR-0020]
  AND Dataset Coverage Valid            [ADR-0021]
  AND Artifact Identity Complete        [ADR-0021]
  AND Environment Evidence Valid        [ADR-0021]

RISK_ACCEPTED:
  Gate in {FAIL, INCONCLUSIVE}
  AND Approval ACCEPTED_WITH_RISK（含完整 Risk Acceptance 字段）
  AND Gate 发起人 != 风险接受人          [ADR-0020]
  AND 上述 Coverage / Identity / Environment 条件
```

**第二层 Authorize Guard（执行授权时的即时校验）**：

```
Release.status == READY
AND Release.requested_by != current_actor [ADR-0020 第二层]
AND Approval 仍为当前有效引用且未撤销    [ADR-0020]
AND Gate / Artifact / Evidence 未变化
AND RISK_ACCEPTED 路径下 scope 匹配当前环境且未过期
```

这样既不破坏双层独立性，也不让 Eligibility 依赖尚未产生的授权人。

### Risk Acceptance 与 Release Authorization 的职责分离（v4.3）

| 动作 | 职责 | 权限 |
|---|---|---|
| Risk Acceptance（`accept-risk`） | 有权限的人明确接受 Gate 未通过带来的风险（记录意见/字段） | `release_gate.accept_risk`（现有，admin） |
| Release Authorization（`authorize`） | 确认该 Release 可以进入部署流程 | `release.deploy` + ADR-0020 第二层 |

当前 P3 的 `state_ok` 允许 `ACCEPTED_WITH_RISK → READY`，因此 Risk Acceptance 作为一种特殊 Approval，由 Release Authorization 做最后把关；**两个动作不是同一个**，不合并记录。

### 风险接受字段与约束（v4.3）

| 字段 | 语义 |
|---|---|
| actor | 服务端身份断言的实际接受人 |
| reason | 必填，记录接受风险的具体原因 |
| scope | 绑定候选、环境与适用范围；**环境必须参与授权绑定，staging 的风险接受不得复用到 production** |
| expiry | 超期后不得继续授权；无有效期配置时不强加 |
| gate_id | 绑定具体 Gate |
| evidence_hash | 绑定接受风险时的证据版本；证据变化后风险接受失效 |

非前端展示数据，全部为服务端写入与校验字段。

### 质量判决与发布结果分别统计（v4.3）

| 质量判决 | 发布决策 |
|---|---|
| PASS | STANDARD |
| FAIL | RISK_ACCEPTED |
| INCONCLUSIVE | RISK_ACCEPTED |
| ERROR | 不允许发布 |

不得把风险接受后的发布成功算成 Gate PASS，也不得因部署成功反向修改 Gate 判决。Scorecard 分开统计两组指标。

`Artifact Attested`（完整 CI/CD 构建证明）作为后续外部集成条件，**当前不作为 Eligible 必需项**，也不宣称已具备（ADR-0021）。

### 冻结区保护

- 不修改 P2 `decide_release_gate` / `required_evidence_types` / replay；新条件落在 P3 的 Release Eligibility 层。
- 若未来确需改 P2 判决语义，必须单独立 Spec/ADR 并处理历史 Gate 判决与 replay 兼容。
- 本 ADR 取代 v4.1 ADR-04 中只写 `Gate PASS` 的公式；以双路径为准。

## Alternatives

- **把 Release Eligible 全部塞进 Gate 判决**：拒绝，破坏 P2 冻结语义与 replay 兼容。
- **取消风险接受，只允许 Gate PASS 发布**：拒绝，现有 P3 契约允许 FAIL/INCONCLUSIVE + ACCEPTED_WITH_RISK → READY；取消属契约变更且丢失治理能力。
- **风险接受后把 Gate 改判 PASS**：拒绝，违反 P2 不变量。
- **风险接受与普通 APPROVED 混在一个状态字段**：拒绝，会让质量判决被业务决策污染。

## Consequences

- P3 需要新增 Eligibility 组合判定与发布记录路径标记（STANDARD / RISK_ACCEPTED）；若当前 Release 模型无该字段，需 Migration（D0.5 后评估）。
- Scorecard 需单独统计风险接受发布（D3 时间语义一并处理）。
- 前端在工作台与发布详情区分两条路径；风险接受上下文展示完整信息（ADR-0020）。
- 不改变 P2 的任何表、判决函数与 API 语义。

## Implementation Mapping

- `release_service.py:308-396`（_gate_approval_state 现有 state_ok 保留，作为 Eligibility 输入）、441-475（authorize 双层校验来自 ADR-0020）。
- 新：P3 Release Eligibility 判定函数（编排层或服务层，不复用 Gate 判决函数）。
- `quality_approvals` / `releases` 可能新增路径标记与风险接受元数据（D0.5 后）。
- 前端：ReleaseView / 工作台路径标识；Scorecard 统计口径。

## Verification

- Gate PASS + APPROVED + 独立性通过 → STANDARD Eligible，可 READY/Authorize。
- Gate FAIL + ACCEPTED_WITH_RISK + 独立性通过 → RISK_ACCEPTED Eligible，可 READY/Authorize，且 Gate 判决仍为 FAIL。
- Gate FAIL + APPROVED → 不可 Eligible（现有 state_ok 已拒绝）。
- ERROR Gate → 不可风险接受。
- 授权人身份只在 Authorize Guard 校验：Eligibility 阶段不读取 `authorized_by`，READY 不因"尚无授权人"被阻塞。
- RISK_ACCEPTED 的 scope 为 staging 时，production 授权被拒；expiry 超期后授权被拒；evidence_hash 变化后风险接受失效。
- 风险接受发布不改写 Gate 判决，Scorecard 中 PASS/FAIL/INCONCLUSIVE 与 STANDARD/RISK_ACCEPTED 分别统计。
- 历史 Gate replay 判决不因本 ADR 实施而改变。

## Related Documents

- Plan v4.3 §2/§3；ADR-0019（身份）、ADR-0020（审批独立性）、ADR-0021（证据与覆盖）；P2/P3 Spec。
