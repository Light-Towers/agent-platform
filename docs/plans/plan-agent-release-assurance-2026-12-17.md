# Plan：Agent Release Assurance — V1 Minimal v5（未冻结）

> 类型：Plan（怎么实施、分阶段、怎么验收）。架构决策引用四份 ADR（本轮全部重写为 V1 规则）。
> 审计基准：`main` HEAD `86b84d826024`；分支 `feat/agent-release-assurance-2026-12-17`（HEAD `2ca0512` 后未改业务代码）。
> 轨迹：v1~v4.5 → 本 v5。v5 按 V1 最小架构审查重写：**单 Admin 审批、删除 Attempt、删除风险接受、Coverage 从 Run/Case 复核、删 Promotion/BehaviorManifest 注册系统**，并登记 4 项代码修复。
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
| 本 Plan | V1 实施顺序、验收、代码修复清单 | 本文 |
| ADR-0019 `docs/adr/0019-agent-release-identity-model.md` | Run 为评测权威；无 Attempt；跨环境独立发布 | Proposed |
| ADR-0020 `docs/adr/0020-agent-release-approval-independence.md` | 单 Admin 审批；保留审计；无撤销状态机 | Proposed |
| ADR-0021 `docs/adr/0021-agent-release-evidence-trust.md` | Coverage 从 Run/Case 复核；无 Registry/Merkle/行为观测平台 | Proposed |
| ADR-0022 `docs/adr/0022-agent-release-eligibility-boundary.md` | 只 Gate PASS 可发；三检查点重校；无风险接受 | Proposed |
| P1/P2/P3 Spec | 系统契约与不变量 | 冻结 |

## 3. 逐项变更清单（保留 / 删除 / 延期 / 代码修复）

### 3.1 保留（V1 价值核心，勿删）

| 能力 | 载体 |
|---|---|
| Candidate 逻辑视图 | 服务端规范化身份 + 只读投影，不建表 |
| Artifact Identity | GitRev + ImageDigest + ConfigVersion（Candidate Run 回填） |
| Evaluation Run | 现有 `evaluation_runs` / `evaluation_cases` |
| Gate 质量判决 + 证据绑定 | 现有 `release_gates` / `release_gate_evidence` |
| Evidence Hash + replay | 现有 `release_gate_service` |
| 单 Admin 审批 + 审计 | 现有 `quality_approvals`（绑定 Gate + Evidence Hash） |
| Release 状态机 | 现有 `releases`（DRAFT→READY→AUTHORIZED→…） |
| Deployment 记录 | 现有 `release_deployments` |
| 跨环境独立 Gate/Approval/Release | 复用现有实体，新 release_id |
| Deploy 最终校验 | 代码修复 CFG-1（本轮只登记） |

Gate / Approval / Release **不合并**：分别表达"质量是否通过""管理员是否认可""制品是否授权进入某环境"三类事实。

### 3.2 删除（V1 不需要，从设计移除）

| 设计 | 处理 |
|---|---|
| Attempt / Attempt Runs / attempt_id / 当前 Run 指针 | 删除，Run 直接承载 |
| 多人审批 / 自审禁止 / 双 admin 数量检查 / 人员目录 | 删除，单 Admin |
| Risk Acceptance（ACCEPTED_WITH_RISK 产品路径） | 删除，只 Gate PASS 可发 |
| Approval 当前指针 / Approval Type / 撤销状态机 / Approval Service | 删除，保留审批历史 + 三检查点 |
| Promotion 完成管理 / source-target 关联 | 删除，各环境独立 Release |
| BehaviorManifest / BehaviorContract 注册系统 / 三态 / 运行时预检 | 删除，Run 快照承载行为配置 |
| Evidence Event Bus / 失效传播服务 | 删除，三个检查点直接校验 |
| Merkle Tree | 删除，规范化 Case ID 集合 hash 足够 |
| 多层角色权限矩阵 | 删除，沿用现有三角色 |

### 3.3 延期（不是不做，但不进 V1 闭环）

| 能力 | 阶段 |
|---|---|
| Git-backed Dataset 历史恢复 / 跨版本比较 | D2 |
| Artifact Attestation（CI/CD 签名与来源） | D3 / 外部集成 |
| 分片 / 多 Run 聚合判决 | 后续独立 ADR（需 P2 契约支持） |
| 运行时 BehaviorManifest 自动采集 | D3 后按需求评估 |
| 风险接受（若未来业务真需要） | 后续独立 ADR |
| 线上 Badcase → Golden Dataset 回灌 | D4 |

### 3.4 代码修复清单（本轮只登记，不动代码）

