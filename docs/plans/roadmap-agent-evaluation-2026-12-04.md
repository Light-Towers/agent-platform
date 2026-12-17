# Roadmap：Agent Evaluation 演进路线 — 2026-12-04

> 类型：Roadmap（阶段边界 / 依赖 / 进入条件），不是实施 Plan。
> 当前状态：**P0～P3 收官；前端 UX 专项重构 Plan 已编制；P4 Online Quality Feedback Plan 已编制，待评审冻结后实施。**
> 关联：`docs/plans/plan-evaluation-integrity-p0-2026-12-04.md`、`docs/plans/plan-evaluation-regression-p1-2026-12-06.md`、
> `docs/plans/plan-agent-quality-governance-release-gate-p2-2026-12-07.md`、
> `docs/plans/plan-release-management-p3-2026-12-07.md`、
> `docs/plans/plan-cross-stage-contract-hardening-2026-12-08.md`、
> `docs/plans/plan-online-quality-feedback-p4-2026-12-09.md`、
> `docs/plans/plan-frontend-ux-refactor-2026-12-11.md`。
> 最终证据：`docs/operations/agent-platform-quality-release-lifecycle-v1-final-evidence.md`。

## 0. 总原则

1. **P0 不是评测体系终点**，而是结果可信性的地基。
2. P0 的基础问题不得留到 P1/P2：数据模型、Score 关联、Gate 假 PASS、执行隔离必须在 P0 解决。
3. 每一阶段必须先有 Plan 与验收标准，再开工；不得直接从方向跳到实现。
4. 阶段之间按顺序进入：P0 验收通过 → 编制 P1 Plan → P1 验收通过 → 编制 P2 Plan → P3 长期演进。
5. 职责边界保持不变：Runtime 执行、Observability 观察、Evaluation 验证、Quality Governance 决策、Release Management 发布。

## 1. 阶段总览

| 阶段 | 名称 | 目标 | 当前状态 |
|---|---|---|---|
| P0 | 评测完整性与治理基础 | 评测结果可信，能证明一次评测是否真正完成 | **已完成并部署（rev `c1ccd188`，E2E PASS，P1 放行 = YES）** |
| P1 | 评测能力闭环与回归体系 | 能发现版本退化、定位问题、驱动改进 | **已完成并冻结（rev `2dc09c4b`，Baseline 回滚与 Regression FAIL 真 PG 验证通过）** |
| P2 | 质量治理与发布准入 | 接入 Agent 生命周期，形成发布准入和质量档案 | **已完成并冻结（rev `7542cc04`，Final Audit 2 真 PG / CI / E2E 通过）** |
| P3 | Release Management & Quality Operations | 发布准入、授权、部署状态、人工回滚与发布审计闭环 | **已完成并重新冻结（rev `01bd5919`，CI / 真 PG / 终态保护 E2E 通过）** |
| P4 | Online Quality Feedback & Continuous Optimization | 线上 Trace 采样、质量异常、反馈、Dataset Candidate 与 Judge 校准 | **Plan 已编制，待评审冻结后实施（预计 6～8 工作日）** |
| UX | Frontend UX Refactor | 把 P0～P3 串成顺畅操作路径，消除手工 ID、状态错配与 JSON 暴露 | **Plan 已编制，建议先于 P4 实施** |

## 2. P0 — Agent Evaluation Integrity & Governance Foundation

**目标**：评测结果可信，任何 PASS 都有真实、完整、可追溯的证据。

### 范围

- Run / Case / Score / Run Metric 数据模型完善。
- Langfuse Score 精确关联与完整性校验。
- Safety 状态真实表达，Gate 防止误 PASS。
- Evaluation Execution Policy，隔离副作用。
- Tenant 数据隔离、Fingerprint、Forensic Snapshot。
- 完整故障注入与验收测试。

### 当前产物

- `docs/plans/plan-evaluation-integrity-p0-2026-12-04.md`（v2）
- 详细任务 P0-0 ~ P0-6、迁移 024 设计、验收矩阵、反向故障注入表。

### 进入下一阶段的条件

- P0-0 决策冻结并同步 Spec。
- 024 迁移、Gate、Orchestrator、ExecutionPolicy、API 一致性全部验收通过。
- 故障注入矩阵全部满足"不能假 PASS"。
- 按部署清单只构建分发一次并完成 E2E 取证。

## 3. P1 — Evaluation Regression & Capability Closure

**目标**：从"执行一次测试并得出分数"变成"可以持续比较 Agent 版本质量"。

### 范围

