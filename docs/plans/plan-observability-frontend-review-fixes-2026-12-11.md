# Plan：任务可观测性前端审核问题修复 — 2026-12-11

> 类型：Plan + 修复批次（先定义操作路径与回归锁，再编码）。
> 状态：**11 条代码修复 + 2 套回归锁已落地；全部门禁绿；宽屏折叠态已真浏览器截图确认**。
> 基准：审核范围 `1d09e4f9..00f65c08`，当前 HEAD `00f65c08`；前端改动 7 文件。
> 来源：前端代码审核 11 条，逐条以当前代码取证核对——10 条成立，`P1-6` 部分成立（文本匹配脆弱但 `ti` 递增消费机制已缓解同文重复）。
> 约束：`docs/principles/README.md`（P1 修类不修点、P4 边界先行、P5 取证先于动手）+ 门禁契约（check-tokens 断言 1/3/4/5、check-ui-consistency 合成反证、verify-sse 行为断言）。

## 0. 本批目标

修掉审核确认的交互状态问题，**并补可机械判定的回归锁**。这批 bug 全部是「门禁全绿但交互错」——现有门禁都是文本/契约断言，`verify-sse.mjs` 在 Node 里喂帧，不渲染组件、不模拟换账号/回放切换。不补锁，下一轮必复发。

## 1. 逐条修复方案

### P0-1 宽屏时间线不可见

- 根因：`Timeline.vue` 用 `v-show="expanded"`，回答完成后 `collapsed=true` → 整块隐藏；`base.css:226` 宽屏 `.tl-toggle{display:none}`，`:394` 仅 <768 显示。
- 修复：`.tl-toggle` 基础规则改为全宽度可见，删 `@media (max-width:767px)` 里重复的显示声明；删遗留的 `.timeline > .ev` / `.timeline.open > .ev` 逐行折叠规则（与 `v-show` 整块显隐是双机制）。
- 判据：宽屏完成后显示「已收敛；展开可看明细」摘要，且按钮文案为「展开事件」、点击可恢复。

### P0-2 跨账号实时快照残留

- 根因：`dropSession():421-433` 只清 `replay`；`conversations.ts:175-182` 只清列表与 `closeTaskReplay()`。`snap/ranOnce` 残留到新账号首屏（换账号后 `canChat=true` 直接渲染 `ChatView`，不是登录页）。
- 修复：`dropSession()` 调 `resetRound()`（清 `snap/ranOnce/promoted/replay`），并清 `question`（输入框残留同类）；`clearConversations()` 用 `resetRound()` 替换 `closeTaskReplay()`。
- 边界：不改 `resetRound()` 语义（切会话仍保留输入），只在「丢登录态」出口清输入。

### P0-3 证据片段无展开入口

- 根因：`EvidenceList.vue:97-102` 的 `.ev-collapsed` 是纯 `<p>`，无 handler；角标入口只在 `Answer.vue:78`，纯文本 / cache-hit 回答永远看不到片段。
- 修复：`answerLink.ts` 增 `expandEvidence()`（单一实现）；`EvidenceList.vue` 把该 `<p>` 改为 `<button type="button" class="ry-btn ry-btn--text ev-collapsed" @click="expandEvidence">`。

### P1-4 ask 入口清回放

- `session.ts ask()` 开头置 `replay.value = null`，流式期间 `display*` 回到本轮 `snap`，不再指向旧任务。

### P1-5 loadTasks 会话代次保护

- `conversations.ts loadTasks()` 捕获 `sessionId = currentId.value`，`await` 后校验 `currentId.value === sessionId` 才赋值；`catch` 分支同样校验后才清列表。

### P1-6 文本配对（部分成立，本批只做防御）

- 保留 `ChatStream.vue:46-54` 的 `ti` 递增消费；在注释写明「仅是回退配对，服务端未给消息级 request_id 时不做更聪明推断」。
- ID 绑定需要后端在 `/sessions/{id}/history` 消息里带 `request_id`（当前 `ChatHistoryItem` 无此字段），属跨包契约变更，**另立后续批次**，本批不擅自改后端契约。

