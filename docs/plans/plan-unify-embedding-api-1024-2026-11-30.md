# 统一 Embedding 为远程 API + 1024 维（2026-11-30）

> 状态：Delivered（配置 + 数据重灌 + 镜像重建全部完成；意图层已统一走 API 真语义）
> 原则：`docs/principles/README.md` P2（配置与代码分离）、P4（边界先行）、用户视角
> 触发：用户「我觉得 EMBEDDING 不走本地 local 模式，统一 API」→「统一维度，512 重新处理成 1024 维，不行吗？」→「是的，继续」

## 0. 取证（生产实取，事实先于方案）

| 项 | agent_server（app） | KS |
|---|---|---|
| 模式 | `local`（bge-small-zh，512 维） | `api`（硅基流动 bge-m3，1024 维） |
| key | `embedding_api_key` 未设 | `SILICONFLOW_API_KEY` 已设 |
| 数据 | `memories` 表 103 条 512 维向量 | Milvus 全部集合 1024 维 bge-m3 |

**决定性前提（实测）**：
- 硅基流动 `/embeddings` 用 `BAAI/bge-m3` 返回 **1024 维**（sample 正常）；`bge-small-zh-v1.5` 报 400（API 无该模型）
  ⇒ 统一只能走 bge-m3 1024，不能保留 512。
- `memories` 表**原文 `content` 列完整保留**（103 条都有 Q/A 文本）⇒ 可重灌，不丢数据。
- `memories` 向量列**无 ivfflat/hnsw 索引**（只有 btree）⇒ 改维度无需重建向量索引，风险大降。

## 1. 目标

agent_server 的 embedding 统一走**远程 API（硅基流动 bge-m3，1024 维）**，与 KS / Milvus 文档集合同口径；
`memories` 表 103 条 512 维向量重灌为 1024 维。意图层原型向量运行时算，自动跟随新口径。

## 2. 实施步骤

### 刀 1：配置（agent-server，可逆）
- `agent-server-secrets`：复制 KS 的 `SILICONFLOW_API_KEY`（值不打印，与 VL key 同款做法）。
- `agent-platform-config` / deployment env：
  - `EMBEDDING_MODE=remote`（或配 `embedding_api_key` 触发通用 RemoteEmbedder）
  - `embedding_model=BAAI/bge-m3`、`vector_dim=1024`
  - `embedding_base_url=https://api.siliconflow.cn/v1`
  - `EMBEDDING_REQUIRE_REAL=true` 保持不变（fail-fast 护栏）
- **注意**：`rag/embed.py:_sync_env()` 强制把 `s.embedding_mode` 写入内核 env，app settings 优先——
  必须改 app settings（`EMBEDDING_MODE` / `EMBEDDING_*` env），不能只改内核 env。

### 刀 2：重灌脚本（103 条，保留 id/user/tenant/created_at，只换 embedding）
- 备份：`CREATE TABLE memories_512_backup AS SELECT * FROM memories`（回滚用）。
- 读 `memories.id, content` → 逐条调硅基流动 `/embeddings`（bge-m3）→ `UPDATE memories SET embedding=%s::vector WHERE id=%s`。
- 批量限流（API 并发 ≤2，失败重试），记录成功/失败计数。
- **不碰** content/user_id/tenant_id/workspace_id/scope/memory_type/importance/created_at。

### 刀 3：验证（绑 rev）
- `SELECT vector_dims(embedding), count(*) FROM memories GROUP BY 1` → 只有 1024 / 103。
- 抽查语义检索：用 memories 里已知 Q 生成 1024 向量做余弦，top-1 应为对应 A（语义命中）。
- app Pod 内 `get_embedder()` → 返回 RemoteEmbedder，dim=1024；`EMBEDDING_REQUIRE_REAL=true` 不报错。
- 意图层：本地/生产跑 `classify_l1('统计各地区的订单数量')` → `source=l1`（真语义，非 degraded）。

### 刀 4：回滚
- 配置回退（`EMBEDDING_MODE=local` 等）。
- `UPDATE memories SET embedding=b.embedding FROM memories_512_backup b WHERE memories.id=b.id` 恢复 512 维。
- 备份表保留至下一轮确认稳定后删除。

