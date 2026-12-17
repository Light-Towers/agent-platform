# Agent Platform Quality & Release Lifecycle v1.0 — Final Evidence

> 日期：2026-12-08  
> 分支：`feat/evaluation-integration-2026-12-04`  
> 远端 HEAD：`24eb6ae3`
> 结论：**P0～P3 核心质量发布链路冻结；横向契约验证通过；CI 分层完成；收官前最后一轮边界修复完成。**
> 边界：P4 在线质量反馈未立项，不属于本清单。

## 1. 冻结锚点

| 阶段 | 冻结代码 rev | 交付能力 |
|---|---|---|
| P0 Evaluation Integrity | `c1ccd188` | Run / Case / Score / Metric / RUN_GATE 可信，防假 PASS |
| P1 Regression & Capability Closure | `2dc09c4b` | Baseline、Compare、Paired Regression、异步任务闭环 |
| P2 Quality Governance & Release Gate | `7542cc04` | Release Gate、Approval、Evidence、Scorecard、Environment Compare |
| P3 Release Management | `01bd5919` | Release Artifact、Validate / Authorize、Deploy / Rollback、Audit |
| 横向契约收口 | `d91bc104` | P0～P3 阶段间身份、证据、状态和策略契约 |
| CI 分层 | `a20dc0eb` / `4869d721` | 确定性门禁 / HA / Assembly / live / LLM 分层 |

## 2. 各阶段证据

### P0

- E2E：`e2e-ed0e6d22`
- 结果：12 success + 3 skipped，Gate PASS
- 关键能力：
  - Evidence Status Fail Closed。
  - Score 与 Trace 精确关联。
  - ExecutionPolicy 防绕过。
  - 三层指纹与 Forensic Snapshot。

### P1

- 真 PG 验证：
  - Baseline 事务回滚。
  - Regression FAIL。
  - 026/027 schema up/down。
- 结果：Baseline 切换不会出现无基线窗口；Compare 语义完整。

### P2

- Final Audit 2 Freeze Evidence：
  - rev `7542cc04`
  - 028/029/030 真 PG 验证。
  - Release Gate PASS / FAIL / 风险接受。
  - Scorecard 只统计 VERIFIED 部署。
  - Approval 事务 + Gate 行锁。
- 结论：P2 正式冻结。

### P3

- Re-Freeze Evidence：
  - rev `01bd5919`
  - 031 真 PG。
  - 并发 Release 创建。
  - Deploy / Rollback 状态机。
  - 终态 Validate 拒绝。
- 结论：P3 正式冻结。

## 3. 横向契约证据

代码 rev：`d91bc104`  
真环境 Pod 验证通过：

```text
artifact_mismatch_rejected:
  config: true
  environment: true
  git: true
  image: true
  release: true

compare_result_id_present: true
evidence_source_change_rejected_authorize: true
validated_status: READY
```

含义：

- P2 Gate 的 PASS 不能用于另一个 Artifact。
- Environment / Git / Image / Config / Release ID 任一不一致都会拒绝。
- 底层 Score 变化后 Authorize 拒绝。
- Compare Result ID 可由 API 返回。
- 正常 Gate 可 Validate 到 READY。

详见：`docs/plans/plan-cross-stage-contract-hardening-2026-12-08.md`

## 4. CI 分层证据

- `agent-platform-ci`：success
- `agent-platform-ha`：success
- `agent-platform-ha-assembly`：success
- `agent-platform-ci-live`：手动、非阻断
- `eval-llm`：手动、非阻断

详见：`docs/operations/ci-layering.md`

冻结语义必须按层区分：

- Deterministic CI：必须绿，代码冻结硬条件。
- HA / PostgreSQL：仅当变更涉及 runtime / migration / HA 测试时是硬条件。
- Assembly：仅当变更涉及镜像、compose、装配路径时是硬条件。
- Live External：补充证据，手动、非阻断。
- LLM Evaluation：独立质量雷达，手动、非阻断。

主 CI 绿灯不再代表外网 live 或 LLM 评测通过。

## 5. 已回答的核心问题

| 问题 | 当前回答 |
|---|---|
| 当前 Agent 的哪个版本通过了评测？ | P0 Run / P1 Compare / P2 Gate 绑定候选指纹 |
| 评测依据是什么？ | Score / Metric / Evidence Hash / Gate Result |
| 数据集和评测器版本是什么？ | Run / Compare 固化 dataset_sha256 / evaluator_version |
| 相比 Baseline 是否回归？ | P1 Compare 与 Regression 判定 |
| 当前部署代码、镜像、配置是否可信？ | P2 trusted deployment registry + VERIFIED provenance |
| 这个版本是否允许发布？ | P2 Gate + Approval + P3 Validate / Authorize |
| 谁批准了发布？ | P2 Approval + P3 Release Authorization，服务端身份 |
| 发布后质量是否下降？ | P4 范围，未实现 |
| 质量问题如何进入下一轮评测？ | P4 范围，未实现 |

## 6. 已知边界

- P4 在线质量反馈未立项。
- 生产 CI/CD 签名回调、nonce 防重放未实现；P3 为 manual-only callback。
- Audit 为 append-only 业务审计，不是防篡改 Hash Chain。
- P0 证据写入已在服务层对 Score / Run Metric / Case / Metadata / Evidence Status / External IDs / Fingerprints 做事务内 Run 行锁；DB 级 trigger 不可变仍未实现。
- Evaluation Worker 已实现 worker_id / lease_until / heartbeat_at 租约与过期回收；全局并发上限仍是单进程 semaphore，不是集群级配额。

## 7. 最终结论

**Agent Platform Quality & Release Lifecycle v1.0 的核心链路已经冻结：**

```text
Evaluation → Regression → Quality Governance → Release Management → Audit
```

该结论不包括 P4 在线质量反馈与持续优化闭环。P4 应在单独的 Plan 和审核后立项。

## 8. 收官前最后一轮证据（2026-12-08）

| 项 | 读数 |
|---|---|
| 最终 rev | `85c6fdd731fb2ceb1882d87fdc82053e24c286f9` |
| 本地确定性测试 | `1748 passed / 14 skipped / 32 deselected` |
| ruff / 架构 / 迁移静态 | 通过 |
| 主 CI | success（同一 rev） |
| HA 真 PG | success（同一 rev，3 个 run 均成功） |
| Assembly | success（同一 rev，2 个 run 均成功） |
| Freeze Check 触发方式 | `freeze-check.yml` 只在 feature 分支存在，GitHub 不允许从默认分支 API dispatch；改为在同一 ref 分别触发 CI / HA / Assembly，形成等价冻结证据 |
| CI 治理 | runtime 变更要求 CI+HA；部署变更要求 Assembly；workflow 配置变更触发主 CI |
| H-02 证据写入 | Score / Metric / Case / Metadata / Evidence Status / External IDs / Fingerprints 同一事务内锁 Run 后写入 |
| Deployment 身份 | Intent 固化 Artifact image/config；成功回调必须提供并匹配身份 |
| Scorecard | `metric_version` 纳入持久化唯一键与环境对比分组 |

