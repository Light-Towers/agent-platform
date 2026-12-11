# 任务级可观测性后续追踪（2026-12-11）

> 来源：commit `54a5116c`（feat(observability): 任务级可观测性持久化与历史回放）交付后的
> 外部代码审查。审查提出的 5 项已随批修复（`54a5116c` 后续提交），其余定性为已知取舍或
> 债务，逐条记录于此。复审触发条件：① 文本配对出现真实错配反馈（回放串到别的任务）；
> ② task_events 表体量影响 DB（届时先上 retention 再议回放策略）；③ /history 接口
> 出现携带任务元数据的改造机会（届时切 ID 配对）。

## 一、已随批修复（本轮）

| # | 问题 | 处置 |
|---|---|---|
| 1 | `_MATRIX` 缺 `observability.view` 行 ⇒ `test_features_enum_matches_matrix` 红 | 补矩阵行（仅 admin）；`packages/agent-runtime/tests` 纳入本功能验证面（交付时漏跑） |
| 2 | `loadSessions()` 首载分支缺 `loadTasks()` ⇒ 刷新页面后历史「查看过程」入口消失 | 首载分支补 `await loadTasks()`；已有选中态分支也补幂等刷新 |
| 3 | 读侧四个函数吞异常返回空数据 ⇒ DB 故障被显示成"任务不存在/没有留存" | 读侧 fail-closed：异常冒泡 + 端点层统一转 `503 TASK_OBSERVABILITY_UNAVAILABLE`；写侧维持 best-effort |
| 4 | done 帧完整答案原文落 `task_events.payload`（重复存储 + 无 retention 膨胀） | `persist_frame` 落库前剔除 `answer` 键；回答正文归 /history；`task_runs.answer_preview` 截断留档 |
| 5 | `034 down.sql` 显式 DROP INDEX 为 no-op | 删除冗余行（034 尚未在任何环境应用，改文件安全） |

## 二、已知取舍（不是缺陷，但要有记录）

### 2.1 历史气泡 ↔ 任务按"问题文本前 200 字"配对

前端 `ChatStream.vue` 用 `m.content.slice(0,200) === task.question_preview` 把历史
assistant 气泡与任务绑定。**澄清**：两侧是同一 `req.query` 的两份产物（append_thread
写原文、begin_task 截断同源），不存在"空格/换行/Markdown 二次加工差异"——真正的
残余风险只有两个：

- 同文重复提问时按时间序消费配对（消息序 == 任务时间序，错位概率低但理论存在）；
- 老会话（能力上线前）无任务记录 → 无入口（安全行为，不编造）。

配对失败一律不显示按钮（宁可缺入口不错绑）。**终态方案**是 /history 消息携带
task_id/request_id（需动 checkpointer 消息元数据，契约变更），列入上述复审触发条件 ③。

### 2.2 前置闸门拒绝不落 task_runs（口径声明）

429 RATE_LIMITED / 409 CONCURRENCY_REJECTED / 503 SCHEDULER_SLOTS_EXHAUSTED /
BUDGET_EXCEEDED 等在返回 SSE 流**之前**拒绝的路径不建任务记录。口径：**任务 =
一次真正开始发流的 /query 调用**（有帧、有过程可回放）；前置闸门拒绝在 HTTP
响应层已明确报错，无过程可回放。与 status_store 只记进入执行生命周期请求的行为一致。
若产品要求"每次提问都有任务记录（含被拒）"，属需求变更，另开刀。

### 2.3 session.ts ↔ tasks.ts 循环 import

`tasks.ts` 的 401 处理调 `useSessionStore().handleSessionExpired()`，`session.ts`
又 import `tasks.ts`——与既有 `sessions.ts` / `auth.ts` 的形状**同构**（模块级单例 +
函数体延迟调用，ESM 循环在此模式下安全，typecheck/运行时/门禁均已验证）。解环
（401 回调注入）需要 sessions.ts/tasks.ts 三处同改，单独开刀，见复审触发条件：再次
出现因循环 import 的初始化问题即执行。

### 2.4 task_events 无 retention / TTL

观测表会随使用增长。当前规模（每轮 <20 帧、200 字内 preview）不构成近期压力，
retention 策略（按 started_at 清扫或表分区）列入上述复审触发条件 ②。done 帧
answer 剔除已消除最大膨胀源。

### 2.5 Feature Matrix 无活文档

权限矩阵唯一真相源是 `agent_runtime/authorization.py::_MATRIX` + 钉死它的
`test_features_enum_matches_matrix`（枚举↔矩阵漂移由测试拦）。仓库不存在独立的
Feature Matrix 活文档（grep 命中的全是 plan/spec 历史快照）。如未来需要对外
发布权限表，从 `_MATRIX` 生成，不手写第二份。

## 三、本轮修复验证

- `packages/agent-runtime/tests/test_authorization.py`：33 passed（枚举↔矩阵闭合）
- `applications/agent_server/tests/test_task_observability.py`：25 passed
  （新增：读异常冒泡、503 映射、done 帧 answer 剔除）
- 前端 6 项门禁复跑要求：`lint` / `typecheck` / `check:events` /
  `check:ui-consistency` / `check:tokens` / `verify:sse` 全绿后才可发布。