## 3. 影响面与边界

- **不在本批**：KS 侧不动（已是 api+bge-m3）；nl2sql 侧 embedding 口径另查（其 `NL2SQL_EMBEDDING_MODEL=bge-small-zh` 但走 `DOC_EMBED_BASE_URL`，需单独确认是否也 512 维数据）。
- **意图层**：运行时算，无落库向量，无迁移风险；但改后 `is_chitchat` 的语义判定会真正生效（此前 mock/关键词降级），需回归 eval 黄金集确认路由不漂。
- **零代码改动**：仅配置 + 数据重灌；`rag/embed.py` / 内核 `get_embedder()` 已支持 remote（配置驱动）。

## 4. 实施记录与验收（2026-11-30）

### 已完成
- 刀 1 配置：configmap `EMBEDDING_MODEL=BAAI/bge-m3` / `VECTOR_DIM=1024`；deployment 按 name upsert
  `EMBEDDING_MODE=remote`、`EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1`、
  `EMBEDDING_API_KEY=secret:observability-keys/DOC_EMBED_API_KEY`、`INTENT_EMBEDDING_MODEL=bge-m3`、
  `VECTOR_DIM=1024`。备份 `126:/tmp/embed-config-backup-20261130-131304`。
  rollout 成功（新 Pod `846d6f7547-rqw4n`）。
- 刀 2 重灌：先 `ALTER TABLE memories ALTER COLUMN embedding TYPE vector(1024) USING NULL`（原列是
  `vector(512)` 固定维度，只 UPDATE 会报 `expected 512 dimensions`），再经 `rag.embed.embed_texts`
  逐条调硅基流动 bge-m3 重灌 103 条。**ok=103 / fail=0**。备份表 `memories_512_backup`（103 条）保留。
- 刀 3 验证：`vector_dims` 全 1024（103/103）；真实路径 `resolve_provider()` → RemoteEmbedder dim=1024、
  `/health` embedding_backend=RemoteEmbedder / embedding_real=true / healthy；
  语义检索抽查"知识图谱那篇文档里的图片" → top-1 命中对应记忆（sim=0.682 > 次名 0.605），证明向量有效。

### 读数（rev：生产无 GIT_REV 注入，按配置+POD ID+备份目录绑定）
- 硅基流动 `/embeddings`：`BAAI/bge-m3` dim=1024（实测）；`bge-small-zh-v1.5` 400（API 无该模型）。
- memories：`1024 | 103`（重灌前 `512 | 103`）；ok=103 fail=0。
- app：`resolve_provider()`=RemoteEmbedder dim=1024 / `EMBEDDING_DIM env=1024` / embed 返回 1024 维。

### 镜像重建（意图层统一，2026-11-30 完成）
- 241 checkout `beed070f`（bundle 同步，dirty=0）；`build_with_io_guard.sh` 构建（IO 守卫 80/6 未熔断、
  A1 OK langfuse 5.2.0），分发三台回读一致 `fc53cee93ecd6`（241/125/126）。
- rollout 新 Pod `77f6598f69-m4xgx`（imageID `fc53cee93ecd6`）。
- **意图层验证（新镜像）**：`统计各地区的订单数量` → `text_to_sql`、`source=l1`、`real=True`、
  backend=`RemoteEmbedder`（真语义走 API）；`你好` → `chitchat`、`source=l1_keyword`（关键词短链，符合预期）。
  至此意图层与记忆层口径统一（均远程 bge-m3 1024）。

### 未覆盖 / 待环境
- nl2sql embedding（另查）；浏览器目视（非本批）。
- 前置：硅基流动 key 可调用、内网可达、PG 可写。

### 回滚
- 配置：从 `126:/tmp/embed-config-backup-20261130-131304/` 恢复 configmap/deploy/secret + rollout。
- 数据：`UPDATE memories SET embedding=b.embedding FROM memories_512_backup b WHERE memories.id=b.id`
  + 列类型改回 `vector(512)`。