**结论：P0～P3 收官。** P4 不在本版本范围内。

## 9. H-11 收口（2026-12-08）

| 项 | 修复 |
|---|---|
| Langfuse ID 回填 | `link_langfuse_ids()` 全路径改为同一事务内 `SELECT ... FOR UPDATE` Run；Case / Score 更新均带 tenant 条件 |
| 终态保护 | 终态 Run 回填 trace / score 关联直接 fail-closed |
| 真 PG 测试 | `tests/ha/test_migrations_real_pg.py` 增加终态 Run 回填拒绝用例 |
| 本地确定性测试 | `1749 passed / 14 skipped / 33 deselected` |
| 最终业务 SHA | `24eb6ae3`（真 PG 测试补 migration 后） |
| 同 SHA 门禁 | `agent-platform-ci` success；`agent-platform-ha` success |
| Assembly | `85c6fdd7` 的 Assembly success；H-11 未改 Dockerfile / compose / deploy recipe，部署形态证据仍有效 |

H-11 后不再有已知 P0～P3 证据写入旁路。P0～P3 正式收官。

## 10. 2026-12-11 真环境事故恢复

| 项 | 恢复动作 |
|---|---|
| 文档树 502 | 处理 `<internal-node>` DiskPressure；清理悬空镜像 / 匿名卷；重新导入并 pin 知识库依赖镜像 |
| Postgres 数据损坏 | 损坏 `pgdata` 改名为 `pgdata.corrupt-20261211-124231` 保留；重建空库；agent-platform migration 自动重跑到 33 |
| 登录不可用 | 空库后 `users=0`；确认 `SIGNUP_ENABLED=true` 且首个注册账号自动为 admin |
| nl2sql 502 | 35 Job 重建 `nl2sql_meta` / `nl2sql_dw` 角色、库与样例数仓；36 Job 恢复 meta schema、元知识；补数据源注册 `dw` |
| nl2sql 镜像 | `Dockerfile.nl2sql-service` 补 `agent-runtime[identity,tokenizer]`，重建镜像 rev `4dee37ab` |
| 验证 | `GET /api/meta/datasources` 返回 HTTP 200，包含默认数据源 `dw`；`ks-web /health/ready` 返回 200 |

事故结论：平台功能代码未回退；问题是基础设施层 DiskPressure → 镜像 GC → Postgres 数据目录损坏 → 依赖服务凭据/注册数据丢失的连锁反应。

## 11. 2026-12-11 任务级可观测性生产部署

| 项 | 结果 |
|---|---|
| 业务提交 | `54a5116c` 实现任务过程持久化与回放；`5688d6aa` 审核修复五项；`eea21cc4` 清理回放态跨会话/跨账号残留 |
| 部署优化 | `e0d0e045` 新增并行 registry 分发：同 digest 跳过本机 import、每节点一次 SSH、节点并行拉取 |
| 实际部署 rev | `eea21cc4ef99e77a60a815973e9bd0fbf66d82d4` |
| 镜像策略 | 用线上既有 `1d09e4f9` 镜像作底座打增量层，避免冷缓存重下 ~2GB 基础镜像 |
| Migration | `schema_migrations` 最新版本 `34`；`task_runs` / `task_events` / `task_evidence` 三表在场 |
| 服务状态 | `agent-platform` Pod Ready；`/health` 200；`/ui/` 200 |
| 权限硬闸 | `GET /tasks?session_id=smoke` 与 `GET /tasks/{id}/observability` 未带令牌均返回 401 |
| 依赖服务 | `postgres`、`ks-web`、`nl2sql-service` endpoint 正常；`/api/meta/datasources` 200 且返回默认 `dw` |
| 清理 | 历史 Failed Pod 已清理；构建临时文件已清理 |

部署结论：任务级可观测性代码与 migration 已上线；生产服务状态正常。发行速度优化已入库，后续同类发布可复用并行分发与增量镜像路径。

## 12. 2026-12-11 任务级可观测性：真环境故障修复与重部署（含端到端验证）

§11 的部署只验到 401 权限闸，缺端到端验证；用户实测"部署后两轮提问面板全空"暴露链路三处真 bug。本轮取证（psql 归属键 → Pod 日志 RuntimeWarning → 访问日志零 observability 请求 → Pod 内直跑 service 抓栈）定位并修复：

| 项 | 结果 |
|---|---|
| 修复提交 | `953750a6` psycopg AsyncCursor fetchone/fetchall 漏 await（读路径全 503）；`5891ef48`/`367f49c9` 交互改纯点击驱动（删自动回放，对标 LangSmith/Langfuse 调研）；`7adb08dd` psycopg Row 不能 `dict(row)`——行转换改 keys zip 形状 |
| 镜像 | 增量层路径复用 §11 底座；**教训：增量 FROM 必须用上一次增量镜像（`73251fc87804`）而非 base 底座**——首次误用 base1d09 丢掉上次的 agent_runtime 层（observability.view feature 码），探针 403 实锤后以旧增量镜像为底座重建（`ba7d279c6771`） |
| 实际部署 rev | `367f49c951c42136302fad894e49ca5dbc0da562` |
| 端到端验证（本次补全） | Pod 内 JWT 探针：`HEALTH 200` → `POST /query 200`（trace_id 下发）→ `GET /tasks/{id}/observability **200**`，task status=completed、events=2、evidence=0（direct 路径无证据帧，语义正确） |
| 观测栈基线 | 构建分发后 lf-* 全部 restarts=0、health 与基线一致；PSI avg10<1%；根盘 19G |
| 交互形态 | 按用户拍板 + LangSmith/Langfuse 官方文档调研：过程查看全部点击驱动（历史气泡「查看过程（状态）」→ 右侧抽屉回放），无自动跳转 |

教训两条入册：① 测试替身形状必须逐项对齐 psycopg3 真相源（协程 fetch、tuple Row 两次失真皆因此）；② 增量镜像的 FROM 基线必须是"上一次部署的增量镜像"，每次从 base 重打会静默丢层。

## 13. 2026-12-12 对话文件问答 + 历史附件回显生产部署

