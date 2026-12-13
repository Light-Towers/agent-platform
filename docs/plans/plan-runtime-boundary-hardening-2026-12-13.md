# Plan：Runtime 边界硬化（2026-12-13 最新复审）

## 目标

按最新复审收口五类运行时风险：

1. 内联图片异步校验参数边界；
2. Scheduler 队列容量并发原子性；
3. `try_start()` 后端已提交与本地状态更新之间的窗口；
4. 分布式协调器异常 fail-closed；
5. Session Lease 长任务续租与 fencing。

## 影响面

- `image_validation.py` / `query_router.py`：异步图片校验参数；
- `execution_scheduler.py`：Store 容量原子预留、真实状态终态收敛；
- `query_router.py`：用后端返回值设置 `scheduler_started`；
- `coordinator.py` / `main.py`：分布式 fail-closed、heartbeat、fencing；
- migration：lease generation / fencing token；
- 新增专项测试。

## 迁移策略

- 向后兼容现有 Store 接口：新增可选方法，缺席时 InMemory/PG 自带实现；
- 默认保持当前单节点行为；分布式模式显式 fail-closed；
- 续租周期、lease TTL 从配置注入；
- 终态操作统一按后端真实状态幂等收敛。

## 验收

- 显式 `concurrency` 图片校验通过；
- `/query` 合法内联图片进入多模态流程；
- 并发入队不超容量；
- `try_start()` 提交后本地状态异常仍收敛；
- 分布式 coordinator 异常不返回 serialize；
- Lease 过期后旧 owner 写入被 fencing 拒绝；
- 四组意图/改写开关组合测试通过；
- 全部门禁与确定性测试通过。

## 不做

- 不实现跨进程 queue 唤醒；`distributed + queue` 继续 fail-fast；
- 不自动部署；
- 不把 lease heartbeat 宣称成绝对 exacly-once。
