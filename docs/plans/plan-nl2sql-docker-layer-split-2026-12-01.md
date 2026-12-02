# nl2sql Dockerfile 依赖层拆分（2026-12-01）

> 状态：Delivered（Dockerfile 拆分 + 静态门禁 + 241 真构建两次验证缓存命中）｜触发：用户「又是网速问题」+「继续本地开发」
> 原则：P2 配置与代码分离、复用根 Dockerfile 已验证范式（`plan-docker-build-layer-split-2026-11-24`）

## 0. 根因（实取）

`Dockerfile.nl2sql-service:38-51` 把 `COPY applications/nl2sql-service`（整包源码）与
`pip install ./applications/nl2sql-service[otel,huggingface]` 放在相邻层——**改一行 .py 就让 pip 层
缓存失效**，每次重建重下 100+ 包（2026-11-30 实测 ~20min，用户吐槽"又是网速问题"）。
根 Dockerfile 已用骨架装依赖 + 真代码 `--no-deps` 重装解决同款问题（line 102-123），nl2sql 照搬即可。

## 1. 方案（复用根 Dockerfile 范式）

### 刀 1：拆三层（Dockerfile.nl2sql-service）
现状（line 38-51）：
```
COPY packages/... ./packages/...
COPY applications/nl2sql-service ./applications/nl2sql-service   ← 整包源码
RUN pip install ... ./applications/nl2sql-service[otel,huggingface]
```
改为：
```
# 依赖层：骨架只放 pyproject.toml + nl2sql_service/__init__.py（hatchling 据此构建 wheel）
COPY applications/nl2sql-service/pyproject.toml ./applications/nl2sql-service/
COPY applications/nl2sql-service/nl2sql_service/__init__.py ./applications/nl2sql-service/nl2sql_service/
RUN pip install ... ./applications/nl2sql-service[otel,huggingface]   ← 缓存键只绑清单/骨架/命令
# 代码层：真代码覆盖骨架，--no-deps 重装包本体（秒级）
COPY applications/nl2sql-service ./applications/nl2sql-service
RUN pip install --no-cache-dir --no-deps --force-reinstall ./applications/nl2sql-service
```
- packages/ 三件套 COPY 仍在 pip 之前（本地路径依赖必须存在，与根镜像同款；它们变动频率低，可接受）。
- torch 两层（line 45-46）保持在骨架 pip 之前（与业务代码无关，根镜像已验证此位置）。
- extras 声明位不变（`[otel,huggingface]` 在 nl2sql 本包，`[memory-embed-local,tracing]` 在 agent-core，`[identity]` 在 agent-runtime）——不写错位置（根镜像踩过的雷）。

### 刀 2：验证（本地，无内网）
- **语法/结构**：`docker build` 本机可能不可用（Windows）——用静态断言替代：
  新脚本 `scripts/check_docker_layers.py` 或 lint 规则，断言骨架 COPY 在 pip install 之前、
  真代码 COPY 在 pip install 之后、`--no-deps --force-reinstall` 在位（防回归到"源码与 pip 同层"）。
- **语义等价**：骨架 `nl2sql_service/__init__.py` + pyproject 用 `python -m build --wheel`（本机 venv 若有 build/
  hatchling）验证能构建 wheel；或 `pip install --dry-run` 验证依赖解析不报错。
- **既有门禁**：`lint_architecture.py` P18（Dockerfile 快源）仍过；doc-sync 绿。

### 刀 3：部署验证（内网恢复后，本批不做）
- 真构建两次：第一次全量，第二次只改一行业务 .py → 第二次应命中 pip 层缓存（日志 `Using cache`），
  总耗时秒级。这正是 2026-11-24 根镜像依赖层拆分验证过的判据。

## 2. 影响面与边界
- 只改 Dockerfile.nl2sql-service + 加静态断言（新脚本）；不改任何 Python 业务代码/生产配置。
- 不改 extras 声明位、不改 torch 两段式下载（P18 门禁已保护）。
- 骨架 `__init__.py` 会先被 COPY 再被真代码覆盖——最终镜像内容与拆分前逐字节一致（真代码层覆盖）。

## 3. 实施记录与验收（2026-12-01）

### 已完成
- Dockerfile.nl2sql-service：line 38-51 拆成三层——骨架（pyproject + __init__.py）→ pip 装依赖 →
  真代码 COPY + `pip install --no-deps --force-reinstall`；extras 声明位不变。
- 新 `scripts/check_docker_layers.py`：静态断言层顺序 + extras 声明位，带自证（注入违规样本必报红）。

### 读数（rev=本机 commit，内网不通未真构建）
- `python scripts/check_docker_layers.py`：自证咬住 2 条违规 + 真面通过（rc=0）；ruff 绿；doc-sync 绿。

### 真构建验证（2026-12-02，241 实取）
- 241 checkout `e1acca81`（bundle 同步，dirty=0），Dockerfile 分层在位（骨架 COPY line 48/49、代码层 --no-deps line 65）。
- 第 1 次构建（Dockerfile 改了，pip 层重下）：**441s**（BUILD1_RC=0）。
- 改一行业务 .py（`dependencies.py` 追加注释）→ 第 2 次构建：**18s**（BUILD2_RC=0），
  `pip install ...[otel,huggingface]` 依赖层显示 **`Using cache`**，只有代码层 `--no-deps --force-reinstall` 重跑。
- 工作区恢复干净（dirty=0），测试镜像已清理。

**判据成立**：改业务代码不再重下 100+ 包，构建从 441s → 18s（约 24 倍提速），治本解决用户吐槽的"又是网速问题"。

## 4. 回滚
- Dockerfile 恢复原 38-51 行（单文件改动，无数据/配置影响）。