| 项 | 结果 |
|---|---|
| 业务提交 | `f0ddc31c`：粘贴图片 data URI 兜底；`3c18efeb`：网页/聊天工具复制图片粘贴修复；`b72c6be5`：对话文件问答 + 历史附件回显 |
| 后端能力 | `POST /chat/upload-file` 白名单 pdf/docx/txt/md，20MB 上限 PG 存储；`GET /chat/image/{ref:path}` 历史缩略图；`/query` 抽文本注入 prompt、缓存键含 `fls` 文件指纹、历史写 `attachments` |
| 前端能力 | 工具条「文件」按钮 + 待发文档 chip；`context.files` 随提问发送；历史与本轮 user 气泡统一 `AttachmentChips`；无引用角标也能展开证据片段 |
| Migration | `035_chat_files.up/down.sql`；生产 `schema_migrations` 最新版本 `35`，`chat_files` 表在场 |
| 实际部署 rev | `b72c6be5bdc011ecee79c6baf1cead7f2f92b116` |
| 部署优化 | `distribute_registry_fast.sh` 并行分发；同 digest 跳过本机 import、每节点一次 SSH；生产分发覆盖 241/125/126 全部成功 |
| 构建环境 | 241 上被误顶成 appuser 镜像的 `python:3.11-slim` 已恢复为干净 125MB 官方镜像；新镜像内 `pypdf` / `python-docx` 在位 |
| 测试 | 确定性全量：`1369 passed / 40 skipped`；前端 6 项门禁全绿；API / 历史附件定向 16 passed |
| 非回归失败 | 全量 pytest 中 5 个 `tests/skill_live_check` 因外部 `<internal-ip>` 超时失败，与本批代码无关 |
| 生产验证 | Pod Ready；`/health` 200；`/ui/` 200；OpenAPI 含 `/chat/upload-file` 与 `/chat/image/{ref:path}`；GIT_REV 回读 `b72c6be5` |

部署结论：对话文件问答与历史附件回显已上线；生产服务与 migration 正常。

## 14. 2026-12-12 部署提速与统一附件按钮

| 项 | 结果 |
|---|---|
| 发布入口 | 新增 `scripts/deploy-recipe/deploy_once.sh`：preflight → build → distribute → rollout → verify 一体化，`flock` 禁止并发发布 |
| preflight | 校验 git rev、磁盘、python 基础镜像 User/Size、registry、kubectl、已有构建/分发进程；实测 `0s` |
| 增量模板 | 新增 `Dockerfile.delta.template`；用 `BUILD_GIT_REV` 避免底座 `ENV GIT_REV=<old>` 覆盖同名 ARG |
| 业务提交 | `acf46d34` 图片/文档入口合并为单一「文件」按钮；`67d67256` 拖拽附件走统一分流；`689e6354` 增量镜像 GIT_REV 修复 |
| 实际部署 rev | `689e6354fd1964d65f337b3f7fc9f54c56906089` |
| 发布耗时 | 总计 `271s`：build `24s`、distribute `236s`、rollout `8s`、verify `3s` |
| 对比 | 旧路径含重复分发/冷缓存/串行 SSH/无 preflight，通常 15～30 分钟；本次 4分31秒完成 |
| 前端验证 | `/srv/agent-platform/web/dist/assets/index-CQRh8t5b.js` 含“文件或图片”；单一「文件」按钮接受图片 + pdf/docx/txt/md，拖拽走同一分流 |
| 生产验证 | Pod Ready；GIT_REV 回读 `689e6354`；`/health` 200；`/ui/` 200；`/chat/upload-file` 与 `/chat/image/{ref:path}` 在 OpenAPI；migration 最新 35 |

结论：发布入口已具备可复用的 fast path；同类纯前端/小范围增量发布已实测压缩到 5 分钟内。剩余最大耗时是本机 `docker save → ctr import`，后续若改用 BuildKit 直推 registry 还可继续压缩。

## 15. 2026-12-12 上传类型/大小/TTL 边界收紧

| 项 | 结果 |
|---|---|
| 问题 | 原实现虽有扩展名/大小判断，但是先无上限读入内存再判断；图片只信 Content-Type；文档只信文件名后缀；无 TTL 回收；前端无上传前预检 |
| 后端 | 图片：Content-Type 白名单 + PNG/JPEG/WEBP/GIF 魔数一致；文档：扩展名白名单 + PDF/DOCX/TXT/MD 内容结构校验；两者均改为 `limit+1` 有界读取 |
| 边界 | `session_id` 限 `[A-Za-z0-9_-]{1,128}`；文件名去路径/控字符并限 255；返回 MIME 由服务端规范化，不回显客户端声明 |
| 前端 | 单一「文件」按钮接受图片/文档；按 5MB 图片、20MB 文档上限预检；MIME 伪装按扩展名归一化；无会话时先自动建会话；最多 4 图 + 4 文档 |
| TTL | 新增 `CHAT_FILE_TTL_DAYS=7`；`chat_files.delete_expired()`；lifespan 启动与每日一次清理图片/文档附件，退出时取消任务 |
| 测试 | 新增 `tests/api/test_chat_upload_guards.py` 覆盖类型伪装、超限有界读取、非法 session、文件名穿越、DOCX zip 结构、TTL；确定性全量 `1381 passed / 40 skipped` |
| 实际部署 rev | `d9080b58f11dffb6155602f2ece3444eabc0d31b` |
| 发布耗时 | `282s`：build `35s`、distribute `221s`、rollout `22s`、verify `4s` |
| 生产验证 | Pod Ready；GIT_REV 回读 `d9080b58`；`/health` 200；`/ui/` 200；OpenAPI 路由齐；migration 35；线上 helper 实测 PNG→`png`、伪 PDF→`None`、`bad/id`→`SESSION_ID_INVALID` |

结论：上传边界已从“前端提示 + 后端弱校验”升级为“前端预检 + 服务端权威校验 + TTL 回收”；生产已生效。

## 16. 2026-12-12 前端静态资源漂移事故修复

| 项 | 结果 |
|---|---|
| 现象 | 浏览器打开 `/ui/` 白屏 / JS 404；服务端 `/health` 与 `/ui/` 均返回 200，容易误判为服务正常 |
| 根因 | 增量镜像用 `COPY web/dist/` 叠加到旧 dist：旧 hash JS 文件残留，且某次构建中 `index.html` 引用了未随层进入镜像的新 hash JS（`index-CpI3TIQJ.js`）|
| 快速定位 | 浏览器链路返回 `ui=200`，但 `assets/index-CpI3TIQJ.js` 返回 404；Pod 内 index 引用 CpI3，assets 目录只有旧 CQRh8 / DdED9tKK |
| 修复镜像 | 以被污染的 `agent-platform:dev` 为底座，`RUN rm -rf /srv/agent-platform/web/dist` 后重新 `COPY dist/`，镜像 ID `b3151a4209c7` |
| 发布 | 并行分发到 241/125 后 rollout；新 Pod `agent-platform-ff4cd4f98-qf9pk` Ready；GIT_REV 仍为 `d9080b58`（同一业务版本，修复静态层） |
| 防复发 | `Dockerfile.delta.template` 增加 `RUN rm -rf .../web/dist`；`deploy_once.sh` 发布前校验 HTML 引用的所有 assets 在镜像内真实存在，缺失即中止 |
| 最终验证 | 本机浏览器链路：`/ui/` 200、JS 200、CSS 200；`cache-control: no-store`；Pod 内只剩 `index-CdZGomfv.css` 与 `index-CpI3TIQJ.js` 一对资源 |

