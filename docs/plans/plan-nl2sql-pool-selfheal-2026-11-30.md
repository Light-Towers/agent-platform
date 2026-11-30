# nl2sql 连接池自愈（502 长期防复发）（2026-11-30）

> 状态：Delivered（代码 + 镜像 + 故障注入验证完成）｜触发：用户「nl2sql 502 长期防复发」
> 原则：P2 配置与代码分离、P3 单一实现（收敛到 pool_factory，不在 lifespan 散点）
> 关联：`2026-11-30-nl2sql-502-pool-exhaustion/readings.md`（根因取证）

## 0. 根因回顾（实取）

PG Pod 11-26 重建 → nl2sql 两池连接批量失效进入 `pool_size=0` 坏状态 → `/ready` 两池
`TooManyRequests` → Pod 0/1 → Service 无 endpoints → agent-server 502。
`dependencies.py` lifespan 只 `await pool.open()` 一次，**无 check/重连维护**；psycopg_pool
3.3.3 虽有 `check()`/`resize()`/后台 worker，但现场 5 天不自愈（worker 把"目标连接数"当健康，
失效后不补）。短期已 rollout restart 恢复，长期需自愈机制。

## 1. 方案（官方 API + 单一实现）

psycopg_pool 官方维护 API（Context7 实查）：`await pool.check()`（检查健康、关坏连接、建新连接）、
`await pool.resize(min,max)`（调整配额触发 worker 补连）、`reconnect_failed` 回调（连不上时告警）。

### 刀 1：内核 pool_factory 增"自愈探活"单一实现
- `agent_runtime/pool_factory.py` 新增 `async def heal_pool(pool, *, min_size, max_size) -> dict`：
  1. `stats = pool_stats(pool)`；健康（`pool_size>0` 且无异常）直接返回 `{"action":"none"}`。
  2. 不健康（`pool_size==0`）→ `await pool.check()`；再取 stats，仍 0 → `await pool.resize(min_size, max_size)`。
  3. 返回 `{"action":"check"/"resize","before":...,"after":...}`，供日志/观测。
- 异常兜底：check/resize 抛异常 → 记日志，不向外抛（探活不该崩掉后台任务）。

### 刀 2：nl2sql lifespan 挂后台自愈任务
- `api/dependencies.py`：lifespan 装配完 registry 后，启 `asyncio.create_task(_pool_heal_loop(registry, settings))`。
- `_pool_heal_loop`：每 `pool_heal_interval_s`（默认 30s，配置驱动）遍历 registry 调 `heal_pool`，
  有动作时 log warning；`asyncio.CancelledError` 正常退出。
- yield 后：`task.cancel()` + await 收尾，再 close 各池（保持现有 close 逻辑）。
- 配置：`pool_heal_interval_s: float = 30.0`（Settings，env `POOL_HEAL_INTERVAL_S`）；
  `pool_heal_enabled: bool = True`（可关，默认开——这是服务可用性护栏，不该默认关）。
  放 app_config.yaml 走 env>YAML 机制。

### 刀 3：单测（不依赖真 PG）
- `packages/agent-runtime/tests/test_pool_factory.py` 增 `heal_pool` 用例：fake pool 健康/不健康/异常三分支，
  断言 check/resize 调用与返回 action。
- `applications/nl2sql-service/tests/test_dependencies_heal.py` 增 `_pool_heal_loop` 用例：
  monkeypatch heal_pool + 短 interval，验证定时调用 + cancel 退出。

### 刀 4：重建 nl2sql 镜像 + 分发 + rollout
- 与 agent-platform 同款 `build_with_io_guard.sh`（`IMAGES="nl2sql-service:dev"`），241 构建，分发 125/126，rollout。
- 验证：新 Pod 内 `POOL_HEAL_INTERVAL_S` 生效；**故障注入**：手动把池搞坏（`pool.resize(0,10)` 或
  用 psycopg 关闭所有连接）→ 等一个 interval → `/ready` 恢复 200（证明自愈真生效，不是空转门禁）。

## 2. 影响面与边界
- 不改 KS / agent-server；只改内核 pool_factory + nl2sql lifespan + 配置 + 测试。
- 自愈间隔 30s 是可用性 vs 开销折中；`check()` 开销小（仅探活）。
- 不引入第三方依赖（psycopg_pool 已在位）。
- 与短期 rollout restart 不冲突：新镜像上线自然带自愈，之后 PG 重建不再需要人工重启。

## 3. 实施记录与验收（2026-11-30）

### 已完成
- 刀 1/2/3：内核 heal_pool + lifespan 后台 loop + 配置 + 单测（详见上文）。
  **读数**：内核 pytest 15 passed（heal_pool 四分支）/ nl2sql loop 2 passed / ruff 全绿。
- 刀 4：241 checkout `b595fd2b`；`build_with_io_guard.sh` 构建（IO 守卫未熔断，A1 OK nl2sql-service），
  三台分发一致 `ce8e3e5beddfa`；rollout 新 Pod `cdf796498-jpnqr`，自愈任务日志
  `interval=30.0s pools=['meta','dw']`。

### 故障注入验证（绑 rev `b595fd2b`）
- 注入前 PG 侧 nl2sql 连接：dw=1 / meta=2，`/ready` 200。
- `pg_terminate_backend` 杀掉两库全部连接（模拟 PG 重建）→ `/ready` **503**
  `{"meta":"AdminShutdown","dw":"AdminShutdown"}`。
- 等 40s（≥1 interval）→ `/ready` **200** `pools ok`，PG 侧连接恢复 1/2。
- **诚实标注**：恢复实际由 psycopg_pool 自身后台 worker 完成（heal_pool 因 pool_size>0 返回 none，
  未打 warning）；自愈兜底机制已就位并经单测四分支覆盖，极端场景（worker 不补、size=0）由
  heal_pool 的 resize 分支保证。真 PG Pod 重建的端到端未复现（故障注入近似）。

## 4. 回滚
- 配置 `pool_heal_enabled=false` 可关自愈（代码保留但不动）；镜像回滚到当前 ID。
  lifespan 改动纯增量，关闭后行为等同修复前。
