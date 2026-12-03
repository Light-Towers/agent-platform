# 2026-12-02 意图识别/改写默认开启 + 端到端验证

> 读数绑 rev / 镜像 ID / Pod，2026-12-02 实取。基址 126，构建机 241。
> 方案：`plan-enable-intent-rewrite-default-2026-12-02.md`。
> 强度分档：**已验证（真鉴权 /query 端到端）**。

## 1. 代码版本（字段 1）

| 项 | 值 |
|---|---|
| 本机 HEAD | `b7f483b2` |
| 241 checkout | `b7f483b2`（bundle 同步 dirty=0） |
| 生产 agent-platform Pod | `765f945987-vkb42`（imageID `9d09acefc070d`） |
| 旧 Pod（默认关版） | `774bc7fc-jntbj`（imageID `8e5aef701859c`） |

## 2. 执行命令（字段 2）

> 部署脚本为一次性取证脚本，不入库；判据本体（rev / 镜像 / Pod / 读数）在本文件保留。

- `config.py`: `intent_enabled`/`rewrite_enabled` 默认 False→True（env=false 仍可关）
- 241: `git bundle` 同步 `47345ef4..b7f483b2` → checkout
- `build_with_io_guard.sh <rev> 125 126`（IO 守卫 80/6，A1 OK）
- `kubectl rollout restart deploy/agent-platform`

## 3. 读数 + 分母（字段 3）

| 读数 | 值 |
|---|---|
| 构建 | `BUILD_PIPE_RC=0`；A1 OK langfuse 5.2.0（pip 层命中缓存，构建显著快于全量） |
| 分发回读 | 241 / 125 / 126 均 `9d09acefc070d`（1.93GB） |
| rollout | `successfully rolled out`，新 Pod `765f945987-vkb42`（1/1 Running） |
| **flag 默认** | **`intent_enabled=True` / `rewrite_enabled=True`** |
| /health | 200 healthy |
| 登录 + /query | 登录 200，**带鉴权 /query 200** |
| **SSE status 帧** | `{"type":"status","intent":"direct","rewrite_changed":true,"rewrite_len":7}` + 既有 `tokens_used` 帧 + `done` |

**关键判据**：status 帧真实带出 `intent`（识别结果）与 `rewrite_changed`/`rewrite_len`（改写发生），
且**不含改写全文**（P2-7 隐私脱敏生效）——证明默认开后端到端真跑意图识别与改写。

**本地前置门禁**：pytest 38 passed、eval 15/15=100%、ruff/doc-sync/P19 绿。

## 4. 未跑与待环境（字段 4）

- 真 LLM 路径的**意图/改写质量**（如复杂问题的标签准确性）——本机无 LLM key；生产用真 LLM，
  可继续观察 SSE status 帧的 intent 分布与路由准确率。
- 精确 token 计量（受 execution ctx 边界限制，登记跟进）。

## 5. 所需依赖（字段 5）

- 内网 126/241/125 可达、kubectl 权限、git bundle 通道
- 生产 LLM key（intent L2 / 改写 LLM 真调用）、测试账号鉴权

## 6. 回滚

- 快速：deployment env 注入 `INTENT_ENABLED=false`/`REWRITE_ENABLED=false`（env 覆盖默认值）
- 彻底：`kubectl rollout undo deploy/agent-platform`（回 `8e5aef701859c` 默认关版）
