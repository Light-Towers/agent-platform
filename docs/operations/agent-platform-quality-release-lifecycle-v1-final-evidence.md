# Agent Platform Quality & Release Lifecycle v1.0 — Final Evidence

> 日期：2026-12-08  
> 分支：`feat/evaluation-integration-2026-12-04`  
> 远端 HEAD：`4869d721`  
> 结论：**P0～P3 核心质量发布链路冻结；横向契约验证通过；CI 分层完成。**  
> 边界：P4 在线质量反馈未立项，不属于本清单。

## 1. 冻结锚点

| 阶段 | 冻结代码 rev | 交付能力 |
|---|---|---|
| P0 Evaluation Integrity | `c1ccd188` | Run / Case / Score / Metric / RUN_GATE 可信，防假 PASS |
| P1 Regression & Capability Closure | `2dc09c4b` | Baseline、Compare、Paired Regression、异步任务闭环 |
| P2 Quality Governance & Release Gate | `7542cc04` | Release Gate、Approval、Evidence、Scorecard、Environment Compare |
| P3 Release Management | `01bd5919` | Release Artifact、Validate / Authorize、Deploy / Rollback、Audit |
| 横向契约收口 | `d91bc104` | P0～P3 阶段间身份、证据、状态和策略契约 |
| CI 分层 | `a20dc0eb` / `4869d721` | 确定性门禁 / HA / Assembly / live / LLM 分层 |

## 2. 各阶段证据

### P0

- E2E：`e2e-ed0e6d22`
- 结果：12 success + 3 skipped，Gate PASS
- 关键能力：
  - Evidence Status Fail Closed。
  - Score 与 Trace 精确关联。
  - ExecutionPolicy 防绕过。
  - 三层指纹与 Forensic Snapshot。

### P1

- 真 PG 验证：
  - Baseline 事务回滚。
  - Regression FAIL。
  - 026/027 schema up/down。
- 结果：Baseline 切换不会出现无基线窗口；Compare 语义完整。

### P2

- Final Audit 2 Freeze Evidence：
  - rev `7542cc04`
  - 028/029/030 真 PG 验证。
  - Release Gate PASS / FAIL / 风险接受。
  - Scorecard 只统计 VERIFIED 部署。
  - Approval 事务 + Gate 行锁。
- 结论：P2 正式冻结。

### P3

- Re-Freeze Evidence：
  - rev `01bd5919`
  - 031 真 PG。
  - 并发 Release 创建。
  - Deploy / Rollback 状态机。
  - 终态 Validate 拒绝。
- 结论：P3 正式冻结。

## 3. 横向契约证据

代码 rev：`d91bc104`  
真环境 Pod 验证通过：

```text
artifact_mismatch_rejected:
  config: true
  environment: true
  git: true
  image: true
  release: true

compare_result_id_present: true
evidence_source_change_rejected_authorize: true
validated_status: READY
```

含义：

- P2 Gate 的 PASS 不能用于另一个 Artifact。
- Environment / Git / Image / Config / Release ID 任一不一致都会拒绝。
- 底层 Score 变化后 Authorize 拒绝。
- Compare Result ID 可由 API 返回。
- 正常 Gate 可 Validate 到 READY。

详见：`docs/plans/plan-cross-stage-contract-hardening-2026-12-08.md`

## 4. CI 分层证据

- `agent-platform-ci`：success
- `agent-platform-ha`：success
- `agent-platform-ha-assembly`：success
- `agent-platform-ci-live`：手动、非阻断
- `eval-llm`：手动、非阻断

详见：`docs/operations/ci-layering.md`

冻结语义必须按层区分：

- Deterministic CI：必须绿，代码冻结硬条件。
- HA / PostgreSQL：仅当变更涉及 runtime / migration / HA 测试时是硬条件。
- Assembly：仅当变更涉及镜像、compose、装配路径时是硬条件。
- Live External：补充证据，手动、非阻断。
- LLM Evaluation：独立质量雷达，手动、非阻断。

主 CI 绿灯不再代表外网 live 或 LLM 评测通过。

## 5. 已回答的核心问题

| 问题 | 当前回答 |
|---|---|
| 当前 Agent 的哪个版本通过了评测？ | P0 Run / P1 Compare / P2 Gate 绑定候选指纹 |
| 评测依据是什么？ | Score / Metric / Evidence Hash / Gate Result |
| 数据集和评测器版本是什么？ | Run / Compare 固化 dataset_sha256 / evaluator_version |
| 相比 Baseline 是否回归？ | P1 Compare 与 Regression 判定 |
| 当前部署代码、镜像、配置是否可信？ | P2 trusted deployment registry + VERIFIED provenance |
| 这个版本是否允许发布？ | P2 Gate + Approval + P3 Validate / Authorize |
| 谁批准了发布？ | P2 Approval + P3 Release Authorization，服务端身份 |
| 发布后质量是否下降？ | P4 范围，未实现 |
| 质量问题如何进入下一轮评测？ | P4 范围，未实现 |

## 6. 已知边界

- P4 在线质量反馈未立项。
- 生产 CI/CD 签名回调、nonce 防重放未实现；P3 为 manual-only callback。
- Audit 为 append-only 业务审计，不是防篡改 Hash Chain。
- P0 证据写入已在服务层对 Score / Run Metric / Case / Metadata / Evidence Status / External IDs / Fingerprints 做事务内 Run 行锁；DB 级 trigger 不可变仍未实现。
- Evaluation Worker 已实现 worker_id / lease_until / heartbeat_at 租约与过期回收；全局并发上限仍是单进程 semaphore，不是集群级配额。

## 7. 最终结论

**Agent Platform Quality & Release Lifecycle v1.0 的核心链路已经冻结：**

```text
Evaluation → Regression → Quality Governance → Release Management → Audit
```

该结论不包括 P4 在线质量反馈与持续优化闭环。P4 应在单独的 Plan 和审核后立项。
