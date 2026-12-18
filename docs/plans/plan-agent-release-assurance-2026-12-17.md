# Plan：Agent Release Assurance — V1 实施与验收记录（v5.1）

> 类型：Plan（实施顺序、验收、剩余项）。架构决策引用四份 ADR（2026-12-18 已全部 Accepted）。
> **冻结状态：V1 FROZEN（2026-12-18）**——代码、真 PG、CI 与 ADR 批准均完成；生产上线前数据检查见 §7。
> 审计基准：`main` HEAD `86b84d826024`；分支提交基准见 git log（本文件记录设计/验收状态，不追踪每次提交）。
> 验证历史：冻结审计基准 `f1e69d61`（P0～P3 横向审计，CI 50235397856/50235397854）；R1 修复后已在最新 SHA 手动触发 HA 真 PG 验证（run 50242590198，42 passed + 1 passed），详见 §7。所有验证已完成，无待重跑项。
> 轨迹：v1~v4.5（设计）→ v5（V1 Minimal 设计）→ v5.1（实施后记录）。v5 的设计背景保留，但"待实现"类陈述已按当前代码更新。
> 定位：把已有 Evaluation / Gate / Approval / Release 串成**最小可信发布闭环**；不建新领域模型、不改 P2/P3 冻结判决语义。
> 核心原则：新实体只有在现有实体无法表达其事实/生命周期/约束时才引入；新状态只有在真实可观察时才存在；新服务只有在职责边界确实独立时才拆分。

## 1. V1 架构（最小可信闭环）

```text
Candidate（产品视图，不建表：GitRev + ImageDigest + ConfigVersion + Profile）
  ↓
Evaluation Run（唯一评测事实：Dataset Hash + Case Set + Evaluator + Policy + Config Snapshot）
  ↓
Gate（PASS/FAIL/INCONCLUSIVE/ERROR；绑定 Run + Evidence Hash + 环境）
  ↓
Admin Approval（单 Admin；actor/时间/理由/Gate/Evidence Hash）
  ↓
Release（DRAFT → READY → AUTHORIZED；Validate/Authorize 确定性重校）
  ↓
Deployment（INTENTED → SUCCEEDED/FAILED；事务内最终重校 + 不可变审计）
```

跨环境：staging / production 各有独立 Gate + Approval + Release + Deployment，指向同一 Candidate/Artifact。**V1 无 Promotion 状态管理**。

## 2. 文档关系

| 文档 | 回答 | 状态 |
|---|---|---|
| 本 Plan | V1 实施顺序、验收、剩余项 | 本文 v5.1 |
| ADR-0019 `docs/adr/0019-agent-release-identity-model.md` | Run 为评测权威；无 Attempt；跨环境独立发布 | **Accepted**（2026-12-18） |
| ADR-0020 `docs/adr/0020-agent-release-approval-independence.md` | 单 Admin 审批；保留审计；无撤销状态机 | **Accepted**（2026-12-18） |
| ADR-0021 `docs/adr/0021-agent-release-evidence-trust.md` | Coverage 从 Run/Case 复核；无 Registry/Merkle/行为观测平台 | **Accepted**（2026-12-18） |
| ADR-0022 `docs/adr/0022-agent-release-eligibility-boundary.md` | 只 Gate PASS 可发；三检查点重校；无风险接受 | **Accepted**（2026-12-18） |
| P1/P2/P3 Spec | 系统契约与不变量 | 冻结 |

## 3. 变更清单（保留 / 删除 / 延期 / 代码修复状态）

### 3.1 保留（V1 价值核心）