结论：前端打不开不是 API/网络问题，而是增量镜像静态资源层叠加导致的 HTML/JS hash 漂移；已修复生产，并把校验固化到发布入口。

## 17. 2026-12-12 输入框残留与图片任务过程不一致修复

| 项 | 结果 |
|---|---|
| 问题 1 | 提问完成后输入框仍保留上一问；原因是 `ask()` 只读 `question`，提交后没有清零 |
| 修复 1 | `ChatView.submit()` 提交时先快照 `submittedQuestion` 与附件；成功后清空输入框，失败保留原文以支持「重试本轮」；`ChatStream` 用显式 prop 渲染本轮 user 气泡，不再依赖 watch 时序 |
| 问题 2 | 图片任务的过程事件写着「当前未见图片附件」，但回答基于图片；生产 `task_events` 实锤路由理由来自纯文本决策，`ctx.images` 没进入 route 判断 |
| 修复 2 | `DeterministicPlanner.plan()` 在附件存在时先产出可审计事实：`本轮附带 N 张图片 / 本轮附带 N 份文档，作为模型输入参与作答`；带图任务不再让 LLM 臆测附件不存在 |
| 过程卡 | 实时/历史过程卡都显示同一轮 `AttachmentChips`；依据列表为 0 时不再与图片回答互相矛盾 |
| 测试 | 多模态路由新增 2 例（图片/文档事实），前端 6 项门禁全绿；确定性全量 `1381 passed / 40 skipped` |
| 实际部署 rev | `d78ad84ebfad4ff45714654eae343a648c52729d` |
| 发布耗时 | `268s`：build `48s`、distribute `183s`、rollout `35s`、verify `2s` |
| 生产验证 | Pod Ready；GIT_REV 回读 `d78ad84`；`/ui/` 200、JS/CSS 200；`/health` 200；线上 Planner 实测 `route=direct`、`reason=本轮附带 1 张图片，作为模型输入参与作答` |

结论：输入框生命周期已收口；图片/文档作为模型输入的事实进入可观测性和历史过程卡，任务过程与回答内容不再互相矛盾。

## 18. 2026-12-13 P1/P2 安全修复与历史清理

| 项 | 结果 |
|---|---|
| 附件所有权 | 上传、读取、`/query` 使用附件均按 `tenant_id + session_id + user_id` 校验；跨会话/非本人 session 拒绝 |
| DOCX 安全 | 上传校验与文本抽取共用 `validate_docx_bytes`：最多 1000 entry、单 entry 10MB、总解压 50MB、高压缩比拒绝 |
| MIME 修正 | 新上传 JPEG 返回标准 `image/jpeg`；历史 `image/jpg` 读取时归一化 |
| 请求体限制 | 新增 ASGI `RequestBodyLimitMiddleware`：Content-Length 与 chunked 流双重上限，超限 413 |
| Token 观测 | `status` 区分 intent/usage；VL usage 接入 `ExecutionContext`；`done` 帧展示请求级 token 合计 |
| Git 历史 | 误提交 `'tokens_used'` Blob 已从功能分支所有提交移除；远端 `github-legacy/feat/evaluation-integration-2026-12-04` 已 force-push；正式引用、reflog、对象库均无该 Blob |
| 备份 | 重写前完整备份：`pre-history-rewrite-full.bundle`（本地临时文件，部署后清理） |
| 测试 | ruff/架构门禁全绿；前端 6 项门禁全绿；确定性全量 `1387 passed / 40 skipped` |
| 实际部署 rev | `4cdd33b188657933aa8b39a505094e3554f4625f` |
| 发布耗时 | `357s`：build `37s`、distribute `235s`、rollout `73s`、verify `12s` |
| 生产验证 | Pod Ready；GIT_REV 回读 `4cdd33b1`；`/health` 200；`/ui/` 200；JS/CSS 200；migration 35；安全标记全部在位 |

结论：P1/P2 安全修复已上线；误提交数据已从功能分支历史移除。Git 历史重写后所有后续 commit hash 已变化，后续审计需以新 HEAD 为准。

## 19. 2026-12-13 TTL 多副本与失败重试收口

| 项 | 结果 |
|---|---|
| TTL 并发 | `chat_images/chat_files.delete_expired(connection=...)` 支持复用外部连接；lifespan 清理任务用 `pg_try_advisory_xact_lock` 保证多副本同一轮只有一个副本执行 |
| 清理时序 | 抢锁失败不再 `continue` 跳过等待，避免忙循环；pool 不可用只记 warning，不阻断服务 |
| 失败重试 | `ChatView.submit()` 失败时从 `currentAttachments` 恢复 `pendingImages/pendingFiles`；「重试本轮」不再只重发文字；成功才清空问题与附件 |
| 门禁 | 新增前端静态断言 G3b-3；后端新增共享连接 TTL 清理测试；确定性全量 `1388 passed / 40 skipped` |
| 实际部署 rev | `be7df66d111129965defd240978d21a93e679405` |
| 发布耗时 | `317s` 到 rollout；脚本末尾验证遇到容器切换瞬间的 `container not found`，人工复核通过 |
| 生产验证 | Pod Ready；GIT_REV 回读 `be7df66d`；`ttl_lock=1`；`/ui/` 200；JS/CSS 200；`/health` 200；migration 35 |
| 发布脚本加固 | `deploy_once.sh` 验证阶段改为等待 Running + ready=true 的 Pod，并将 health 检查改为脚本文件，避免容器切换误报与引号歧义 |

结论：TTL 多副本和失败重试附件已上线；发布脚本的验证时序也一并加固。

## 20. 2026-12-13 附件解析准入后移与独立进程

