# Spec：Agent Quality Governance & Release Gate — 2026-12-07

> 类型：Spec（P2 做什么 / 对外契约 / 不变量）。
> 对应 Plan：`docs/plans/plan-agent-quality-governance-release-gate-p2-2026-12-07.md`。
> 状态：Final Audit 2 完成本地审核、CI 与真环境复核；P2 正式冻结。`RELEASE_GATE_ENABLED` 默认 False，部署态显式开启后再消费 Gate。
> **V1 覆盖关系（2026-12-18）**：本 Spec 为历史冻结契约，其中 `ACCEPTED_WITH_RISK` 风险接受 API / 不变量属于历史设计。Agent Release Assurance V1 由 `docs/adr/0022-agent-release-eligibility-boundary.md` 覆盖：V1 不暴露 accept-risk 接口、不允许新建风险接受，只有 Gate PASS + APPROVED 可发布；历史 `ACCEPTED_WITH_RISK` 记录仅供审计读取。历史风险接受验收用例不作为 V1 验收条件。冻结的 Gate 判决语义、证据契约与幂等不变量不变。

## 1. 职责边界

- Evaluation 负责执行评测并产出 P0/P1 证据：Run / Score / Run Metric / RUN_GATE / COMPARE。
- Quality Governance 只消费这些证据，生成 Release Gate、Evidence Hash、Scorecard 与 Approval。
- Release Management 消费 Gate 与 Approval，执行发布或回滚。
- P2 不重新评分，不执行部署，不调用 rollout，不自动回滚。

## 2. 核心不变量

1. Release Gate 的 PASS / FAIL / INCONCLUSIVE / ERROR 不能被人工审批改写。
2. Approval 状态（PENDING / APPROVED / REJECTED / ACCEPTED_WITH_RISK）与 Gate 状态独立保存。
3. 风险接受不是质量 PASS。
4. 证据必须验证租户归属、源记录存在性与 hash；缺失或不一致不得 PASS。
5. Profile 必须绑定候选 Run 的真实 Profile；客户端不能指定更高等级 Profile 来放大 PASS 语义。
6. Compare 必须绑定 Candidate、Baseline、Dataset、Evaluator Version 与 Profile；错绑不得参与判决。
7. CI/CD 重试必须幂等；同 release 下指纹变化必须 409。
8. 任何 PASS 都能回溯到 Run ID、Score ID、Metric ID、RUN_GATE ID、Compare ID、git rev、image digest。

## 3. Release Gate

### 3.1 状态

| 状态 | 含义 |
|---|---|
| PASS | 必需证据齐全，候选 Gate PASS，Compare（如启用）PASS |
| FAIL | 候选 Gate 或 Compare 任一为 FAIL |
| INCONCLUSIVE | 证据不全、不可比、Profile 要求未满足 |
| ERROR | 证据引用错误、hash 不匹配、服务异常 |

### 3.2 幂等键

`(tenant_id, release_id, profile, candidate_fingerprint)`

- 相同键重复请求返回既有 Gate。
- 同 release 下不同候选指纹返回 409。
- 创建 Gate、写 Evidence、计算 Decision 必须在同一事务内完成。

### 3.3 Candidate Profile 绑定

- `req.profile` 必须属于服务端允许集合。
- `req.profile == candidate_run.profile`。
- `full_agent_profile` 要求 RUN_GATE detail 中 `safety_status=PASS`。
- 未知 Profile 不得 PASS。

### 3.4 Compare 绑定

Compare 结果必须同时满足：

- `result_type=COMPARE`；
- `result_detail.candidate_run_id == gate.candidate_run_id`；
- `result_detail.baseline_run_id == gate.baseline_run_id`；
- `result_detail.comparable=true`；
- Candidate 与 Baseline 的 dataset_sha256 / evaluator_version / profile 一致。

## 4. Evidence Contract

| 类型 | router_quality_profile | full_agent_profile |
|---|---|---|
| RUN | 必须 | 必须 |
| RUN_GATE | 必须 | 必须 |
| METRIC | 必须 | 必须 |
| SCORE | 必须 | 必须 |
| POLICY | 必须 | 必须 |
| DEPLOYMENT | 必须 | 必须 |
| COMPARE | 配置 compare_result_id 时必须 | 同左 |
| SAFETY | 不要求 | 必须 |

证据源：

- 真实表证据在写入与判决前都校验 `tenant_id` 与源记录存在性。
- hash 为规范化 JSON 的 SHA-256，剔除 key/token/secret/password/credential 字段。
- POLICY / DEPLOYMENT 为虚拟证据，由服务端 payload 计算 hash。

## 5. Approval

- 审批人来自服务端身份断言，不接受请求体 actor。
- 非 PASS Gate 不得 APPROVED。
- ERROR Gate 不得 ACCEPTED_WITH_RISK。
- ACCEPTED_WITH_RISK 不修改 Gate 判决。
- Approval Hash 覆盖 gate_id、decision、state、actor、reason、created_at 与证据引用集合。

## 6. Scorecard

- 指标字段使用 `evaluation_run_metrics.aggregate_value`。
- 只统计 `run_status=COMPLETED` 且 `evidence_status=COMPLETE` 的 Run。
- 每个 Run 只计一次；Gate 取最新 RUN_GATE。
- 按 image_digest / service_config_version 过滤候选部署来源。
- 唯一键包含 `window_start` 与 `window_end`。
- 环境来自 scorecard scope，不凭空声称 Run 属于某环境。
- `route_accuracy_mean` 统计上述有效部署样本（包含 Gate FAIL / INCONCLUSIVE）的 metric 均值；不是“仅 PASS 版本均值”。
- `pass_count` 单独统计上述样本中 Gate PASS 数量；`metric_sample_count` 可小于 `run_count`（LEFT JOIN 后缺失 metric 不进入均值）。

## 7. Environment Compare

以下任一不一致时只展示快照，不给出可比结论：

- scope_key；
- profile；
- window_start / window_end；
- image_digest；
- service_config_version。

## 8. API 契约

- `POST /quality/release-gates/evaluate`
- `GET /quality/release-gates`
- `GET /quality/release-gates/{id}`
- `GET /quality/release-gates/{id}/evidence`
- `GET /quality/release-gates/{id}/approvals`
- `GET /quality/release-gates/{id}/replay`：只读复算，verdict 为 `MATCH / DECISION_MISMATCH / EVIDENCE_INVALID / POLICY_VERSION_MISMATCH / REPLAY_ERROR`
- `POST /quality/release-gates/{id}/approve`
- `POST /quality/release-gates/{id}/accept-risk`
- `POST /quality/scorecards`
- `GET /quality/scorecards`
- `GET /quality/trends`
- `GET /quality/environments/compare`

查询端点受 `evaluation.view` 保护；审批端点分别受 `release_gate.approve` 与 `release_gate.accept_risk` 保护。`RELEASE_GATE_ENABLED=false` 时返回 404。

## 9. CI/CD

`scripts/release_gate_check.py`：

- 调用 `/quality/release-gates/evaluate`；
- PASS 返回 0；
- 其他状态或 HTTP 错误返回非零；
- 不执行部署，不打印 token。

## 10. 明确不做

- 在线 Trace 采样与评测。
- 用户反馈、标注、专家仲裁。
- 自动回滚执行器。
- 语义化 Agent Version 树。
- 第二套评分器或 Judge 校准。
