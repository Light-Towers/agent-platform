# Plan：修正 Langfuse v4 media bucket 环境变量（2026-12-16）

## 背景

生产 126 运维模板 `deploy/observability/docker-compose.langfuse.yml` 与运行中的 `lf-langfuse` / `lf-langfuse-worker` 使用 `LANGFUSE_MEDIA_UPLOAD_*`。Langfuse v4 官方变量名是 `LANGFUSE_S3_MEDIA_UPLOAD_*`，因此 MinIO bucket 虽已存在，Langfuse 仍无法识别 media 配置。

## 方案

- 替换 7 个变量前缀：`LANGFUSE_MEDIA_UPLOAD_*` → `LANGFUSE_S3_MEDIA_UPLOAD_*`；
- 发布 `lf-minio` 的宿主 `19000:9000`，media endpoint 改由 env 注入宿主可达地址（`lf-minio` 仅 Docker 内网可解析，预签名 URL 必须被 SDK/浏览器访问）；
- 不改 bucket 名、prefix、region、凭据来源；
- 同步修改仓库模板与 241 上 `/opt/agent-platform/deploy/observability/docker-compose.langfuse.yml`；
- 对 `lf-minio`、`lf-langfuse`、`lf-langfuse-worker` 执行 compose up -d 重建；
- 验证容器内 env 名、旧名消失、19000 可达、UI 健康、带标记 trace 的 media 文件落入 `media/` 前缀。

## 不做

- 不改 MinIO 数据卷、bucket 数据、密钥值；
- 不重启 clickhouse / postgres / valkey / minio；
- 不改应用代码或生产镜像。
