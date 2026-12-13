# Plan：Query Lifecycle 全局契约收口（2026-12-13）

## 目标

把今天分散在 `query_router.py` 的生命周期、终态和资源预算逻辑，收敛为符合 AGENTS.md「架构决策原则」的全局机制：

1. 单一实现：SSE 任务生命周期与资源生命周期外壳放 `agent-runtime`；
2. 全局装配：`/query` 三条 SSE 出口统一调用 runtime 外壳；
3. 强制门禁：架构 lint 禁止在 API 层重新定义同名局部实现。

同时修掉前后端 `cancelled` 终态不一致，并把新增预算从源码常量迁到配置。

## 影响面

- `packages/agent-runtime/agent_runtime/stream_lifecycle.py`：新增统一外壳；
- `applications/agent_server/api/query_router.py`：删除局部外壳，改调 runtime；
- `scripts/lint_architecture.py`：新增 P20 门禁；
- `web/src/stores/session.ts` / `web/src/stores/sseReducer.ts`：终态映射；
- `applications/agent_server/config.py` / `.env.example`：预算配置；
- `document_parse.py` / `image_validation.py`：接受配置注入。

## 迁移策略

- 保留现有行为与错误码；
- 所有预算项设默认值，未配置时与当前硬编码一致；
- 旧测试通过默认参数继续成立；
- 新增静态门禁与行为测试后一次性提交。

## 验收

- `ruff check .`、架构门禁、公开镜像门禁、迁移门禁通过；
- 前端 6 项门禁通过；
- 根套件、agent-runtime、agent-server 全绿；
- 无 API 层重复实现生命周期外壳；
- `cancelled` 在前后端都归为失败语义；

## 不做

- 不实现跨进程 queue 唤醒；`distributed + queue` 继续启动 fail-fast；
- 不把解析子进程包装成完整 OS 沙箱；
- 不在本轮部署生产。
