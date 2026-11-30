# 2026-11-30 问数服务 502（连接池耗尽）故障取证

> 读数绑 Pod / 时间，2026-11-30 实取。基址 126。
> 强度分档：**已验证（短期恢复）**；长期防复发修复另案（待拍板）。

## 1. 现象

`HTTP 502 {"detail":"问数服务不可达（ConnectError）：http://nl2sql-service:8000/api/meta/datasources"}`

## 2. 根因链（实取，逐环有证据）

```
PG Pod 11-26 04:33 重建（nl2sql Pod 11-25 10:54 创建，比 PG 早 18h）
  → nl2sql 两池连接批量失效，池进入 pool_size=0 坏状态
  → /ready 两池 SELECT 1 排队到 max_waiting(2×max_size) → TooManyRequests → 503
  → Pod 0/1 未就绪 → Service endpoints 为空
  → agent-server 经 Service 名访问 → Connection refused → 502
```

| 证据 | 读数 |
|---|---|
| Pod 创建时间 | nl2sql `2026-11-25T10:54:10Z` / PG `2026-11-26T04:33:17Z`（PG 后建） |
| `/ready` | `503 {"pools":{"meta":"TooManyRequests","dw":"TooManyRequests"}}` |
| 池快照（故障时） | `meta/dw: pool_size=0, pool_available=0, requests_waiting=40/20, connections_errors=20, requests_errors=14899→18209(持续增长)` |
| PG 侧 nl2sql 两库连接数 | 0 行（池里一个连接都没有）；慢查询 0 |
| 直连 DSN | 两份都 OK（库/角色在、密码对、DNS `postgres→10.104.165.121:5432`） |
| Pod 重启史 | nl2sql restarts=0（从没重启，坏状态永不自愈） |

**排除项**：不是网络不通（DNS/直连正常）、不是 PG 挂了（直连 OK）、不是慢查询占满（PG 侧 0 连接）、
不是配额太小（max 20/10 足够）。**是池在 PG 重建后损坏且不自愈**——`dependencies.py` lifespan 只
`await pool.open()` 一次，无 `pool.check()`/重连维护（psycopg_pool 3.3.3 有 check/resize 但无调用点）。

## 3. 短期修复（已完成）

`kubectl rollout restart deploy/nl2sql-service` → 新 Pod `596b48899c-2s489`（1/1 Running）。
验证：`/ready` 200 `{"pools":{"meta":"ok","dw":"ok"}}`；agent-server 经 Service 名调
`/api/meta/datasources` → **200**（原 502 路径打通）。

## 4. 长期防复发（待拍板，另案）

- 方案 A：lifespan 加后台任务定期 `pool.check()`，`pool_size=0` 且有失效连接时 `resize()` 重建。
- 方案 B：`/ready` 探池失败时触发池自检重连（readiness 自愈）。
- 需改 nl2sql 代码 + 重建镜像；本次未做。

## 5. 所需依赖 / 未覆盖

- 前置：内网可达、kubectl 权限、PG 两库角色正常。
- 未覆盖：长期防复发未实现，PG 下次重建会复发（已登记）。
