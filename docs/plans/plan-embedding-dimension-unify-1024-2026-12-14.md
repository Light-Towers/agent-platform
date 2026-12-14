# Plan：Embedding 维度存量库彻底统一到 1024（2026-12-14）

## 背景

代码与部署配置已统一到在线 embedding API，生产 `VECTOR_DIM=1024`；但存量 PG 数据库在早期 baseline 后被 stamp，6 张 pgvector 表仍为 `vector(512)`。E2E 触发长期记忆写入时实际报错：

```text
psycopg.errors.DataException: expected 512 dimensions, not 1024
```

## 目标

1. 新库、存量库最终所有 pgvector 列统一为 1024；
2. 迁移可重复执行，不因已迁移过而失败；
3. 不全量清空业务数据；仅将无法按维度直接转换的向量列置空；
4. 文本/元数据完整保留，后续可由各自写入路径重新生成 embedding；
5. 用真 PG 测试验证迁移前/后、幂等、schema 与 checker。

## 影响面

- `packages/agent-runtime/agent_runtime/migrations/`：新增维度统一迁移；
- `scripts/`：新增生产前只读检查 / 迁移后验收脚本；
- `tests/ha/`：真 PG 验证；
- `docs/operations/`：证据记录。

## 策略

- 新增 migration `037_embedding_dim_1024` 与 `038_embedding_dim_1024_repair`：
  - 用 `pg_attribute.atttypmod <> {{vector_dim}}` 识别旧列；
  - 对每个目标表执行 `ALTER COLUMN embedding TYPE vector({{vector_dim}}) USING NULL::vector`；
  - 保留 `id/content/user_id/tenant_id/workspace_id/metadata` 等非向量列；
  - 已有向量清空是必要代价：512 维向量无法数学等价于 1024 维向量，不能伪造补齐；
  - v38 是生产实跑发现的必要补救：v37 在 `VECTOR_DIM=1024` 但迁移阶段 embedder 尚未同步时被渲染成 512，只 stamp 了版本未改列。
- 根因修复：
  - `init_pool()` 前预热 embedding 配置，把 app `VECTOR_DIM` 同步到内核 env；
  - migration runner 显式优先读取部署级 `VECTOR_DIM`，非法值 fail-fast。
- 不写一次性在线 re-embedding 脚本：各表数据来源/模型不同，统一重嵌会误伤；让自身写入路径按新维度重建更安全。
- 生产执行前先只读统计各表行数与当前维度，留证。

## 验收

- 新库 baseline + migration：所有 6 表 embedding 为 1024；
- 旧库模拟 512 + migration：所有 6 表 embedding 为 1024，非向量行保留；
- 重复执行 migration：幂等；
- checker 脚本只读输出维度，不打印连接串；
- 生产执行前后留档：行数、列类型、schema version；
- 全门禁与 HA 通过。

## 不做

- 不自动执行生产 DDL；
- 不删除业务文本行；
- 不伪造 512→1024 的向量补齐；
- 不改模型选择，不回退到自部署 embedding。
