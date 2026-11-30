# 2026-11-30 Embedding 统一为远程 API + 1024 维 生产取证

> 读数绑 rev / Pod ID / 备份目录，2026-11-30 实取。基址 126（control-plane）。
> 方案：`docs/plans/plan-unify-embedding-api-1024-2026-11-30.md`。
> 强度分档：**已验证（标准生产环境）**——配置 + 数据重灌 + 语义检索抽查均实取；意图层镜像重建另案。

## 1. 代码版本（字段 1）

| 项 | 值 |
|---|---|
| 本机 HEAD | `beed070f`（本批无代码改动，仅配置 + 数据 + 文档） |
| 生产 agent-platform Pod（配置期） | `846d6f7547-rqw4n`（旧镜像，意图层未统一） |
| 生产 agent-platform Pod（重建后） | `77f6598f69-m4xgx`（imageID `fc53cee93ecd6`，意图层已统一） |
| 配置备份 | `126:/tmp/embed-config-backup-20261130-131304/`（configmap/deploy/secret） |
| 数据备份 | PG `memories_512_backup`（103 条，含原 512 维向量） |

## 2. 执行命令（字段 2）

> 生产变更脚本为一次性取证脚本，**不入库**；判据本体（配置键、SQL、验证读数）在本文件文字中完整保留。

- 探 API：`POST https://api.siliconflow.cn/v1/embeddings`，`model=BAAI/bge-m3`，`input=["维度探测文本"]`（key 从 ks-secrets 读，不打印）
- 配置：`kubectl patch cm agent-platform-config` + `kubectl patch deploy agent-platform --type=json`（按 name upsert env，避免索引假设）
- 改列：`ALTER TABLE memories ALTER COLUMN embedding TYPE vector(1024) USING NULL`
- 重灌：`SELECT id, content FROM memories` → `embed_texts(texts)`（bge-m3 API，8 条/批）→ `UPDATE memories SET embedding=%s::vector WHERE id=%s`
- 验证：`SELECT vector_dims(embedding), count(*) FROM memories GROUP BY 1`；余弦 `1-(embedding <=> %s::vector)`

## 3. 读数 + 分母（字段 3）

| 读数 | 值 | 口径 |
|---|---|---|
| 硅基流动 bge-m3 维度 | 1024（sample 正常） | API 实测；bge-small-zh-v1.5 报 400（API 无此模型） |
| memories 维度分布（重灌前） | `512 / 103` | `vector_dims` GROUP BY |
| memories 维度分布（重灌后） | `1024 / 103` | 同上；ok=103 fail=0 |
| app embedder | RemoteEmbedder dim=1024 | `resolve_provider()`（经 `_sync_env`）实测 |
| /health | embedding_backend=RemoteEmbedder / embedding_real=true / healthy | 只读端点 |
| 语义检索抽查 | top-1 sim=0.682（对应记忆），次名 0.605 | "知识图谱那篇文档里的图片" 查 top-3 |

**分母**：memories 全表 103 条（无采样）；重灌 103/103 条均成功；语义检索 top-3 排序正确。

## 4. 未跑与待环境（字段 4）

- **意图层已统一（镜像重建后）**：重建前验证发现旧镜像 `IntentResult` 无 `embedding_real`、加载本地
  bge-small-zh；重建后新 Pod `77f6598f69-m4xgx`（镜像 `fc53cee93ecd6`）实测：
  `统计各地区的订单数量` → `text_to_sql`、`source=l1`、`embedding_real=True`、backend=`RemoteEmbedder`，
  与记忆层同为远程 bge-m3 1024。`你好` 仍走关键词短链（`l1_keyword`，符合预期）。
- nl2sql embedding 已统一（另见 `plan-nl2sql-embed-api-1024-2026-11-30.md`）：本地 bge-small-zh 512 →
  远程 bge-m3 1024；4 张向量表 0 条数据，只改列维度无重灌；新 Pod `6f9cfb8f94-nt4cx` 实测
  LangchainOpenAIEmbedder 产出 1024 维。全平台口径至此统一。
- 浏览器目视未做（本机无浏览器自动化）；配置变更无代码单测（配置驱动）。

## 5. 所需依赖（字段 5）

- 硅基流动 API key 可调用（复用 `observability-keys/DOC_EMBED_API_KEY`，与 `DOC_EMBED_BASE_URL=api.siliconflow.cn` 配对）
- 内网 126 可达、PG 可写（`memories` 表）
- `EMBEDDING_REQUIRE_REAL=true` fail-fast 护栏（配置错误会启动报错，不会静默降级）

## 6. 回滚

- 配置：从备份目录恢复 configmap/deploy/secret + `rollout restart`
- 数据：`ALTER COLUMN embedding TYPE vector(512)` + `UPDATE memories SET embedding=b.embedding FROM memories_512_backup b WHERE memories.id=b.id`