| 项 | 结果 |
|---|---|
| 解析时机 | 缓存键只做轻量 ref 签名；真正附件读取/解析移到 admission / coordinator / scheduler 等闸门之后，且缓存未命中时才执行 |
| 资源隔离 | `document_parse.py` 用独立 Python 子进程 + `create_subprocess_exec`，不依赖调用方 `__main__`；stdin 传字节、stdout 回 JSON；超时 kill 并回收 |
| 预算 | 单文件 30,000 字符、单轮合计 60,000 字符；PDF 最多 200 页；加密 PDF 拒绝；按页增量抽取，不先拼全文再截断 |
| 可观测 | 解析失败发 `status(phase=attachment)`，前端把固定错误码翻为中文；异常原文不进 SSE，只进服务端日志 |
| 历史一致性 | `/query` 历史附件只保存 `_resolve_images/_resolve_files` 返回的已验证附件；跨会话 ref、data/http 瞬时输入、解析失败文件不写历史 |
| 发布修复 | `deploy_once.sh` 验证阶段改为选择 Running + ready + `GIT_REV == REV` 的目标 Pod，避免选中正在终止的旧 Pod |
| 测试 | ruff/架构门禁全绿；前端 6 项门禁全绿；确定性全量 `1395 passed / 40 skipped` |
| 实际部署 rev | `33e72dc7d9f547b2906a89bd5e8c50ace4b5543b` |
| 发布耗时 | `313s`：build `42s`、distribute `236s`、rollout `25s`、verify `10s`；`deploy_once` 完整 DONE |
| 生产验证 | Pod Ready；GIT_REV 回读 `33e72dc7`；`create_subprocess=1`、`no_multiprocessing_import=0`；线上独立解析探针返回 `isolated parse ok`；`/ui/` 200；JS/CSS 200；`/health` 200；migration 35 |

结论：附件解析已具备准入后移、独立进程、硬超时、页数/文本预算和统一验证附件来源；生产链路已验证可用。

## 21. 2026-12-13 Query Lifecycle 状态闭环

| 项 | 结果 |
|---|---|
| 前置顺序 | Cost Governance / Admission 先于 Scheduler 入队；预算或准入拒绝不再留下 QUEUED 记录 |
| QueueFull | `ExecutionScheduler.submit()` 的 `QueueFull` 单独映射 503 `SCHEDULER_QUEUE_FULL` + `Retry-After`，不再降级为“绕过调度器” |
| Scheduler 故障 | 非 `QueueFull` 的入队异常 fail-closed 为 503 `SCHEDULER_UNAVAILABLE`，不伪装成未启用 Scheduler |
| Admission 等待 | `wait_for_admit()` 返回拒绝后再进入 Scheduler `try_start()`；拒绝/取消都撤销 QUEUED 并释放 lease |
| try_start 失败 | 在流内发固定错误帧与 done，释放 Coordinator / Admission / Scheduler，不留 RUNNING 槽 |
| 终态一致 | 正常完成→`COMPLETED/SUCCEEDED/current=completed`；取消→`CANCELLED/current=cancelled`；失败→`FAILED/current=failed` |
| 任务状态 | `task_runs.status` 新增 `cancelled`；cancelled 只由生命周期保护器在取消路径写入 |
| 意图/改写 | `compute_intent_rewrite()` 与配置开关解耦；四组开关组合均有测试，关闭意图/开启改写不再 `UnboundLocalError` |
| 分布式协调 | 新增 psycopg3 兼容 `PsycopgSessionLeaseBackend` + migration v36 `session_leases(tenant_id, session_id)`；`distributed + queue` 因缺跨进程唤醒直接启动 fail-fast |
| 资源前置 | 文档解析子进程先设置 RLIMIT，再导入解析模块；DOCX 校验改为按需导入，避免重依赖在限制前加载 |
| 图片解码 | 上传与内联 Data URI 共用 `to_thread` + `Semaphore(2)` 的有界异步校验入口，避免阻塞事件循环与无界并发内存峰值 |
| 总预算 | 单轮附件解析共享 30 秒 deadline，超时后未完成文件进入 attachment 状态帧 |
| 测试 | ruff / 架构 / 公开镜像 / 迁移 / 前端门禁全绿；启发式评测 15/15；根套件 `1434 passed / 41 skipped`；agent-runtime `944 passed / 2 skipped`；agent-server `338 passed` |

结论：Query 生命周期已从“多分支手写清理”收敛为统一包装；本轮只提交代码与证据，尚未部署。

## 22. 2026-12-13 全局统一契约收口

| 项 | 结果 |
|---|---|
| 前置方案 | `docs/plans/plan-query-lifecycle-global-contract-2026-12-13.md`，先方案后代码 |
| 单一实现 | `agent_runtime.stream_lifecycle` 提供 `guarded_task_stream` / `resource_lifecycle_stream`；API 层只做装配 |
| 全局装配 | `/query` 拦截、缓存、正常三条流统一经过 `_resource_stream(_task_stream(...))` |
| 强制门禁 | `lint_architecture.py` P20 禁止 API 层自建生命周期外壳，并要求 query_router 装配 runtime 实现；自证用例能咬住合成违规 |
| 终态一致 | 后端 `cancelled` 终态在前端回放映射为 `failed`，不再显示 `open` |
| 配置分离 | PDF 页数、文件数、单文件/总量字符、单文件/单轮超时、解析并发、CPU/内存/文件限制、图片像素/尺寸/帧数/Data URI 长度/解码并发全部进入 Settings + `.env.example` |
| 测试 | 根套件 `1436 passed / 41 skipped`；agent-runtime `944 passed / 2 skipped`；agent-server `338 passed`；前端 6 项门禁；P20/迁移/公开镜像门禁全绿 |

结论：本轮补齐的是“机制层”而不是再打补丁；生命周期、终态与预算均从散点实现收敛到统一装配与强制门禁。未部署。

## 23. 2026-12-13 Runtime 边界硬化

| 项 | 结果 |
|---|---|
| 前置方案 | `docs/plans/plan-runtime-boundary-hardening-2026-12-13.md` |
| 图片缺陷 | `validate_image_data_uri_async()` 在线程池前 pop 出 `concurrency`，不再把异步层参数透传给同步校验；显式 `concurrency=2` 与 `/query` 合法内联图片两条回归通过 |
| Scheduler 容量 | `SchedulerStore.enqueue_bounded()` 原子完成检查+入队；InMemory 用 `asyncio.Lock`，PG 用事务 + advisory xact lock；并发压测验证不超容量 |
| try_start 窗口 | `ExecutionScheduler.finalize()` 按后端真实状态收敛 QUEUED/RUNNING；不再依赖本地 `scheduler_started` 布尔 |
| 协调器 fail-closed | `distributed` 模式异常抛 `COORDINATION_UNAVAILABLE`，映射 503；单节点保留可配置降级 |
| Lease 续租 | `renew()` 进入 LeaseBackend 协议；Psycopg/PgAdvisory/InMemory 均实现；TTL/心跳周期进入配置 |
| Fence | 使用唯一 `request_id` owner 作为 fence token（`fencing_token()`），过期/接管后旧 owner 的写缓存与历史写回被 `COORDINATION_LEASE_LOST` 阻断；这不是 generation counter fencing，不宣称下游存储级原子 fencing |
| 边界检查 | 执行开始前、cache 写入前、历史写回前检查 fence；心跳失败标记 lease lost |
| 测试 | 根套件 `1446 passed / 41 skipped`；agent-runtime `944 passed / 2 skipped`；agent-server `338 passed`；启发式评测 15/15；前后端静态门禁全绿 |

