# nl2sql 连接池自愈（502 长期防复发）（2026-11-30）

> 状态：Approved→实施中（D2，改代码 + 重建镜像）｜触发：用户「nl2sql 502 长期防复发」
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

## 3. 验收判据
1. 单测：heal_pool 三分支 + loop 定时/取消全过；ruff 绿。
2. 生产故障注入（绑 rev）：池搞坏后 ≤1 interval 自愈，`/ready` 200，pool_size 恢复 >0。
3. `/api/pools` 观测：自愈动作有日志/计数（可选，不强制）。
4. 未覆盖：真 PG 重建的端到端复现（故障注入近似，非真重建）；浏览器目视（无关）。

## 4. 回滚
- 配置 `pool_heal_enabled=false` 可关自愈（代码保留但不动）；镜像回滚到当前 ID。
  lifespan 改动纯增量，关闭后行为等同修复前。
