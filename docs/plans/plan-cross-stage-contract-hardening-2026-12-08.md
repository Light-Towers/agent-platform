# Plan：P0～P3 跨阶段契约收口 — 2026-12-08

> 状态：**横向契约收口完成本地审核、GitHub CI 与真环境横向 E2E；P0～P3 跨阶段契约验证通过**。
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

## 5. 真环境证据（2026-12-08）

| 项 | 读数 |
|---|---|
| 验证 rev | `d91bc104de9117fee9596bce78bb0d9b064519d1` |
| 镜像 digest | `sha256:1b8f2b224d16dbc757767ab64dcebc5799275cf49d39d80ea33a376341990bd8` |
| Pod | `agent-platform-774dcf4bb-vwpll` Running/Ready |
| GitHub CI | `agent-platform-ci` success；`agent-platform-ha-assembly` success；HA 未触发（本次未改 migration SQL） |
| Artifact 身份 | image / git / config / environment / release_id 任一不一致均 409 |
| Evidence 变化 | 修改底层 Score 后 Authorize 被拒绝；恢复后不污染 Gate |
| Compare Result | `save_gate_result` 返回真实 `compare_result_id`，API 已透传 |
| Validate | 正常 Gate 得到 READY |
| 模型额度 | 未调用真实模型 |

结论：**P0～P3 横向契约验证通过。** 各阶段仍保留独立冻结证据；本轮不进入 P4。

## 6. Final Hardening（H-07～H-10）

| 编号 | 问题 | 修复 |
|---|---|---|
| H-07 | 多副本启动误杀其他 Pod 的 Run | 迁移 032 增加 `worker_id` / `lease_until` / `heartbeat_at`；启动时只回收租约已过期 Run；后台任务获取、续租、释放租约 |
| H-08 | Gate 身份字段缺失可绕过比较 | 关键身份字段必须非空且逐项相等；create_release 在事务内重新锁定 Gate 并重验 |
| H-09 | 终态 Run Metadata 可改 | `update_run_metadata()` 增加终态检查与 tenant 条件 |
| H-10 | 主 CI 绿不等于 live / LLM 绿 | 最终证据明确 Deterministic / HA / Assembly / Live / LLM 五层语义 |

本地审核：专项 50/50；确定性根套件 `1743 passed / 14 skipped / 32 deselected`；ruff / 架构 / 迁移静态门禁全绿。

## 7. 收官前最后一轮（2026-12-08）

| 项 | 修复 |
|---|---|
| CI 治理测试 | 适配新分层：runtime 变更要求 CI + HA；部署变更要求 Assembly；freeze-check 包含三者 |
| Workflow 配置触发 | 主 CI 路径覆盖 `.github/workflows/**` |
| H-02 证据不可变 | Score / Metric / Case / Metadata / Evidence Status / External IDs / Fingerprints 均在同一事务内锁定 Run 后写入 |
| Deployment 身份闭环 | Deployment Intent 固化 Artifact 的 image_digest / config_version；成功回调必须提供并匹配身份 |
| H-06 Scorecard 身份 | 迁移 033 将 `metric_version` 纳入持久化字段与唯一键；环境对比分组同步纳入 |

本地审核：专项 106 passed；确定性根套件 `1748 passed / 14 skipped / 32 deselected`；ruff / 架构 / 迁移静态门禁全绿。