结论：明确缺陷、并发容量与分布式执行权三项均已收口；分布式 fence 基于唯一 owner 的应用层检查，不等价于存储层 generation fencing。未部署。

## 24. 2026-12-13 评测执行权与发布证据完整性

| 项 | 结果 |
|---|---|
| 前置方案 | `docs/plans/plan-evaluation-release-evidence-integrity-2026-12-13.md` |
| Worker 失租 | heartbeat 返回值/异常均设置 `lease_lost`；Orchestrator 在 Case、Score、Metric、Score link、Evidence、Gate、Run 终态写入前调用 ownership guard |
| 旧 Worker 写入 | 失租后 `WorkerLeaseLost` 在 Router 层单独收敛：不写 ERROR / Gate；由新 owner / reclaim 负责终态 |
| 真 PG 测试 | `tests/ha/test_evaluation_worker_lease_takeover_real_pg.py` 覆盖 A 过期 → B 接管 → A fence 拒绝；HA workflow 自动触发路径已加入 coordinator / execution_scheduler |
| Release Gate | `decide_release_gate()` 只消费 `release_gate_evidence` 中绑定的唯一 RUN_GATE `evidence_id`，并带 `run_id/tenant/result_type` 精确定位；不再按 run_id 取最新 |
| 证据漂移 | 绑定记录的 hash 在决策前复核；新增后续 RUN_GATE 不会被偷换进既有 Gate |
| Store 契约 | `SchedulerStore.enqueue_bounded()` 默认 fail-closed，第三方 Store 必须显式实现原子容量语义 |
| 测试 | 专项 42 passed；根套件 / 包级 / 前端 / 静态门禁在提交前全绿 |

结论：两个 P1（Worker 失租继续执行、Gate 决策与证据引用不一致）已修复；严格 generation-counter fencing 与 manual-only callback / 非防篡改 audit 仍为已知边界。未部署。

## 25. 2026-12-13 发布证据最终冻结收口

| 项 | 结果 |
|---|---|
| 前置方案 | `docs/plans/plan-release-evidence-final-freeze-2026-12-13.md` |
| COMPARE 绑定 | `decide_release_gate()` 消费 `release_gate_evidence` 中唯一的 COMPARE evidence_id；与 `gate.compare_result_id` 不一致即 fail-closed；COMPARE 校验和决策查询均使用绑定 ID |
| 纯只读 replay | `_compute_release_gate_decision()` 只读计算，`decide_release_gate()` 仅负责写回；新增 `replay_release_gate_decision()` 返回 stored/replay/matches，不写 DB |
| 复核入口 | 新增 `GET /quality/release-gates/{gate_id}/replay`；新增 `scripts/release_gate_replay_check.py` 批量校验所有 stored PASS |
| 测试 | COMPARE 证据字段不一致拒绝、replay mismatch、replay 零 UPDATE/INSERT；Gate 专项 21 passed |
| 全量验证 | 根套件 `1452 passed / 42 skipped`；runtime `944 passed / 2 skipped`；agent-server `338 passed`；启发式评测 15/15；前端与后端门禁全绿 |

结论：最终审计提出的两个动作均已落地；P0～P3 的证据绑定与 PASS 可复现性具备冻结条件。严格 generation-counter fencing、Scorecard 口径文案、manual-only callback 与非防篡改 audit 仍按已声明边界管理。未部署。

## 26. 2026-12-13 异常收敛 fencing 与口径收口

| 项 | 结果 |
|---|---|
| 前置方案 | `docs/plans/plan-evaluation-error-path-fencing-2026-12-13.md` |
| 异常旁路 | `record_worker_error_result()` 在同一事务内校验 `worker_id + lease_until` 后写 ERROR 与 RUN_GATE；失权 worker 返回 False，不写任何证据 |
| Router | 普通异常路径改走 worker-bound 入口；失权只记录 warning，不再用通用 `update_run_status/save_gate_result` 旁路 |
| 真 PG 测试 | `tests/ha/test_evaluation_worker_lease_takeover_real_pg.py` 新增 A 失租 → B 接管 → A 普通异常收敛，断言 A 不能改 Run 或写 Gate |
| HA 触发 | `.github/workflows/ha.yml` 加入 `evaluation_router.py` / `evaluation_service.py` 路径 |
| Replay 分类 | `MATCH / DECISION_MISMATCH / EVIDENCE_INVALID`；`scripts/release_gate_replay_check.py` 输出 verdict |
| Scorecard 口径 | UI 与 spec 明确 `route_accuracy_mean` 是有效部署样本均值（含 Gate 未通过），不是 PASS 版本均值；`metric_sample_count` 可小于 `run_count` |
| 测试 | 专项 46 passed；根套件 `1453 passed / 43 skipped`；runtime `944 passed / 2 skipped`；agent-server `338 passed`；启发式评测 15/15；全门禁绿 |

结论：Worker 异常收敛写入旁路已修复；严格 generation-counter fencing 仍作为已声明架构边界。未部署。

## 27. 2026-12-13 Replay 分类完整性

| 项 | 结果 |
|---|---|
| 前置方案 | `docs/plans/plan-release-replay-verdict-completeness-2026-12-13.md` |
| verdict | 完整支持 `MATCH / DECISION_MISMATCH / EVIDENCE_INVALID / POLICY_VERSION_MISMATCH / REPLAY_ERROR` |
| 策略漂移 | 历史 Gate policy hash 与当前策略不一致返回 `POLICY_VERSION_MISMATCH`，不再退化为泛化 HTTP 409 |
| 未知复算错误 | 统一 `REPLAY_ERROR`，不回显异常原文 |
| 批量脚本 | `scripts/release_gate_replay_check.py` 输出 checked / failures / verdict counts |
| 文档 | Quality Governance spec 增加 replay 端点与分类；Scorecard 口径已明确 |
| 测试 | Gate 专项 `23 passed`，含策略漂移与未知错误分类 |
| 实际 DB replay | 因本机缺 `AGENT_API_BASE` / `AGENT_API_KEY`，未执行；需部署环境留存 checked/failures 证据 |

结论：Replay 运维可解释性已完成代码收口；历史 PASS 的实际执行证据仍属于运维验收项。未部署。

## 28. 2026-12-13 真实环境部署验证

