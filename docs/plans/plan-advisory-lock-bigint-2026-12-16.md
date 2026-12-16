# Plan：修复 chat upload GC advisory lock 类型错误（2026-12-16）

## 背景

现网近 1 小时仍周期出现：

```text
psycopg.errors.UndefinedFunction:
function pg_try_advisory_xact_lock(numeric) does not exist
LINE 1: SELECT pg_try_advisory_xact_lock($1)
```

源头是 `applications/agent_server/main.py::_chat_upload_gc_loop()` 中 Python 大整数 `lock_key` 经 psycopg 绑定为 `numeric`，而 PostgreSQL 只提供 `bigint` 与 `int4,int4` 重载。

## 影响

- 会话图片/文档 TTL 清理在启动时和每日循环中失败；
- 不阻断问答、上传、查询；
- 日志持续留 ERROR，影响运行观测与清理有效性。

## 方案

最小修复分两步：

```sql
SELECT pg_try_advisory_xact_lock(%s::bigint)
```

并把 9 字节 lock key `0x636861745F75706C6F` 改为 8 字节 `0x636861745F75706C`（`"chat_upl"`），使其落在 PostgreSQL signed bigint 范围内。补静态回归，锁定 SQL 显式 `::bigint` 与 key 范围，避免再次出现类型错误或越界。

## 验收

- 相关测试与 ruff / 架构 / 公开镜像门禁通过；
- 提交并 push；
- 增量部署到生产；
- 观察至少一轮 GC 启动日志，无 `UndefinedFunction`；
- 近 1 小时日志无该错误。

## 不做

- 不改 lock key 值；
- 不改 TTL 清理周期；
- 不改其它 advisory lock 调用。