### P1-7 300ms 定时器覆盖手动展开

- `Timeline.vue` 用 `collapseTimer` 持有定时器；手动展开 / 流重启时 `clearTimeout`；回调同时判 `!busy && !manualOpen`。

### P1-8 回放切换重置联动

- `ChatStream.vue openProcess()` 与 `ChatView.vue` 关闭回放 handler 调 `resetLink()`，切断旧高亮 / 旧强制展开。

### P1-9 回放失败头部空壳

- `session.ts` 失败分支把人话错误写进 `task.error`（`forbidden` → 无权限、`missing` → 任务不存在、`failed` → 用 `message`）；`ChatView.vue` 头部「提问：」行加 `v-if` 非空；`replayStatusLabel` 对空 `status` + 有 `error` 显示「加载失败」。

### P2-10 session.ts ↔ tasks.ts 循环依赖

- `tasks.ts:14` import `useSessionStore` 只为 401 掉态；改为可选 `onUnauthorized` 回调参数注入，`tasks.ts` 不再 import store。
- 调用点：`conversations.ts loadTasks()` 与 `session.ts openTaskReplay()` 各传 `handleSessionExpired`。行为不变，环打破。

### P2-11 过时注释

- `EvidenceList.vue:12-15` 与 `base.css:405-408` 两处「挂载两次」改为单点挂载（`ChatView.vue` 的 `<details>` 里一处）。

## 2. 回归锁（本批同批交付）

| 锁 | 载体 | 判据 |
|---|---|---|
| 交互状态机 | `verify-sse.mjs` 新增 §J | `dropSession` 清 snap/ranOnce/question；`ask` 清 replay；`openTaskReplay` 失败写 task.error；`answerLink.resetLink` 三态归零 |
| 结构不变量 | `check-ui-consistency.mjs` 新增三齿 | `.tl-toggle` 基础规则宽屏可见；`.ev-collapsed` 带 `@click`；`tasks.ts` 不 import session store；过时注释串不出现 |

每齿遵循 AGENTS.md 观测面规矩第 8 条：**真面参与判决 + 合成违规能咬**（自检失败即 `SELF_TEST_FAIL`）。

## 3. 不做范围

- 不改路由 / 能力码 / 服务端状态机。
- 不做 P1-6 的后端 history 契约变更（另立批次）。
- 不动上一轮未提交的侧栏折叠 / 配色改动（同工作区，互不覆盖）。

## 4. 验收

- `pnpm run check:tokens / check:events / check:ui-consistency / lint / typecheck / verify:sse / build` 全绿。
- 11 条问题逐条复现路径已封死；回归锁对合成违规能报红（自证）。
- 真浏览器渲染确认宽屏时间线折叠/展开两态（P5）。

## 5. 完成读数（HEAD `367f49c9` 工作区）

| 判据 | 读数 |
|---|---|
| `verify:sse` | 181 条断言 0 失败（新增 §J 九条状态迁移锁，含合成反证自证） |
| `check:ui-consistency` | 通过（新增 6 齿，每齿真面判决 + 合成违规能咬） |
| `check:tokens` / `check:events` / `lint` / `typecheck` / `build` | 全绿 |
| 真浏览器 | 1000px 宽屏折叠态「展开事件」按钮 + 摘要提示可见（`timeline-wide.png`） |
| 仍未做 | P1-6 的 ID 绑定（需后端 history 带 `request_id`，另立批次） |

改动文件（本批）：`Timeline.vue` / `session.ts` / `conversations.ts` / `EvidenceList.vue` / `ChatStream.vue` / `ChatView.vue` / `answerLink.ts` / `tasks.ts` / `base.css` / `verify-sse.mjs` / `check-ui-consistency.mjs` + 本方案文档。
