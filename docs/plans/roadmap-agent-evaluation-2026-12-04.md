# Roadmap：Agent Evaluation 演进路线 — 2026-12-04

> 类型：Roadmap（阶段边界 / 依赖 / 进入条件），不是实施 Plan。
> 当前状态：**P0/P1 已完成并部署；P2 已有详细 Plan，待 P2-0 决策冻结后实施；P3 只有方向。**
> 关联：`docs/plans/plan-evaluation-integrity-p0-2026-12-04.md`、`docs/plans/plan-evaluation-regression-p1-2026-12-06.md`、
> `docs/plans/plan-agent-quality-governance-release-gate-p2-2026-12-07.md`。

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
| P2 | 质量治理与发布准入 | 接入 Agent 生命周期，形成发布准入和质量档案 | **已有 Plan（`plan-agent-quality-governance-release-gate-p2-2026-12-07.md`），待评审冻结后实施** |
| P3 | 在线质量反馈与持续优化 | 离线评测与线上真实质量形成持续闭环 | 长期方向 |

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

- 在线 Trace 自动评测、用户反馈闭环（P3）。

## 5. P3 — 在线质量反馈与持续优化

**目标**：离线评测与线上真实质量形成持续闭环。

### 范围

- 生产 Trace 自动采样与评测。
- 用户反馈、人工标注、专家仲裁。
- 在线质量监控及异常检测。
- 失败样本自动进入 Dataset 候选集。
- Dataset 持续演进与回归测试。
- Evaluator / Judge 校准。
- 质量问题定位与优化建议。

### 进入条件

- P2 稳定后单独立项；本 roadmap 只记录方向，不展开实施细节。

## 6. 当前下一步

1. 冻结 P0 方案 §1 的决策项。
2. 按 P0 Plan 在当前 `feat/evaluation-integration-2026-12-04` 分支实施（用户已确认不另开分支）。
3. P0 完成后再启动 P1 Plan 编制。
4. P1/P2 不得提前开工；不得把 P0 基础问题顺延。

## 7. 明确澄清

- 当前**不是**已经有 P0/P1/P2 三套实施方案。
- 当前只有：**P0 详细 Plan** + **P1/P2/P3 方向**。
- P1/P2 的 Plan 需要在对应阶段开始前单独编制，并与本 roadmap 对齐。
