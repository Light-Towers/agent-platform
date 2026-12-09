# Plan：Online Quality Feedback & Continuous Optimization（P4）— 2026-12-09

> 类型：Plan（做什么 / 边界 / 验收），对应 `docs/plans/roadmap-agent-evaluation-2026-12-04.md`。
> 状态：**方案阶段，未开工、未改代码、未部署**。
> 前置：P0～P3 已收官，`Agent Platform Quality & Release Lifecycle v1.0` 核心链路已冻结。
> 目标工期：P4 v1 预计 **6～8 个工作日**；不含大范围真实模型批量评测。

## 0. 结论与边界

P4 不是再做一个评测引擎，也不是继续扩 P2/P3。P4 只回答 P0～P3 无法回答的两个问题：

1. **发布后线上真实质量是否下降？**
2. **哪些线上问题应该进入下一轮评测？**

职责链：

```text
线上请求 / Trace
   ↓
采样与脱敏
   ↓
线上质量评测
   ↓
Incident / Feedback
   ↓
Dataset Candidate / Judge Calibration
   ↓
下一轮 Evaluation Run
   ↓
新 Release Gate / Release Management
```

P4 产出的是**反馈证据与候选输入**，不直接改生产流量、不直接改 Dataset、不直接改 Evaluator。

## 1. P4-0 决策冻结

| 决策项 | 推荐结论 | 理由 |
|---|---|---|
| 范围 | P4 v1 只做反馈闭环，不做自动干预 | 风险控制，避免生产副作用 |
| Trace 来源 | 优先复用 Langfuse / 现有 Trace 查询能力 | 不新建可观测平台 |
| 采样 | 服务端配置采样率，按 tenant / profile / release 记录 | 避免全量成本和数据暴露 |
| 脱敏 | 所有样本入库前脱敏，原始敏感字段不落库 | 合规与最小数据原则 |
| 线上评测 | 复用 P0/P1 的 Score / Metric / Gate 语义 | 不建第二套评分体系 |
| 线上状态 | 独立 `online_quality_incident`，不修改 P2 Gate | 在线异常不能直接回写历史 Gate |
| 用户反馈 | 作为 evidence，不自动进入 Dataset | 必须人工审核 |
| Dataset | 只生成 candidate，不自动合并 golden | 防止线上噪声污染评测集 |
| Judge | 只生成 calibration report，不自动改 Evaluator | 保持可审计 |
| 自动动作 | 不做自动回滚、自动发布、自动切流 | 保持人工决策 |
| 迁移编号 | 从 034 起 | 避免占用 P0～P3 编号 |
| 分支 | 当前 `feat/evaluation-integration-2026-12-04`，按提交粒度回滚 | 与前序一致 |

## 2. 目标架构

```text
Observability / Langfuse
        ↓
P4 Trace Sampler
        ↓
P4 Evidence Store
  ├─ Observation
  ├─ Online Score
  ├─ Feedback
  └─ Incident
        ↓
P4 Review / Calibration
  ├─ Dataset Candidate
  └─ Judge Calibration Report
        ↓
P0/P1 Evaluation
        ↓
P2 Gate
        ↓
P3 Release
```

P4 与现有模块的关系：

- P0/P1：提供评测语义与外部 Score 回查能力。
- P2：提供发布版本、Gate、Scorecard 的可比基线。
- P3：提供 release_id / artifact_id / deployment_id 绑定。
- P4：把线上样本与问题回流为下一轮评测候选。

## 3. 数据模型（建议迁移 034）

### 3.1 `online_quality_observations`

- `id`, `tenant_id`
- `trace_id`, `observation_id`
- `release_id`, `artifact_id`, `deployment_id`
- `agent_id`, `profile`
- `environment`
- `sampling_policy`
- `redacted_payload JSONB`
- `captured_at`
- 唯一键：`(tenant_id, trace_id, observation_kind)`

### 3.2 `online_quality_scores`

- `id`, `tenant_id`, `observation_id`
- `name`, `value`, `metric_version`
- `evaluator_version`, `policy_version`
- `score_source`
- `created_at`
- 唯一键：`(tenant_id, observation_id, name, metric_version)`

### 3.3 `online_quality_incidents`

- `id`, `tenant_id`
- `release_id`, `artifact_id`
- `scope_key`, `environment`
- `severity`
- `status`（OPEN / CONFIRMED / IGNORED / RESOLVED）
- `reason`
- `evidence_hash`
- `created_at`, `resolved_at`
- 唯一键：`(tenant_id, release_id, scope_key, incident_type)`

### 3.4 `feedback_items`

- `id`, `tenant_id`
- `observation_id`, `release_id`
- `source`（USER / SUPPORT / MANUAL / SYSTEM）
- `severity`
- `payload_hash`
- `status`（PENDING / CONFIRMED / REJECTED）
- `actor`, `created_at`

### 3.5 `dataset_candidates`

- `id`, `tenant_id`
- `observation_id`, `incident_id`
- `dataset_item_id`
- `reason`
- `status`（PROPOSED / APPROVED / REJECTED / EXPORTED）
- `reviewer`, `target_dataset_version`
- `created_at`, `reviewed_at`

### 3.6 `evaluator_calibration_reports`

- `id`, `tenant_id`
- `evaluator_version`
- `metric_name`
- `agreement_rate`
- `sample_count`
- `drift_detail JSONB`
- `created_at`

要求：