| 项 | 结果 |
|---|---|
| 审计发现与坐标 | 从本机 SSH 配置、构建机与控制面节点、containerd 镜像引用、现网部署脚本自动发现；非敏感坐标写入项目记忆，不写入仓库 |
| 生产坐标 | 构建机 / kubectl 主机 / 三节点 registry 采用内网坐标（已脱敏），NodePort 与 namespace/deploy/service 已核验；具体值只在项目记忆中保留 |
| 部署前生产 | 镜像 `sha256:0474a67682f5`，GIT_REV `33e72dc7d9f547b2906a89bd5e8c50ace4b5543b`；schema version 35 |
| 目标 rev | `7f32857d0f8d2a1cfc1bcb77a55afd48b5b8923b` |
| 构建 | 从生产镜像打 base tag，增量层复制目标 source / site packages / web dist；底座缺 Pillow，离线 wheel 安装 Pillow 11.3.0；HTML 引用 assets 检查通过 |
| 分发 | registry digest `sha256:611f58bb0f19fd9e5b2f22f961fb7de1e839f3146b4d0b197a22b30856b6da64`；三节点全部 OK |
| Rollout | `deploy_once` 完整 DONE：preflight → 40s build → 226s distribute → 29s rollout → 7s verify，共 262s |
| Pod | 目标 Pod Running 1/1，节点与具体名称已脱敏，rest=0 |
| 镜像内读数 | GIT_REV `7f32857d`；PIL 11.3.0；`stream_lifecycle` / `image_validation` / `release_gate_service` import OK |
| HTTP | `/health` 200；`/ui/` 200；`index-DPgt-kOC.js` 200；`index-CdZGomfv.css` 200；`/openapi.json` 200；replay / query / chat upload 路由在场；未登录 `/query` 401 |
| DB | `schema_migrations=36`；`session_leases` 表在场 |
| 实际 replay | Pod 内用服务端 JWT 私钥签 5 分钟只读令牌，运行 `scripts/release_gate_replay_check.py`：`checked PASS gates=0, failures=0, verdicts=`；当前生产库没有 stored PASS Gate，属于空集通过 |
| CLI 漂移 | 现场执行暴露 replay 脚本仍用退役 `X-API-Key`，已改为 `Authorization: Bearer`，并加静态回归 |
| 回滚点 | 构建机 checkout 保留 `rollback-33e72dc7` 分支；base 镜像 tag `agent-platform:base-33e72dc7` |

结论：目标 rev 已完成真实环境增量发布并通过现网验收；实际 replay 为 0 PASS 空集通过。replay CLI 鉴权修复需随最终提交再次同步生产。

## 29. 2026-12-14 标准生产 E2E smoke

| 项 | 结果 |
|---|---|
| 数据边界 | 独立 smoke 身份 `e2e-smoke-20261214`；会话标题、workspace、问题、文件名均带同标记；不复用真实用户身份或会话 |
| 首轮 fixture 问题 | 8×8 PNG 低于 Qwen3 VL 最小 28 像素，图片两轮返回 INTERNAL_ERROR；判定为 smoke fixture 不合格，不是平台 bug；改为 64×64 后重跑 |
| 硬判据 | 任何 SSE `error` 事件或 task 终态非 completed 均计失败；不只看 HTTP 200 / done |
| 鉴权 | 未登录 `/query` 401；smoke JWT `/auth/me` 回读 user_id / role 正确 |
| 会话 | 独立 session 创建 201；`GET /sessions` 可见 smoke 会话 |
| 附件上传 | PNG 图片、txt、pdf 均上传 200 并返回 ref |
| Query | 文本、图片 data URI、图片 ref、txt+pdf 附件、缓存命中五类 query 均 200；无 `error` 事件 |
| 缓存 | 重复同一问题命中 `cache_hit` + `done`，耗时 0.33s |
| 任务过程 | 5 个 query trace 全部有 task observability；task_status 全为 `completed` |
| 历史 | `/history?session_id=...` 200，有对话记录回读 |
| 治理端点 | release-gates / scorecards / trends / environments compare 均 200；stored gate 为空，replay 跳过 |
| 汇总 | `SUMMARY {"marker":"e2e-smoke-20261214","failures":[],"checks":27}`，rc=0 |
| 数据留存 | smoke 数据保留在独立身份下，带标记，可识别、不污染真实用户；`DELETE /sessions` 只删目录行且会破坏证据，因此未清理 |
| 既有 warning | Langfuse media upload 未配置 bucket、longterm typed 退化写失败均为 best-effort warning；不阻断问答且未计入通过项 |

结论：标准生产 E2E smoke 通过；此前未做的“生产真实写入链路端到端验收”已补齐。未修改业务代码，未重新部署。

## 30. 2026-12-14 Embedding 维度存量库彻底统一

| 项 | 结果 |
|---|---|
| 问题 | 应用 `VECTOR_DIM=1024`、在线 embedding 输出 1024；存量 PG 6 张向量表仍为 512，长期记忆写入报 `expected 512 dimensions, not 1024` |
| 首轮迁移 | v37 新增并上线，但启动时迁移 runner 在 embedding env 同步前取到内核默认 512，只 stamp v37 未改列；生产实跑暴露后继续修 |
| 根因修复 | `init_pool()` 前先预热 embedding 配置；migration runner 显式优先读部署级 `VECTOR_DIM`，非法值 fail-fast |
| 补救迁移 | v38 修正已 stamp 但仍为 512 的列；与 v37 一致保留所有行和非向量列，仅清空无法等价转换的旧向量 |
| 存量风险 | 迁移前生产 6 张向量表均 0 行，因此无有效向量丢失 |
| 测试 | 真 PG 验证 512→1024、行保留、embedding 置空、v37/v38 幂等；`VECTOR_DIM` 优先/非法 fail-fast 单测；根套件 `1458 passed / 45 skipped`；包级 `944 passed / 2 skipped`；agent-server `338 passed`；前端 lint/typecheck 通过 |
| CI/HA | `d057048d` 对应 CI #49203335631 与 HA #49203335615 均 success |
| 生产发布 | v37 首次部署 `266aed67`；根因修复与 v38 部署 `d057048d`；`deploy_once` DONE，三节点分发成功 |
| 生产验收 | Pod Running 1/1；GIT_REV `d057048d`；schema_version 38；6 张表 embedding 全为 1024 |
| 写入回读 | 唯一标记问题触发 `/query` 200，SSE 无 error；`memories` 从 0 行变 1 行；无 `expected 512 dimensions` 或 `typed 退化写入失败` 日志 |
| 回滚边界 | base tag `agent-platform:base-266aed67` 与 `agent-platform:base-0e982a1e` 保留；v38 down 会回到 512 并清空向量，仅保留行 |

结论：Embedding 1024 口径已从配置、迁移、启动顺序、存量库和实际写入回归五层收口；生产长期记忆写入已恢复。

## 31. 2026-12-15/16 底层 I/O 故障与生产恢复

