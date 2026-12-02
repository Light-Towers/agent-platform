# 2026-12-02 agent-platform 部署：层次2 接线 + review 修复（flag 默认关）

> 读数绑 rev / 镜像 ID / Pod，2026-12-02 实取。基址 126（control-plane），构建机 241。
> 方案：`plan-query-intent-rewrite-wiring-2026-12-01.md` + `plan-query-wiring-review-fix-2026-12-01.md`。
> 强度分档：**已验证（标准生产环境，默认关）**——flag 开启态灰度未做（需人批）。

## 1. 代码版本（字段 1）

| 项 | 值 |
|---|---|
| 本机 HEAD | `47345ef4` |
| 241 checkout | `47345ef4`（bundle 同步，dirty=0） |
| 生产 agent-platform Pod | `774bc7fc-jntbj`（imageID `8e5aef701859c`） |
| 旧 Pod | `77f6598f69-zb9nq`（imageID `fc53cee93ecd6`，embedding 统一版） |

## 2. 执行命令（字段 2）

> 构建/部署脚本为一次性取证脚本，不入库；判据本体（rev / 镜像 / Pod / 读数）在本文件保留。

- 同步：`git bundle create … e1acca81..HEAD` → scp 241 → `git fetch`/`git checkout`
- 构建：`build_with_io_guard.sh <rev> 192.168.100.125 192.168.100.126`（`IMAGES=agent-platform:dev`，IO 守卫 80/6）
- 部署：`kubectl -n agent-platform rollout restart deploy/agent-platform`

## 3. 读数 + 分母（字段 3）

| 读数 | 值 |
|---|---|
| 构建 | `BUILD_PIPE_RC=0`；A1 OK langfuse 5.2.0 |
| 分发回读 | 241 / 125 / 126 均 `8e5aef701859c`（1.93GB） |
| rollout | `successfully rolled out`，新 Pod `774bc7fc-jntbj`（1/1 Running） |
| flag 默认 | `intent_enabled=False` / `rewrite_enabled=False`（零行为变化） |
| 新代码在位 | `intent_rewrite.rewrite_query_for_query` / `RewriteResult` / `Plan.intent`/`rewritten_query` 均可 import |
| /health | 200 healthy |

**本地前置门禁**：eval `15/15 = 100%`（启发式路由基线）；pytest 48 passed（接线+review 修复）；ruff/doc-sync/P19 绿。

## 4. 未跑与待环境（字段 4）

- **真实带鉴权 `/query` 端到端**：探测请求返回 401（生产开了鉴权，探测未带 token）——不是产品缺陷，是探测方式问题。
  默认关下行为由本地 eval + 48 单测覆盖。
- **flag 开启态灰度**：未做。`INTENT_ENABLED`/`REWRITE_ENABLED` 默认值未变，属 D2 行为变更，需人工批准后才灰度。
- 生产 P8/P15 lint 既存红与本批无关。

## 5. 所需依赖（字段 5）

- 内网 126/241/125 可达、kubectl 权限、git bundle 同步通道
- 构建机 241 有 docker + IO 守卫；三台 containerd-k8s 镜像库

## 6. 回滚

- `kubectl rollout undo deploy/agent-platform`（回 `fc53cee93ecd6`/旧 Pod）
- flag 未开，无配置回滚需要