1. **Baseline Regression**：新旧版本对比、统计回归、CI 方式可读。
2. **Dataset / Evaluator / Agent Version 版本化**：让每次结果绑定到可复现的真值与评分逻辑。
3. **前端评测任务闭环**：任务创建、执行状态、历史记录、详情展示。
4. 多维评测指标与分层分析（Router / RAG / SQL / Tool / Safety）。
5. Trace → Evaluation 的失败样本回流。
6. 评测任务异步化、并发控制、取消、超时。
7. Gate 支持可配置 Quality Profile。

### 本阶段优先级

最值得优先的三项：

1. Baseline Regression
2. Dataset / Evaluator 版本化
3. 前端评测任务闭环

### 进入条件

- P0 验收通过（当前未满足：P0 Plan §9.5 判定 P1 实施放行 = NO）。
- 编制 `Plan · Evaluation Regression & Capability Closure（P1）`，明确数据模型、验收标准和实施范围。
  **已编制**：`docs/plans/plan-evaluation-regression-p1-2026-12-06.md`（范围 = 前三项 + 真异步 + Profile 配置化；待评审冻结）。

### 不做

- 发布阻断、CI/CD 强制门禁、质量评分卡（P2）。
- 在线采样、用户标注闭环（P3）。

## 4. P2 — Agent Quality Governance & Release Gate

**目标**：将评测体系接入 Agent 生命周期，形成质量治理和发布准入机制。

### 范围

- Agent / Capability / Prompt / Model 版本质量档案。
- Release Gate：发布前自动评测。
- CI/CD 评测集成。
- Quality Scorecard：Agent 质量评分卡。
- 多环境质量对比（dev / staging / production）。
- 质量趋势分析、风险预警。
- 评测审批、审计、发布证据链。

### 进入条件

- P1 验收通过。
- P2 Plan 已编制：`docs/plans/plan-agent-quality-governance-release-gate-p2-2026-12-07.md`；待 P2-0 决策冻结后实施。

### 不做

- 在线 Trace 自动评测、用户反馈闭环（P4）。

## 5. P3 — Release Management & Quality Operations

**目标**：把 P2 的 Release Gate 与 Approval 变成受控发布流程，并把发布结果与质量证据绑定成审计闭环。

### 范围

- Release Artifact / Version 管理。
- Release Approval 消费 P2 Gate 与 Approval。
- 发布前验证：Artifact 指纹、Gate 新鲜度、部署身份、环境一致性。
- 部署状态管理与 manual-only deployment adapter。
- 部署结果与质量证据关联。
- 人工回滚意图与结果登记。
- Release Audit Trail。

### 当前产物

- `docs/plans/plan-release-management-p3-2026-12-07.md`

### 进入条件

- P2 Freeze Evidence 完成。
- P2 真环境复核通过。
- 未满足前只能做 P3 Plan，不得进入 P3 代码实施。

### 不做

- 在线 Trace 自动采样与评测。
- 用户反馈、人工标注、专家仲裁。
- 自动回滚执行器。
- 自动灰度决策。

## 5.1 P4 — Online Quality Feedback & Continuous Optimization

**目标**：把线上真实运行情况接回评测体系，回答发布后质量是否下降，以及哪些线上问题应进入下一轮评测。

### 范围

- 线上 Trace 采样、脱敏与 Release / Artifact 绑定。
- 线上 Score / Metric 与质量异常 Incident。
- 用户反馈、人工标注与审核。
- Dataset Candidate 生成与人工审核。
- Evaluator / Judge 校准报告。
- 前端审核闭环。

### 当前产物

- `docs/plans/plan-online-quality-feedback-p4-2026-12-09.md`

### 进入条件

- P0～P3 已收官。
- P4-0 决策冻结与 Spec 完成后进入实施。
- 预计工期 6～8 个工作日。

## 6. 当前下一步

1. 评审并冻结 `docs/plans/plan-frontend-ux-refactor-2026-12-11.md`。
2. 先实施 UX-1 质量与发布中心重构，再实施 UX-2 全局交互规范。
3. P4 Plan 暂缓实施；在线质量反馈不在 UX 重构前开工。
4. P0～P3 不再叠加功能，只做运行观察与问题登记。

## 7. 明确澄清

- P0、P1、P2、P3 均已完成并冻结。
- P0～P3 横向契约已收口并完成真环境验证。
- CI 已拆分为确定性 / HA / Assembly / 外网 live / LLM 五层；外网 live 与 LLM 为非阻断手动层。
- 前端 UX 重构 Plan 已形成，尚未进入实施。
- P4 Plan 已形成，尚未进入实施；其优先级排在 UX 重构之后。
- `Agent Platform Quality & Release Lifecycle v1.0` 的核心链路已完成；当前主要缺口是产品操作体验，而不是底层能力。