| 能力 | 载体 | 状态 |
|---|---|---|
| Candidate 逻辑视图 | 服务端规范化身份 + 只读投影，不建表 | 设计 |
| Artifact Identity | GitRev + ImageDigest + ConfigVersion（Candidate Run 回填） | 已实现 |
| Evaluation Run | `evaluation_runs` / `evaluation_cases` | 已实现 |
| Gate 质量判决 + 证据绑定 | `release_gates` / `release_gate_evidence` | 已实现 |
| Evidence Hash + replay | `release_gate_service`（replay 严格虚拟证据快照） | 已实现 |
| 单 Admin 审批 + 审计 | `quality_approvals`（绑定 Gate + Evidence Hash） | 已实现 |
| Release 状态机 | `releases`（DRAFT→READY→AUTHORIZED→…） | 已实现 |
| Deployment 记录 | `release_deployments` | 已实现 |
| 跨环境独立 Gate/Approval/Release | 复用现有实体，新 release_id | 已实现 |
| Deploy 最终校验 | `start_deployment()` 事务内重校 | 已实现（CFG-1） |

Gate / Approval / Release **不合并**：分别表达"质量是否通过""管理员是否认可""制品是否授权进入某环境"三类事实。

### 3.2 删除（V1 不需要，已从设计移除）

Attempt / Attempt Runs / attempt_id / 当前 Run 指针 → Run 直接承载；多人审批 / 自审禁止 / 双 admin 检查 / 人员目录 → 单 Admin；Risk Acceptance（ACCEPTED_WITH_RISK 产品路径）→ 代码层已删（Gate FAIL/INCONCLUSIVE 不可发）；Approval 当前指针 / Type / 撤销状态机 / Approval Service → 审批历史 + 三检查点；Promotion 完成管理 / source-target 关联 → 各环境独立 Release；BehaviorManifest / BehaviorContract 注册系统 / 三态 / 运行时预检 → Run 快照承载行为配置；Evidence Event Bus / 失效传播服务 → 三检查点；Merkle Tree → 规范化 Case ID 集合 hash；多层角色权限矩阵 → 现有三角色。

### 3.3 延期（不进 V1 闭环）

Git-backed Dataset 历史恢复 / 跨版本比较（D2）；Artifact Attestation（D3 / 外部集成）；分片 / 多 Run 聚合判决（后续独立 ADR）；运行时 BehaviorManifest 自动采集（D3 后）；风险接受如未来需要（后续 ADR）；Badcase 回灌（D4）。

### 3.4 代码修复清单（已实现状态）

| 编号 | 原问题 | 状态 | 实现位置 |
|---|---|---|---|
| **CFG-1** | Deploy 未重校 Gate/Approval | **已实现** | `release_service.py:start_deployment()` 同事务锁 Release/Gate → `_gate_approval_state()` → approval_id 一致 → Artifact/Evidence/Coverage → 才建 Deployment Intent |
| **CFG-2** | Gate 重评可覆盖判决 | **已实现** | `release_gate_service.py` upsert `WHERE decision='PENDING'` + `decide` 条件更新 + 039 DB 触发器 |
| **CFG-3** | 审批选择时序不确定 | **已实现** | `_gate_approval_state()` `ORDER BY created_at DESC, id DESC` |
| **CFG-4** | 审计/部署记录级联删 | **已实现（子表）** | 039：四张子表 FK RESTRICT + append-only/禁删触发器；**Artifact→Release 由 040 补 RESTRICT + 禁删** |

## 4. 实施阶段与验收

| 阶段 | 目标 | 状态 / 验收 |
|---|---|---|
| **D0 信息架构** | Candidate 归集；Run/Gate/Approval/Release 展示；状态分离 | 设计已定；UI 实施待排期 |
| **D0.5 最小可信闭环** | Run↔Gate 不可变绑定；单 Admin 审批；Evidence Hash；Validate/Authorize；Deploy 事务内重校；审批排序；审计保护 | **代码已实现**（CFG-1~4 + 039/040）；真 PG CI 41 passed + 040 测试 |
| **D1 Coverage 复核** | 从 Run/Case 复核 expected/executed/missing/skipped/结果完整性；只接受 success | **代码已实现** `validate_run_coverage()`；skipped/error/未知 fail-closed；不依赖历史 Registry |
| **D2 历史版本** | Git-backed Dataset Version 与历史恢复 | 延期；历史 V1/V1 可比、V1/V2 不可比、不可恢复 fail-closed |
| **D3 外部证据** | Artifact Attestation；运行时行为观测 | 延期；未接入 Attestation 不宣称 |

