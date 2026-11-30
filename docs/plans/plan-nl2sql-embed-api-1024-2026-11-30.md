# nl2sql Embedding 统一为 API + 1024 维（2026-11-30）

> 状态：Delivered（配置 + 4 张空表改列 + rollout 完成，全平台 embedding 口径统一）
> 原则：P2 配置与代码分离、P3 单一实现（与 agent-server/KS 同口径）
> 关联：`plan-unify-embedding-api-1024-2026-11-30.md`（agent-server 已统一）、`2026-11-30-embedding-api-1024-unify/readings.md`

## 0. 取证（生产实取）

| 项 | 值 |
|---|---|
| nl2sql 实际 embedder | `langchain_huggingface` + `BAAI/bge-small-zh-v1.5` + vector_dim=512（本地 CPU，无 API key） |
| 生效配置路径 | deployment 把 configmap 的 `NL2SQL_EMBEDDING_*` 映射成 Pod 内 `EMBEDDING_BACKEND`/`EMBEDDING_MODEL`/`VECTOR_DIM`（无前缀），这才是 Settings 真正读取的 env |
| env > YAML | `settings.py:344-345` 剔除 env 已提供字段，env 覆盖 app_config.yaml ⇒ **改 configmap 即可，不用重建镜像** |
| 向量表 | `nl2sql_{column,example,metric,value}_info` 四张 `vector(512)`，**全部 0 条数据** |
| API 可用性 | 硅基流动 bge-m3 实测 1024 维（同 agent-server）；`DOC_EMBED_API_KEY` secret 已存在 |
| build_embedder | 内核支持 `langchain_openai`（带 api_key/model/base_url）backend |

**关键**：4 张表 0 条数据 ⇒ **无需重灌**，只需改列维度 `vector(512)→vector(1024)`。

## 1. 目标

nl2sql 的 embedding 从本地 bge-small-zh 512 切到远程 API bge-m3 1024，与 agent-server / KS / Milvus 文档集合同口径。

## 2. 实施

### 刀 1：配置（configmap + deployment，可逆，先备份）
- configmap `agent-platform-config`：`NL2SQL_EMBEDDING_BACKEND=langchain_openai`、
  `NL2SQL_EMBEDDING_MODEL=BAAI/bge-m3`、`NL2SQL_VECTOR_DIM=1024`
  （deployment 已把这仨映射成 Pod 内 `EMBEDDING_*`，无需改 deployment 这三个）
- deployment 新增两个 env（Pod 内，让 Settings 读到）：
  - `EMBEDDING_API_KEY` = `secret:observability-keys/DOC_EMBED_API_KEY`
  - `EMBEDDING_BASE_URL` = `https://api.siliconflow.cn/v1`
- 备份 configmap/deploy 到 `126:/tmp/nl2sql-embed-backup-*`

### 刀 2：向量列改维度（4 张空表）
- `ALTER TABLE nl2sql_column_info ALTER COLUMN embedding TYPE vector(1024) USING NULL;`
  （example/metric/value 同）— 0 条数据，USING NULL 无损。

### 刀 3：rollout + 验证
- `rollout restart deploy/nl2sql-service`（注意刚从 502 恢复，确认 Pod 1/1）
- 验证：Pod 内 Settings `embedding_backend=langchain_openai/model=bge-m3/vector_dim=1024/api_key_set=True`；
  `build_embedder` 实际产出向量维度 1024（调 nl2sql 的 embedder 实测）；`/ready` 200；4 张表列 `vector(1024)`。

## 3. 影响面与边界
- 无数据迁移（4 表 0 条）；无镜像重建（env 覆盖 yaml）。
- 不改 KS / agent-server；不碰已恢复的池状态（rollout 会重建 Pod，池重新 open——与 502 短期修复同机制）。
- 硅基流动 bge-m3 API 已验 1024 维。

## 4. 实施记录与验收（2026-11-30）

- 刀 1：configmap 三键改 `langchain_openai`/`BAAI/bge-m3`/`1024`；deployment 按 name upsert 新增
  `EMBEDDING_API_KEY`(secret:observability-keys/DOC_EMBED_API_KEY) + `EMBEDDING_BASE_URL`。
  备份 `126:/tmp/nl2sql-embed-backup-20261130-165107`。
- 刀 2：4 张表 `ALTER COLUMN embedding TYPE vector(1024) USING NULL`（0 条数据无损），
  回读全部 `vector(1024) | 0`。
- 刀 3：rollout 新 Pod `6f9cfb8f94-nt4cx`（1/1 Running）；`/ready` 200 pools ok（502 恢复态未破坏）；
  Settings 实测 `backend=langchain_openai/model=BAAI/bge-m3/vector_dim=1024/api_key_set=True/base_url=硅基流动`；
  `build_embedder` → `LangchainOpenAIEmbedder`，embed 实测 **1024 维**（API 200 OK）。

**至此全平台 embedding 统一**：agent-server 记忆/意图层、KS、Milvus 文档集合、nl2sql 均为远程 bge-m3 1024 维。

## 5. 回滚
- 配置从备份恢复 + rollout；列 `ALTER ... TYPE vector(512) USING NULL`（0 条数据无损）。