| 编号 | 问题 | 代码事实 | 最小修法 |
|---|---|---|---|
| **CFG-1** | Deploy 未重校 Gate/Approval | `release_service.py:478-508` `start_deployment()` 只查 `AUTHORIZED` + Artifact 存在 | 同事务锁 Release/Gate → 调 `_gate_approval_state()` → 校验 approval_id 一致 → 重验 Artifact/Evidence → 通过才建 Deployment Intent |
| **CFG-2** | Gate 重评可覆盖已审批判决 | `release_gate_service.py:240-245` `ON CONFLICT DO UPDATE` | 有有效 Approval 的 Gate 禁止原地 evaluate 改变 Run/判决/证据身份；需重评则新 Gate 身份（新 release_id） |
| **CFG-3** | 审批选择时序不确定 | `release_service.py:335` `ORDER BY created_at DESC LIMIT 1` | 增加稳定次级排序（如 `id DESC`）；不建复杂撤销状态机 |
| **CFG-4** | 审计/部署记录会级联删 | `031_release_management.up.sql:37,60-61,76-77` 三处 `ON DELETE CASCADE` | 审计与部署事实不随 Release/Artifact 删除而消失；改 RESTRICT 或逻辑归档 + 限制 UPDATE/DELETE；落实 append-only |

## 4. V1 实施阶段（单一 D0.5，不再拆 A/B/C）

| 阶段 | 目标 | 验收 |
|---|---|---|
| **D0 信息架构** | Candidate 归集；Run/Gate/Approval/Release 展示；状态分离；真实数据验证 | 用户一页回答：什么版本、评测什么、Gate 结论、谁批、发到哪 |
| **D0.5 最小可信闭环** | Run↔Gate 不可变绑定（CFG-2）；单 Admin 审批；Evidence Hash 校验；Validate/Authorize；**Deploy 事务内重校（CFG-1）**；审批排序（CFG-3）；审计保护（CFG-4）；部署事实落库 | 授权后篡改证据 → Deploy 被拒；已审批 Gate 不被静默重评；审计不可级联删；无 Attempt/风险接受/Promotion 概念进入 UI |
| **D1 Coverage 复核** | P3 从 Run/Case 复核 expected/executed/missing/skipped/结果完整性；当前版本完整可用 | 篡改前端 coverage 仍被服务端判 Invalid；缺 Case/hash 不匹配 fail-closed；不依赖历史 Registry |
| **D2 历史版本** | Git-backed Dataset Version 与历史恢复 | 历史 V1/V1 可比、V1/V2 不可比；不可恢复 fail-closed |
| **D3 外部证据** | Artifact Attestation；运行时行为观测（如真需要） | 未接入 Attestation 不宣称；观测与声明不一致留独立事件 |

## 5. 冻结不变量（不可修改）

Gate 判决不可被审批改写；只有 Gate PASS 可进入发布（V1 产品路径）；Approval 绑定 Gate + Evidence Hash；Candidate Fingerprint 与 Release 一致；Authorize 按 Release→Gate 加锁重校；幂等键 `(tenant, release_id, profile, fingerprint)` / `(tenant, release_id, environment)`；Release 状态机语义不变；审计 append-only（需 CFG-4 落实）；Profile 绑定真实 Run；Scorecard 只统计 `COMPLETED & evidence COMPLETE & provenance=VERIFIED`。

## 6. 验收场景（冻结前端到端推演）

**主链**：A 建 Run（Full Dataset）→ Gate PASS → Admin A 审批 → A 建 Release → Validate READY → Admin A Authorize（允许同人）→ Deploy 重校通过 → SUCCEEDED → 同 Candidate 进 production（新 release_id / Gate / Approval）。

**反例**：Gate FAIL/INCONCLUSIVE 不可发（无风险接受入口）→ AUTHORIZED 后改证据 Deploy 被拒 → 已审批 Gate 原地 evaluate 被拒 → 审批时间相同选择稳定 → 删 Release 不删审计 → 跨环境独立证据不继承。

## 7. 冻结条件

四个 ADR 用户批准转 Accepted；CFG-1~CFG-4 有明确实现方案与测试（本轮不实现）；端到端主链与反例推演通过。未通过前不进入 D0.5 开发。

## 8. 明确不做

Attempt / 多人审批 / 双 admin 检查 / 风险接受 / Approval 状态机 / Promotion 状态管理 / 独立 Dataset Registry / BehaviorManifest 注册系统 / 运行时观测平台 / Event Bus / Merkle / 多层权限矩阵 / 自动发布回滚灰度 / PDF 导出 / 精细样式美化。