## 5. 冻结不变量（不可修改）

Gate 判决不可被审批改写；只有 Gate PASS 可进入发布（V1 产品路径）；Approval 绑定 Gate + Evidence Hash；Candidate Fingerprint 与 Release 一致；Authorize 按 Release→Gate 加锁重校；幂等键 `(tenant, release_id, profile, fingerprint)` / `(tenant, release_id, environment)`；Release 状态机语义不变；审计 append-only（039/040 DB 保护）；Profile 绑定真实 Run；Scorecard 只统计 `COMPLETED & evidence COMPLETE & provenance=VERIFIED`。

## 6. 验收场景（端到端）

**主链**：A 建 Run（Full Dataset）→ Gate PASS → Admin A 审批 → A 建 Release → Validate READY → Admin A Authorize（允许同人）→ Deploy 重校通过 → SUCCEEDED → 同 Candidate 进 production（新 release_id / Gate / Approval）。

**反例（已固化为测试）**：Gate FAIL/INCONCLUSIVE 不可发；AUTHORIZED 后改证据 Deploy 被拒；已审批 Gate 原地 evaluate 被拒；Coverage 缺 Case / skipped / hash 不匹配 → BLOCKED；删 Artifact 不删 Release（040）；删 Release 不删审计；跨环境独立证据不继承；Replay 缺虚拟证据快照不返回 MATCH。

## 7. 冻结状态与实际验收

- **冻结结论**：2026-12-18 V1 FROZEN。代码层 P0～P3 无未修缺陷；四份 ADR 全部 Accepted。
- **装配门禁（ha-assembly）**：同一 HEAD 的运行 `50246200170` 因境外 Runner 拉 aliyun pip 源过慢、镜像构建超过 45 分钟 job 上限被取消，非功能失败；用户决定暂不处理、后续优化，详见 `docs/operations/release-assurance-predeploy-checks-2026-12-18.md` 顶部记录。CI（50246177153）与 HA 真 PG（50246194825）在同一 HEAD 均 success。
- **CI 证据**：`agent-platform-ci`（run 50235397856）与 `agent-platform-ha`（run 50235397854）在冻结审计基准 `f1e69d61` 上 success；R1 修复后在最新 SHA 手动触发 HA（run 50242590198，workflow_dispatch）success，真 PG 42 passed + Federation PG 1 passed。
- **Replay 历史复现**（R1 修复后）：Policy 快照存 `policy_hash/regression_enabled/baseline_required`，Deployment 快照存 `provenance`；replay 只读历史快照复算、不读当前 Policy/Registry，`baseline_required` 与 DECIDE 同公式（`enabled AND baseline_required`）；缺快照 fail-closed；三种配置组合回归测试见 `tests/test_release_gate_service.py`。
- **真 PG**：039 up/down/up 幂等、Case INSERT 保护、Snapshot 保护、Artifact→Release 保护（040）均已实测。

### 7.1 生产上线门禁（不阻塞代码冻结，阻塞部署）

1. **旧算法 Hash 数据检查**：确认目标环境无使用旧 `|` join 算法写入 `expected_case_ids_hash` 的 Run（新 Validator 会判 mismatch）；若有，需明确是否仍需复用，必要时重跑生成新 Run 或引入 hash 算法版本标识（不改已冻结的完成态快照）。
2. **旧版 039 环境检查**：确认无已执行旧版 039 的持久化库（checksum / 触发器实际状态）；后续调整一律用 040+ 前向迁移，不改写 039。
3. **依赖安全**：3 个 Critical Dependabot 告警逐项风险核查（与本分支无关，默认分支既有告警）。

具体只读核对 SQL 见 `docs/operations/release-assurance-predeploy-checks-2026-12-18.md`。

## 8. 明确不做

Attempt / 多人审批 / 双 admin 检查 / 风险接受 / Approval 状态机 / Promotion 状态管理 / 独立 Dataset Registry / BehaviorManifest 注册系统 / 运行时观测平台 / Event Bus / Merkle / 多层权限矩阵 / 自动发布回滚灰度 / PDF 导出 / 精细样式美化。
