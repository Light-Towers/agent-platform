# ADR-0022: Agent Release Eligibility 边界——P2 Gate 判决与 P3 发布资格分离

- Status: **Proposed**（未批准；属于 v4.5 决策）
- Date: 2026-12-17
- Related: `docs/plans/plan-agent-release-assurance-2026-12-17.md`（v4.5）、ADR-0019/0020/0021、P2/P3 Spec
- v4.3 修订：分离 Eligibility 与 Authorize Guard；定义 Risk Acceptance 与 Release Authorization 职责及范围/有效期绑定；区分质量判决与发布结果统计。
- v4.4 修订：明确 Coverage 校验入口（引用 ADR-0021 权威数据流）；风险接受字段的 D0.5 Migration 与验收归属；部署前/部署后行为一致性时点联动；外部证据失效时 Eligibility/Guard 的 fail-closed 行为。
- v4.5 收缩：Deployment Succeeded 与 Promotion Completed 分离为两种事实（不改 Release 状态机）；Promotion 复用现有 `release_deployments.kind='PROMOTE'`；Coverage 当前版本复核 D1 完成、不依赖历史恢复。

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

**各条件的读取/校验入口（v4.4，闭合 P0-B）**：

| 条件 | 读取来源 | 校验方式 |
|---|---|---|
| Gate 判决 / Approval 状态与绑定 | P2 Gate + 当前 Approval 引用（ADR-0020） | 判决与 Approval type/state 匹配、证据绑定有效 |
| `Dataset Coverage Valid` | **ADR-0021 权威数据流**：Attempt → Dataset Version Registry（manifest_hash + expected_case_set）→ Attempt Execution Records；Gate 提供 attempt 定位与 manifest_hash 锚点 | P3 **重新读取权威 Manifest 与执行记录复核** expected/executed/missing/skipped set，不信任前端或 Gate 传入的布尔值；不可恢复/缺 Run/hash 不匹配 → fail-closed（Invalid） |
| `Artifact Identity Complete` | Candidate Run 回填的 git_rev/image_digest/config_version（ADR-0021 Artifact Identified） | 字段完整；不宣称 Attested |
| `Environment Evidence Valid` | Gate 的 `deployment_provenance()`（VERIFIED/UNVERIFIED） | 部署登记表与目标环境一致；跨环境按 ADR-0019 新 Gate 重新核验 |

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

**跨环境行为一致性的时点联动（v4.4，配合 ADR-0019/0021）**：

- **部署前（Eligibility 阶段）**：仅依据目标环境**声明式配置快照**判断能否复用 Attempt 行为证据；声明不一致 → 要求新 Attempt，Eligibility 不通过。声明值必须来自可信配置源/服务端注册表。
- **部署后（Promotion 完成前）**：采集实际生效值与声明值比对；不一致 → 阻断 Promotion 完成、标记行为身份不一致、必要时新 Attempt；旧环境 PASS 不得作为目标环境行为一致的证明。
- 这两个检查分别属于 Eligibility（部署前）与 Promotion 完成门禁（部署后），不合并为单一时点，也不要求部署前取得运行时事实。

**Deployment ≠ Promotion（v4.5）**：代码事实 `record_deployment_result()` 成功即置 Release `DEPLOYED`（`release_service.py:608-618`），只表示"部署系统确认部署动作成功"；**Promotion Completed** 是独立事实——"目标环境实际行为与已批准行为身份一致"。v4.5 明确：① 不修改冻结的 Release 状态机，DEPLOYED 语义不变；② Promotion 完成情况用**现有 `release_deployments.kind='PROMOTE'`**（031 migration:62）记录 + 独立的行为一致性验证事件承载，**不新建重复状态机或 Promotion 执行系统**；③ 观测不一致 → PROMOTE 记录为未完成/行为身份不一致事件，Release 仍为 DEPLOYED，是否继续服务或回滚属部署策略，本平台不自动决定；④ 实际观测链在 D1 定义契约、D3 实现（ADR-0021），D0.5 只保证声明式预检。

