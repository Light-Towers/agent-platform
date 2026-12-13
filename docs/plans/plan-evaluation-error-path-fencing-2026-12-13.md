# Plan：评测异常收敛路径 fencing（2026-12-13）

## 目标

修复最终冻结审计发现的 P1：评测 Worker 在普通异常分支上仍可能以旧 owner 身份写 `ERROR` 和 Gate 结果。

## 影响面

- `evaluation_service.py`：worker-bound 错误终态写入，与 Gate 结果写入同事务；
- `evaluation_router.py`：普通异常分支改调新入口，失权时只记录日志；
- `tests/`：异常路径 ownership 测试 + 真 PG 双 Worker 接管测试；
- Scorecard 文档/前端口径说明；
- replay 结果分类。

## 迁移策略

- 保留 `update_run_status()` / `save_gate_result()` 通用接口不动；
- 新增专用 worker-bound 原子入口，SQL 条件包含 worker_id 与有效 lease；
- 旧 owner 写入影响行数为 0 时不继续写 Gate；
- 不扩大到严格 generation-counter fencing。

## 验收

- A 失租、B 接管后，A 的普通异常分支不能改 Run 状态、不能写 Gate；
- B 的执行不受 A 的迟到写入影响；
- 当前 HEAD CI / HA 结果核对；
- replay 分类可区分 match / decision mismatch / evidence invalid / policy mismatch；
- 全门禁与确定性测试通过。

## 不做

- 不自动部署；
- 不实现严格存储层 generation fencing；
- 不改变 Scorecard 均值的统计定义。
