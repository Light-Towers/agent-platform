# Plan：P0～P3 跨阶段契约收口 — 2026-12-08

> 状态：**横向契约收口完成本地审核（专项 67/67、全量 `1353 passed / 37 skipped / 5 skill_live 外网超时（已忽略）`），真环境复核待授权**。
> 背景：P0/P1/P2/P3 单独冻结后，横向审计发现阶段间数据契约仍有缺口。本轮只收口契约，不进入 P4。

## 1. 本轮修复

| 编号 | 问题 | 修复 |
|---|---|---|
| H-01 | P3 Release Artifact 未强绑定 P2 Gate Candidate | `create_release()` / Validate / Authorize 校验 release_id、environment、git_rev、image_digest、config_version 与 Gate 一致 |
| H-02 | Evidence Source 变化后仍可能授权 | P0 终态 Run 禁止写入 Score / Run Metric；P3 Authorize 前重算 Gate Evidence Source Hash |
| H-03 | Compare Result ID 无法从 API 获取，GET 接口产生写入 | Compare 改为 POST，返回 `compare_result_id`；前端同步 |
| H-04 | `baseline_required` 未在 P2 执行 | P2 决策读取策略快照；Policy Hash 不一致拒绝；要求 baseline 但无 Compare 时 INCONCLUSIVE |
| H-05 | Evaluation 孤儿 Run 未在启动恢复 | lifespan 启动时调用 `mark_orphan_runs()` |
| H-06 | Scorecard 未限定 Metric Version | Scorecard 显式按 `metric_version` 过滤，默认 v1 |

## 2. 已知边界

- H-02 的 P0 证据冻结当前覆盖 Score / Run Metric；Run Metadata、Forensic Snapshot、Case 输出的不可变约束仍属后续增强。
- H-05 当前只做孤儿 Run 标记 ERROR；分布式 worker lease / heartbeat / 全局并发上限未在本轮实现。
- 回调认证仍是 manual-only，不是生产 CI/CD 签名回调。
- Audit 仍是 append-only 业务审计，不是防篡改 Hash Chain。

## 3. 验收条件

- P0～P3 相关专项与全量测试通过。
- 真实 PostgreSQL HA 通过。
- P2/P3 真环境 E2E 复核：
  - Artifact 不一致 409。
  - Environment 不一致 409。
  - 证据源变化后 Authorize 拒绝。
  - Compare Result ID 可由 API 返回。
  - baseline_required 策略生效。
  - Scorecard metric_version 口径生效。

## 4. 不做

- P4 在线质量反馈。
- 自动发布与自动回滚。
- 对 P0 Run 证据做全面 database trigger 级不可变约束。
- 重新设计 Evaluation Worker 调度体系。
