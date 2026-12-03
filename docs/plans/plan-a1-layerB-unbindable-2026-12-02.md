# A1 层 B 根治：不可绑定指代不送 LLM 路由（2026-12-02）

> 状态：Approved（用户「从治本角度去做处理」）｜承接 `docs/plans/plan-a1-context-relevance-2026-12-02.md` 层 B
> **prod 硬证据**（真 LLM，只读）：`heuristic_route("那它上个月呢")`=direct；`decide_route(llm,"那它上个月呢")`=**sql**（reason 自动假设"承接上文对象"，却无历史）；`decide_route(llm,"统计订单表上个月的数量")`=sql。

## 1. 精确根因
`deterministic.plan`：`route_query = ctx.rewritten_query or question` → `decide_route(llm, route_query)`。
改写层（层 A 已修）能把有绑定的指代改写成自洽问题；**无可绑定祖先时改写 passthrough**，原始"纯指代追问"
（如 `那它上个月呢`）仍喂给 **LLM 路由层**，而 LLM 路由层**臆测其为"承接上文的时间统计追问"→ sql**。
**route=sql 不源于改写注入，源于路由层对"不可绑定指代"的过度推断。** intent=direct 不驱动 route（eval 保护）。

## 2. 根治（保守、纯增量、eval-安全）
位置 `applications/agent_server/planners/deterministic.py` `plan`：
计算 `route_query` 后，**先**判 `_is_unbindable_followup(route_query, ctx)`；命中则
**跳过 `decide_route`，route=`direct`**（即请求澄清，不臆测 sql）；未命中原样走 `decide_route`。**不改 `_plan_from_ctx`/`apply_kb_scope`/其他路由**。

`_is_unbindable_followup(q, ctx)` **全部满足**才命中（极窄）：
1. `q.strip()` 非空且长度 ≤12；
2. 含指代/省略标记 `_ANAPHORA`（它/他/她/他们/它们/那个/这个/这些/那些/那它/上面/刚才/之前/前者/后者/上述/其）；
3. **无任何动作/能力词** `_ACTION_HINT`（统计/查询/多少/列出/执行/代码/解释/介绍/什么是/怎么/如何/为什么/知识库/文档/新闻/最新/今天/本周/上周/翻译/写/画/生成/对比/排序…）；
4. **改写未产出自洽问题**：`not ctx.rewritten_query or ctx.rewritten_query == ctx.question or q == ctx.question`；
5. **去除指代 + 时间 + 语气/助词后无任何剩余内容词**（residual 为空）。

`那它上个月呢`：含它/那 ✓ 无动作 ✓ 改写未解 ✓ 去指代/上个月/呢后空 ✓ → direct。
`它是什么`：含"什么是/是什么"… `是什么` 含 `什么`… `_ACTION_HINT` 含 `什么是`；`是什么` 反向…保守起见 `什么` 不入动作词，但若改写未解且无历史，本就不可答→direct；**有历史时改写层先解**，route_query 已自洽不含指代→不触发。自洽问题无指代→不触发。

## 3. 不破 eval / 基线（硬约束）
- **不动 `heuristic_route`**（eval 纯启发式基线不受影响）；
- **不动 `router_system.prompt`**；不启用 intent→route；不改 `_INTENT_TO_CAPABILITY`；
- 仅 `decide_route` 调用前加一个**纯函数短路**；自洽/含动作词/含内容词/改写已解的一律不触发；
- 验收跑 **`eval/run_eval.py`（eval 15/15）+ `tests/governance` + `tests/planner` + `tests/test_intent_rewrite` + 全 10-session** 必须全绿。

## 4. 反证（必须有）
- 命中：`那它上个月呢`→direct；`那个呢`→direct；`它呢`→direct（raw，改写未解）。
- **不命中**：`统计订单表上个月的数量`（无指代）；`它是什么` 当 `rewritten_query` 已解为 `X是什么`；`那它上个月的订单数量`（含动作+对象）；`那它上个月呢` 当 `rewritten_query` 已解 `统计X上个月数量`；自洽 `今天天气如何`；含对象 `这个文档怎么用`。

## 5. 回滚
删 `_is_unbindable_followup` + 调用（单点）。
## 6. 生产端到端取证（2026-12-03，部署 `8f093f69`，imageID `sha256:b1bb12517f3f4…`，不 push）
241 `build_with_io_guard.sh` RC=0 → 三节点 `agent-platform:dev b1bb12517f3f4` → `kubectl rollout restart deploy/agent-platform`（Pod `78d8dd564c-qsh4n`）：
- `/health` 200；`intent_enabled=true rewrite_enabled=true`；
- 带鉴权 `/query` `session_id=layerB-verify-1` `那它上个月呢`：**HTTP 200**；
  **route=`direct` reason=`不可绑定指代/缺对象的追问，缺上下文，请求澄清`**（不进 sql/search）；
  `rewrite_changed=false rewrite_len=6`（**层 A：未注入幻觉改写**）；intent=text_to_sql（不驱动 route）。
- 构建期：上一轮 `pip mirrors.aliyun.com Read timed out` 一次性网络失败，**重试后 RC=0**（非代码）。