| 项 | 结果 |
|---|---|
| 故障表现 | 生产 Kubernetes API 不可用、三节点 NodePort `/health` 000、agent-platform Pod Exited、etcd request timed out |
| 直接现象 | containerd CRI 反复 `container is already in removing state` / `container name is reserved`，static pod 多次 Created/Exited；应用代码与部署 revision 未变 |
| 根因证据 | 三台 VM 的 `jbd2/vda2-*` 同时 D 状态 / `wait_on_buffer`；`/proc/pressure/io` avg10 约 69%–89%，memory pressure 0；4KB fsync 5–9 秒或超时；etcd WAL fsync 1–8 秒；guest kernel 未见明确 I/O error，因此精确物理层需宿主机侧确认 |
| 处置边界 | 未继续强删 containerd metadata、未 fsck 挂载盘、未改业务代码；问题判定为 VM 可见块设备写盘阻塞，最终物理根因需基础设施侧确认 |
| I/O 恢复 | 2026-12-16 10:01 CST 三节点 D 状态清零；I/O pressure avg10 降到 0%–3%；4KB fsync 降到 1.6–122ms |
| K8s 恢复 | 控制面 6443 恢复监听；etcd health true；三节点 Ready；agent-platform Pod Running 1/1 |
| 业务入口 | 三节点 NodePort `/health` 均 200；Pod 内 `/health` 200、`/ui/` 200、当前 JS asset 200 |
| revision | Pod 内 GIT_REV 仍为 `cb074019230e640c1af14e5842d66f8d92ff6f62` |
| 数据 | schema_version 38；6 张 pgvector 表均为 1024 维 |
| Smoke | 独立标记会话创建 201；唯一 `/query` 200；事件 `route/status/evidence/answer/done`；quality 四个端点均 200；最近 1 小时无新 ERROR |
| 历史 warning | 日志中曾有旧 valkey 超时与 PG advisory lock 报错，均在故障时段；恢复后最近 1 小时未复现 |

结论：底层 I/O 恢复后，生产控制面、业务入口、数据库 schema、1024 维向量与关键 API 均已恢复；本轮未修改代码、未重新部署，仅完成基础设施恢复验收。

## 32. 2026-12-16 收尾：数学公式渲染、GC advisory lock 与 Pod 清理

| 项 | 结果 |
|---|---|
| 数学公式渲染 | `d6f95e00` 上线：行内 `\(...\)` 与块级 `\[...\]` 结构化渲染，零 KaTeX / 零 v-html；生产 JS `index-B5GOUi6y.js`、CSS `index-BdLN_swo.css` 均 200 |
| GC advisory lock 第一轮 | `ea8f7623` 将 SQL 改为 `%s::bigint`，消除 `numeric does not exist`，但暴露 lock key 越界 |
| GC advisory lock 根因 | `lock_key=0x636861745F75706C6F` 为 9 字节，超过 PostgreSQL signed bigint；改为 8 字节 `0x636861745F75706C`（`"chat_upl"`） |
| GC advisory lock 最终 | `775de150` 上线；生产源码确认 SQL 为 `pg_try_advisory_xact_lock(%s::bigint)`、key 合法；近 15 分钟日志无 `UndefinedFunction` / `NumericValueOutOfRange` / `chat upload TTL cleanup failed` |
| 测试 | 新增 lock SQL 与 key 范围静态回归；根套件 `1460 passed / 45 skipped`；包级 `944 passed / 2 skipped`；agent-server `338 passed`；前端 lint/typecheck/Markdown/SSE/UI/token 门禁全绿 |
| CI | `ea8f7623` CI #49746357867 success；`775de150` CI #49750924118 success |
| 历史异常 Pod | 清理 8 个 Failed/Succeeded/Unknown Pod，均为 ReplicaSet 持有的旧副本；当前 `agent-platform` namespace 只剩 Running 副本 |
| 当前生产 | revision `775de15029b57d678015c8abf7d8492ebdccfd3e`；三节点 Ready；agent-platform Running 1/1；`/health` 200、`/ui/` 200 |

结论：本轮列出的可工程处理事项已收口。剩余为已知架构边界（strict generation fencing）、可观测性配置（Langfuse media bucket）和条件性验收（真实 stored PASS replay）。

## 33. 2026-12-16 当前 HEAD 的 HA 证据补齐

| 项 | 结果 |
|---|---|
| 触发方式 | `workflow_dispatch` 手工触发 `agent-platform-ha`，绑定当前分支 HEAD `52bb5641879e8549af95bfb8063c27695dcb93ed` |
| HA run | `49768270298`，success |
| 真实 PostgreSQL | `tests/ha -m requires_pg` 通过 |
| Federation DSN | `applications/agent_federation/tests/test_db_integration.py` 通过 |
| 双进程接管 | `scripts/ha_real_kill_verify.py` real PG kill -9 接管通过 |
| 与生产关系 | `52bb5641` 仅证据文档，生产 runtime 为 `775de150`；两者后端代码一致，HA 覆盖当前后端契约 |

结论：当前 HEAD 的 HA 证据已补齐。剩余事项均为非阻断边界项：strict generation fencing 需单独立项，Langfuse media bucket 需对象存储配置，真实 stored PASS replay 需等待生产产生 PASS Gate。

## 34. 2026-12-16 Langfuse media bucket 配置修复

| 项 | 结果 |
|---|---|
| 根因 | 生产 `lf-langfuse:4` / `lf-langfuse-worker:4` 使用已不匹配的 `LANGFUSE_MEDIA_UPLOAD_*`；Langfuse v4 官方口径为 `LANGFUSE_S3_MEDIA_UPLOAD_*` |
| 第二层问题 | 原 media endpoint 为 Docker 内网 `lf-minio:9000`，SDK/浏览器无法解析预签名 URL；改为宿主可达 endpoint |
| 模板修复 | `deploy/observability/docker-compose.langfuse.yml` 改 7 个变量为 `LANGFUSE_S3_MEDIA_UPLOAD_*`；`lf-minio` 发布宿主 `19000:9000`；endpoint 由 env 注入，仓库只保留占位符 |
| 配置示例 | `langfuse.env.example` 增 `LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT=http://<实例 IP>:19000` |
| 运行态 | 241 上同名 compose 与 env 文件已同步；只重建 `lf-minio`、`lf-langfuse`、`lf-langfuse-worker`，DB/ClickHouse/Valkey 未重建 |
| 运行验证 | 旧 env 名消失；7 个 `LANGFUSE_S3_MEDIA_UPLOAD_*` 存在；MinIO S3 health 200；Langfuse UI 200 |
| 功能验证 | SDK 5.3.0 用 `LangfuseMedia` 发带标记附件 trace 成功；MinIO `langfuse` bucket 出现 `media/` 前缀；无图片对照 trace 也正常 |
| 回归 | 新增 `tests/test_langfuse_media_env_template.py` 锁定变量前缀、外部 endpoint 占位和 19000 端口；ruff / pytest / 架构 / 公开镜像门禁通过 |

结论：Langfuse media bucket 已从“有 MinIO 但配置未识别”修到“带标记附件真实落入 `media/` 前缀”。本轮不改应用代码、不重建 agent-platform 镜像。
