# Plan：评测执行权与发布证据完整性收口（2026-12-13）

## 目标

修复最新横向审计中的两个 P1：

1. Evaluation Worker 心跳续租失败后仍继续执行，可能与新 owner 并发写 Score / Trace / Evidence；
2. Release Gate 决策按 run_id 取最新 RUN_GATE，可能消费与 gate evidence 绑定不同的记录。

并收紧两个边界：

- `SchedulerStore.enqueue_bounded()` 默认兼容实现不能继续给第三方 Store 提供非原子旁路；
- Runtime Lease / Scheduler 修改应自动触发 HA workflow。

## 影响面

- `evaluation_router.py` / `evaluation_service.py` / `evaluation/orchestrator.py`
- `release_gate_service.py` / `evaluation_service.py`
- `execution_scheduler.py`
- `.github/workflows/ha.yml`
- 专项测试

## 迁移策略

- Worker 失租采用 cooperative cancellation：心跳设状态 + 执行器在每个 case / 写入前检查；
- 保留 `run_status` 终态保护；失租后旧 worker 只能停止，不能把 run 标成 SUCCESS；
- Release Gate 决策只消费 gate evidence 绑定的 RUN_GATE `evidence_id`，并复核 hash；
- `enqueue_bounded()` 默认实现 fail-closed，要求后端显式实现原子操作；
- HA workflow 覆盖 coordinator / scheduler 路径。

## 验收

- 心跳 false 后旧 worker 不再写 Score / Evidence Status；
- 新 RUN_GATE 记录不影响已绑定 gate 的决策；
- 证据 hash 不一致 fail-closed；
- 容量原子扩展契约有门禁/测试；
- 全部门禁与确定性测试通过。

## 不做

- 不实现 generation-counter 分布式 fencing；
- 不自动部署；
- 不把 manual-only callback / 非防篡改 audit 宣称为已实现能力。
