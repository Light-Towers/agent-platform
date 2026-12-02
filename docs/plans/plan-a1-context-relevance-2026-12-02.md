# A1 改写偏移根治（2026-12-02）

> 状态：Approved（用户「继续完成后面的根治性任务」）｜承接 `docs/operations/evidence/2026-12-02-intent-rewrite-quality/readings.md`
> **更正**：上一轮 A1 证据把偏移归因为"改写致路由偏移"——本轮读码 + 证据发现**归因不成立**，见 §1。本方案只根治改写层可证部分，路由层不硬短路。

## 0. 目标
消除改写层向 `decide_route` 注入"原文 + 历史之外"信息的可能；不破 `decide_route` eval 基线；不改共享契约；opt-in 退化安全。

## 1. 事实（已读代码/生产证据，非推测）
- `applications/agent_server/planners/deterministic.py`：`route_query = ctx.rewritten_query or question`；`guard_input` 再脱敏；`decide_route(llm, route_query)`。
- `applications/agent_server/agent/router.py:decide_route`：LLM `RouteDecision` + 关键词启发式兜底；**route 不读 intent**。
- `applications/agent_server/agent/intent_bridge.py`：`_INTENT_TO_CAPABILITY`/`map_intent_to_capability` 存在但**未启用短路**；**仅 chitchat→direct L1 短路**；明确"`decide_route` 是 eval 门禁基线，必须保持"。intent 在 `query_router._compute_intent_rewrite` 里**只算 `intent_str`、不参与 route**。
- `applications/agent_server/api/query_router.py:_compute_intent_rewrite`：intent 用 `_raw_query`；rewrite 用 `_raw_query` + `_early_messages`（checkpointer 历史）；`if not context passthrough`。
- `applications/agent_server/intent_rewrite.py`：`_REWRITE_SYSTEM` 已含边界；`_is_over_rewrite`=**长度>2x+4 OR 新增能力词**；**无 novelty/relevance 检查**。
- **repo 自记录真值**（`docs/plans/plan-quality-followups-2026-12-02` / 本轮 evidence）：单轮无历史 `那它上个月呢` **intent=direct 但 route=sql 偏移** ⇒ route=sql **不必由改写引起**。
- 生产复测：`那它上个月呢` rewrite_changed=true rewrite_len=16（**6字**原文，阈值16 不触发）route=sql→search；intent=text_to_sql。
- `rewrite_len`=`len(plan.rewritten_query)`，不是改写字数差。

**纠正我上一轮结论**：A1 不是"改写致 route 偏移"；而是 rewrite 层"有历史就改写+可注入"**放大**偏移，而 route=sql 在不改写时也存在（独立路由层 + eval 保护）。

## 2. 根治范围
### 层 A（本次实施，可证 + 可单测，不碰路由）
改写层根因：**rewritten 不得包含原文 + 历史之外的"事实性新增"**。在 `intent_rewrite.py`：
- `_no_unsupported_addition(original, rewritten, history_text)`：rewritten 中出现的**数字/数值**必须在 original∪history 中出现，否则 passthrough；（数字最常见的幻觉事实，且不需 NER）。
- 保留 `_is_over_rewrite`（长度 + 能力词）。
- **只加减法保护，不改调用门槛**：仍按 `if not context passthrough`；不加“无指代不调用”短路（纯省略句如“上个月呢”无标记，加 gate 会回归）。
- 仍 `if not context passthrough`；任何异常 passthrough；不改 `_REWRITE_SYSTEM` 已有边界；**不动 `route_query`/`decide_route`/intent 接线**。
**prod A/B 只读证据（2026-12-02，真 LLM，非改代码）**：构造 ChatOpenAI（LLM_BASE_URL/LLM_API_KEY/LLM_MODEL）→
  - `heuristic_route("那它上个月呢")` = **direct**（纯关键词兜底本会判 direct）；
  - `decide_route(llm, "那它上个月呢")` = **sql**，reason `"上个月"承接上文对象，属于按时间范围统计业务数据的追问，需查数据库`（且 `decide_route` 未收到历史却自动假设承接上文）；
  - `decide_route(llm, "统计订单表上个月的数量")` = sql。
  ⇒ route=sql 由**路由层自身**产生，**与改写层无关**；改写层根治（层 A）不改变此结论；纯启发式为 direct 说明只有 LLM 路由层导致 sql。
### 层 B（本次**不**实施，登记 + 留检查）
route=sql on 不可绑定指代：独立路由层 + eval 基线。**不**用 intent 硬短路。需要先 prod **A/B**（`rewrite_enabled` on/off 同问题比 route + 捕获真实 rewritten 文本）再定；本轮无法在裸 exec 取真 LLM 做 A/B。

## 3. 不做（边界）
不改 `decide_route`/`router_system.prompt`；不启用 L1 粗分路由；不把 intent→route；不改 eval；不改共享契约；不改 `_status_payload` 隐私（不发全文）；不改缓存口径。

## 4. 验收
- 单测：`_no_unsupported_addition`（新增数字 passthrough；原文/历史已含不触发；无数字不触发）；`_has_anaphora`；**"那它上个月呢"无相关历史→不调用 LLM、passthrough**；既有 `_is_over_rewrite` 不回归。
- 受影响测试 `applications/agent_server/tests` + 相关 `tests/` 子集 + ruff 绿。
- **不宣称 route=sql 根治**：只宣称改写层不再注入不支持信息；层 B 登记。