**外部证据失效时的 Eligibility / Guard 行为（v4.4，联动 ADR-0020）**：Gate 判决所依赖的源证据、Deployment Registry 登记、Manifest/Case Set 变为不可验证时，Eligibility 重新计算为 Invalid；已 READY 的 Release 按 ADR-0020 转 BLOCKED；已 AUTHORIZED 的不回写历史，通过"授权失效事件 + Deploy 前 Guard 重校"阻断部署。所有处置 fail-closed 并留审计。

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

**实施归属（v4.4，闭合 P1-3）**：风险接受的持久化结构（`approval_type=RISK_ACCEPTANCE` + scope / expiry / evidence_hash / gate_id / actor / reason）与服务端校验**必须在 D0.5 完成**——与 Approval 当前引用/撤销事件同批 Migration 与实现。D0.5 验收含：跨环境 scope 误用被拒（staging 接受不得用于 production）、expiry 超期被拒、evidence_hash 变化后风险接受失效、RISK_ACCEPTED 路径下 Gate 判决仍为 FAIL/INCONCLUSIVE。**不得**把这些安全约束推迟到 D3；D3 只做风险接受发布结果的统计与趋势分析。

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

- P3 需要新增 Eligibility 组合判定与发布记录路径标记（STANDARD / RISK_ACCEPTED）；风险接受字段的 Migration 与服务端校验在 **D0.5 完成**（不后评估）。
- 生产发布治理要求"双人职责分离"由实时身份比较强制（ADR-0020 v4.5）；部署前做审批人配置预检，不实现运行时有效 admin 动态计数。
- Scorecard 的风险接受发布统计在 D3；风险接受安全约束本身在 D0.5。
- 前端在工作台与发布详情区分两条路径；风险接受上下文展示完整信息（ADR-0020）。
- 不改变 P2 的任何表、判决函数与 API 语义。

## Implementation Mapping

- `release_service.py:308-396`（_gate_approval_state 现有 state_ok 保留，作为 Eligibility 输入）、399-438（validate）、441-475（authorize 双层校验来自 ADR-0020）；部署前证据 Guard。
- 新：P3 Release Eligibility 判定函数（编排层或服务层，不复用 Gate 判决函数），含 Coverage 复核入口（ADR-0021 数据流）。
- 新 Migration（D0.5）：当前 Approval 引用含 approval_type、风险接受字段（scope/expiry/evidence_hash）、路径标记。
- 前端：ReleaseView / 工作台路径标识；Scorecard 统计口径（D3）。

## Verification

- Gate PASS + APPROVED + 独立性通过 → STANDARD Eligible，可 READY/Authorize。
- Gate FAIL + ACCEPTED_WITH_RISK + 独立性通过 → RISK_ACCEPTED Eligible，可 READY/Authorize，且 Gate 判决仍为 FAIL。
- Gate FAIL + APPROVED → 不可 Eligible（现有 state_ok 已拒绝）。
- ERROR Gate → 不可风险接受。
- 授权人身份只在 Authorize Guard 校验：Eligibility 阶段不读取 `authorized_by`，READY 不因"尚无授权人"被阻塞。
- RISK_ACCEPTED 的 scope 为 staging 时，production 授权被拒；expiry 超期后授权被拒；evidence_hash 变化后风险接受失效。
- Coverage：**D1 即对当前版本完整复核**（不依赖 D2）；篡改前端/ Gate 传入的 coverage 布尔值仍被 P3 按权威 Manifest 复核为 Invalid；不可恢复 / 正式 Run 缺失 / hash 不匹配 → fail-closed（V1 单 Run，无分片并集）。
- 跨环境：部署前声明式不一致 → 要求新 Attempt、Eligibility 不通过；部署后观测与声明不一致 → PROMOTE 记录为未完成/不一致事件，Release 仍 DEPLOYED，不自动回滚。
- 证据失效：READY→BLOCKED；AUTHORIZED→授权失效事件+Deploy 被拒；旧 PASS 不作新环境证明。
- 风险接受发布不改写 Gate 判决，Scorecard 中 PASS/FAIL/INCONCLUSIVE 与 STANDARD/RISK_ACCEPTED 分别统计。
- 历史 Gate replay 判决不因本 ADR 实施而改变。

## Related Documents

- Plan v4.5 §2/§3/§5；ADR-0019（身份）、ADR-0020（审批独立性）、ADR-0021（证据与覆盖）；P2/P3 Spec。
