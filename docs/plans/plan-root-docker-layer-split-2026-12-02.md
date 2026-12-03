# 根 Dockerfile packages 层拆分（2026-12-02）

> 状态：Approved（用户「继续」+ 定位到慢构建根因）｜触发：A2.2 改 packages/agent-runtime 后构建重下依赖
> 原则：复用 nl2sql 骨架范式（`plan-nl2sql-docker-layer-split-2026-12-01`）

## 0. 根因（实取）

根 `Dockerfile` 的 pip 层结构：
```
COPY packages/agent-core ./packages/agent-core          ← 整包 COPY，在 pip 之前
COPY packages/shared-schemas ./packages/shared-schemas
COPY packages/agent-runtime ./packages/agent-runtime
...
RUN pip install ... ./packages/agent-core[memory-embed-local] ...（依赖层）
```
⇒ **packages/ 里任意一行代码改动**（如 A2.2 改 `pool_factory.py`）都会让 pip 层缓存失效、重下全部依赖
（实测改一行 packages 代码 → 构建从 18s 变 ~22min）。骨架拆分只覆盖了 applications/agent_server，
没覆盖 packages/。这是 nl2sql 昨天修掉、根镜像仍残留的同款问题。

## 1. 方案

### 刀 1：拆 packages 为骨架层 + 代码层
- 骨架层（在 torch 之前）：只 COPY 三个包的 `pyproject.toml` + 各自 `__init__.py`：
  ```
  COPY packages/agent-core/pyproject.toml ./packages/agent-core/
  COPY packages/agent-core/agent_core/__init__.py ./packages/agent-core/agent_core/
  ...（shared-schemas / agent-runtime 同款）
  ```
- pip 依赖层（`pip install ...`）不变，缓存键只绑骨架 + pyproject。
- 代码层：真 packages COPY 覆盖骨架 + `pip install --no-deps --force-reinstall` 三个包本机重编（秒级）。
  注意：applications/agent_server 的骨架/代码层在其后，顺序保持"依赖 → 业务代码 → 前端"。

### 刀 2：验证
- 静态断言脚本 `scripts/check_docker_layers.py` 扩展：对根 Dockerfile 断言 packages 骨架 COPY 在 pip 前、
  真 packages COPY 在 pip 后、`--no-deps --force-reinstall` 在位；带自证（注入违规咬住）。
- 241 真构建两次：第一次全量，第二次改一行 packages 代码 → 应命中 pip 层缓存（Using cache）。

**实测（241，rev e7ad47d5）**：BUILD1_RC=0 547s；改一行 `packages/agent-runtime/agent_runtime/pool_factory.py` 后
BUILD2_RC=0 仅 39s，pip 层 `Using cache`，Successfully built agent-core/shared-schemas/agent-runtime/agent-platform；
dirty 恢复 0、测试镜像清理。静态门禁 check_docker_layers（两个 Dockerfile + 自证）+ ruff + doc-sync 绿。

### 刀 3：验收
- 静态断言 + 真构建缓存命中；ruff/doc-sync 绿。
- 不部署（只改 Dockerfile，当前生产镜像已就位；下次自然用新 Dockerfile）。

## 2. 影响面与边界
- 只改根 Dockerfile + check 脚本；不改 Python 业务代码、不改生产配置。
- 骨架 `__init__.py` 会被真代码覆盖，最终镜像内容与拆分前逐字节一致。
- extras 声明位不变（memory-embed-local 在 agent-core、langfuse/identity/auth 在 agent-runtime、otel 在根包）。

## 3. 回滚
- Dockerfile 恢复原 packages COPY 块（单文件改动）。