- tenant 复合外键与唯一键。
- 所有 payload hash 使用规范化 JSON SHA-256。
- 审计字段 append-only。
- 敏感字段不落库。

## 4. 服务层

### 4.1 Trace Sampling

- `sample_trace()`：按策略采样线上 Trace。
- `redact_payload()`：密钥、token、PII、敏感字段删除。
- `bind_release_context()`：绑定 release_id / artifact_id / deployment_id。
- 采样策略由服务端配置，不接受请求体任意指定。

### 4.2 Online Scoring

- `record_online_score()`：保存线上评测结果。
- `evaluate_observation()`：调用已有 evaluator 语义评估采样 Trace。
- 不修改 P0 Run / Score 表，线上 Score 独立存储。

### 4.3 Incident Detection

- `detect_quality_drop()`：按 release / environment / profile / window 比较。
- `open_incident()`：生成线上质量事件。
- `update_incident_status()`：人工确认 / 忽略 / 解决。

### 4.4 Feedback

- `create_feedback()`：记录用户 / 客服 / 人工反馈。
- `review_feedback()`：确认或拒绝。
- `link_feedback_to_incident()`：关联到质量事件。

### 4.5 Dataset Candidate

- `propose_dataset_candidate()`：从确认问题生成候选。
- `review_dataset_candidate()`：人工审核。
- `export_candidates()`：导出到下一轮数据集准备流程，不自动合并。

### 4.6 Calibration

- `build_calibration_report()`：比较自动 Score 与人工标注。
- `list_calibration_reports()`。
- 只报告，不自动改 evaluator。

## 5. API

- `POST /quality/online/observations`
- `GET /quality/online/observations`
- `POST /quality/online/scores`
- `POST /quality/online/incidents/detect`
- `GET /quality/online/incidents`
- `POST /quality/online/incidents/{id}/status`
- `POST /quality/online/feedback`
- `POST /quality/online/feedback/{id}/review`
- `POST /quality/online/dataset-candidates`
- `POST /quality/online/dataset-candidates/{id}/review`
- `POST /quality/online/calibration-reports`
- `GET /quality/online/calibration-reports`

权限：

- `online_quality.view`
- `online_quality.ingest`
- `online_quality.review`
- `online_quality.export`

## 6. 前端

- 线上质量总览：
  - release
  - environment
  - profile
  - online score
  - incident count
- Incident 列表与详情：
  - 关联 Trace
  - 关联 Release / Artifact
  - 证据 Score
  - 状态流转
- Feedback 审核：
  - 来源
  - severity
  - payload hash
  - 确认 / 拒绝
- Dataset Candidate 审核：
  - 原始 observation
  - 建议 dataset item
  - reviewer
  - approve / reject / export
- Judge Calibration：
  - agreement rate
  - drift detail
  - evaluator version

## 7. 验收矩阵

| 验收项 | 通过标准 |
|---|---|
| Trace 绑定 | 每个 observation 能回溯到 release / artifact / deployment |
| 脱敏 | 敏感字段不落库；payload hash 可验证 |
| 线上 Score | 独立表保存，不污染 P0 Run / Score |
| Incident | 质量下降能生成事件，且状态可追踪 |
| Feedback | 用户 / 人工反馈不能自动进入 Dataset |
| Dataset Candidate | 必须人工审核后才可 export |
| Calibration | 报告可追溯 evaluator_version 与样本数 |
| 权限 | viewer 只能看 ingest/review/export 需独立权限 |
| 租户 | 跨租户访问一律拒绝 |
| 审计 | 所有状态变化有事件 hash |

## 8. 故障注入

| 场景 | 预期 |
|---|---|
| 缺 release context | observation 拒绝或标 UNKNOWN 且不参与 Incident |
| 脱敏失败 | 样本不落库 |
| 重复 Trace 采样 | 幂等返回原 observation |
| 线上 Score 重复写入 | 同 metric_version 幂等 |
| Incident 重复检测 | 同 release/scope/window 不重复创建 |
| Feedback 重复提交 | 按 payload hash 幂等 |
| Candidate 未审核直接 export | 拒绝 |
| Calibration 样本不足 | 生成 INCONCLUSIVE，不自动生成结论 |
| 跨租户访问 | 404 |
| 无权限 review/export | 403 |

## 9. 执行顺序

1. P4-0 决策冻结。
2. Spec 编写：`docs/specs/spec-online-quality-feedback-2026-12-09.md`。
3. 迁移 034 + 服务层。
4. API + 权限矩阵。
5. 前端页面。
6. 故障注入测试。
7. 本地审核。
8. 冻结版本一次性 CI / HA / Assembly / E2E。
9. P4 Freeze。

## 10. 明确不做

- 自动回滚。
- 自动切流。
- 自动改 Dataset。
- 自动改 Evaluator / Judge。
- 新评分引擎。
- 生产 Trace 全量入库。
- 密钥 / token / PII 入库。
- 重新设计 P0～P3。

## 11. 工期估算

| 阶段 | 时间 |
|---|---|
| P4-0 Plan / Spec | 0.5～1 天 |
| P4-1 Trace 采样与脱敏 | 1～1.5 天 |
| P4-2 Online Score / Incident | 1～1.5 天 |
| P4-3 Feedback / 人工标注 | 1 天 |
| P4-4 Dataset Candidate / Calibration | 1～1.5 天 |
| P4-5 前端 / 测试 / 冻结 | 1.5～2 天 |

**P4 v1 总估：6～8 个工作日。**
