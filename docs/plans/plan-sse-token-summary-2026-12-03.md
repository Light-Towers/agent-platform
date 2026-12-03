# A2.1：请求内 SSE 精确 token 汇总（2026-12-03）

> 状态：Approved（用户 2026-12-03 选择 A2.1）｜推翻此前「维持现状不做」的旧决定
> 硬约束：**不新增事件类型**、**不改 `status` 帧形状**（`tests/test_status_event.py` 断言 set）、**不改共享 Schema**、不动 eval/路由/改写逻辑。

## 0. 现状与缺口（已读码）
- `PlannerRuntime._on_llm_usage` 经 contextvar 取当前 `ExecutionContext`，**仅 `execution()` 边界内**计入 → 早段意图/改写 LLM 调用在边界外，被静默丢弃（旧「跟进」根因）。
- `DeterministicPlanner._status_payload` = `{"tokens_used": ctx.tokens_used, "steps": ...}`，在 `_compose` **之后** yield（`deterministic.py:312`）→ 该帧 `tokens_used` 是**主执行最终 token**（含合成 LLM）。
- `done` 帧现为 `{"type":"done","thread_id":...,"answer":...}`，无 token 汇总。
- 早段调用链：`classify_intent` → 低置信 `l2_judge` → `client.ainvoke`；`rewrite_query_for_query` → `model.ainvoke`。**只需 `ainvoke`**。
- LLM 响应带 `usage_metadata`（或 `response_metadata.usage`），可从返回值直接读取，**无需改内核/注册回调**。

## 1. 方案（app 层单点）
`applications/agent_server/api/query_router.py`：
1. 请求级累加器 `request_usage = {"pre": 0, "main": 0}`，在 handler 入口定义。
2. `_record_response_usage(resp, sink)`：`usage_metadata` → `response_metadata.usage`；取 `total_tokens` 或 `input_tokens+output_tokens`；累加 sink["pre"]。异常/无 usage 静默为 0（计量不能阻断主链路）。
3. `_UsageRecordingModel` 模型代理：`ainvoke` 委托真模型、记录 usage；`__getattr__` 透传其它属性。`_compute_intent_rewrite` 里把 `planner_runtime.llm` 包一层传给 `classify_intent` 与 `rewrite_query_for_query`（**只改调用点，不改这两个函数签名/实现**）。
4. 流式循环里 `event.type == "status"` 时把 `payload["tokens_used"]` 写 `request_usage["main"]`（最终 status 覆盖前值）。
5. 所有 `done` 帧加 `"tokens_used": request_usage["pre"] + request_usage["main"]`（字段追加，旧消费者只认 `answer`/`thread_id`，向后兼容；不新增 type）。

## 2. 不做什么
不改 `status` payload；不改 `execution()`/contextvar；不改 `agent_core.intent` / `intent_rewrite`；不改 `decide_route`/eval/共享 Schema；不引入新 SSE 事件。

## 3. 验收
- 单测：代理从 fake response 的 `usage_metadata` 累加；无 usage/异常不抛；`_record_response_usage` 口径（total 优先、input+output 兜底）。
- 集成：`/query` 成功路径 `done.tokens_used` == 早段 usage + 主执行 status.tokens_used；既有 SSE 帧顺序/形状测试不回归。
- **完整端到端**：10 session + ruff + P1-P19 + check_docker_layers + check_doc_sync + eval 15/15 全 RC=0。
- 生产：重建 agent-platform + rollout + 带鉴权 `/query` 读 `done.tokens_used` 核对（不 push）。
## 4. 生产端到端取证（2026-12-03，agent-platform `ded8cc0b00dad`, imageID sha256:ded8cc0b00dad…, 不 push）
241 `build_with_io_guard.sh` RC=0 → 三节点 `agent-platform:dev ded8cc0b00dad` → `kubectl rollout restart deploy/agent-platform`（Pod `5df7994d96-r6zbq`）：
- `/health` 200；带鉴权 `/query` `session_id=a21-verify` `统计各地区的订单数量`：**HTTP 200**；
- **`done.tokens_used=1164`**；同请求 `status.tokens_used=509`（主执行）；**done.total = 早段(655) + 主执行(509)**；
- `done` 帧数=1；无新事件类型；`status` 形状未变。（本例 SQL 取数失败但 done/token 仍计量，不影响本功能。）
