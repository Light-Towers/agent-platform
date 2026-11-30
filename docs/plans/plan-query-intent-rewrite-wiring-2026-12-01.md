# 层次 2：默认 `/query` 链路接线意图识别与改写（2026-12-01）

> 状态：Delivered（本地代码 + 单测完成；生产灰度/eval 待内网恢复）
> 原则：P2 配置与代码分离、P3 单一实现、P4 边界先行
> 关联：`plan-intent-rewrite-unified-management-2026-11-30.md`（层次1）、`plan-unify-embedding-api-1024-2026-11-30.md`

## 0. 根因（实取）

层次 1 已把意图识别收口内核、改写统一协议，但**默认 `/query` 链路一步没走**：
- `query_router.py:210-216`（读）/`:424-431`（写）缓存键恒 `intent=""`、`rewritten_query=req.query`（原文）
- `deterministic.py:132-148` 只用 `is_chitchat` 做 L1 闲聊短路，不调 `classify_intent`
- 多轮历史在 `query_router.py:350`（plan 之前但缓存之后）才从 checkpointer 拉进 PlannerContext

⇒ 默认问答没有完整意图标签、没有改写、没有多轮指代消解。

## 1. 关键设计约束（决定接线位置）

**缓存读在 `plan()` 之前**（`query_router.py:210` vs `:363`），`q_embedding` 打在**原始 query**（`:201`）。
若只在 `plan()` 内算改写、缓存键仍用原文 → **读写不对称会语义错配**（联邦 `main_agent.py:469-471` 是改写后替换再查缓存的先例）。

⇒ 采纳**完整接法**：在 handler 早段（缓存读之前）算意图 + 改写，改写结果透传进缓存键、embedding、PlannerContext、plan。

## 2. 实施（全 opt-in，默认关，关时逐字保持现状）

### 刀 1：配置（agent_server/config.py:165-173 附近）
`intent_enabled: bool = False`、`rewrite_enabled: bool = False`（env `INTENT_ENABLED`/`REWRITE_ENABLED`，
与联邦同名同默认）。

### 刀 2：handler 早段计算（query_router.py，缓存读 :210 之前）
- **历史上提**：把 `_stream()` 内的 `read_thread_messages`（`:350`）/ `read_thread_snapshot`（`:333`）上提到
  handler，先供改写用，再原样传 PlannerContext（避免二次读盘）。
- `if settings.intent_enabled`：`intent_result = await classify_intent(req.query, model=planner_runtime.llm)`
  —— **必须显式传 model**（内核 `llm_judge.py:55-65` 无 client 会落 `get_llm_client()`，agent_server 未注册
  provider 抛 ValueError，见 `registry.py:136`）；取 `intent_str = intent_result.primary.value`。
  **降级**：若 `intent_result.embedding_real=false`（mock 语义无效）→ intent 分量留空，不进缓存键。
- `if settings.rewrite_enabled` 且有历史：新增 `applications/agent_server/intent_rewrite.py`（app 侧单一实现，
  不跨包 import 联邦），用 `build_chat_model()` + standalone prompt（指代消解，参考联邦 `prompt/rewrite.yaml:1-7`
  和 KS `rewritten_query_and_itemnames.prompt`）产出内核 `RewriteResult`；历史文本用
  `deterministic._message_content`（`:57-63`）格式化。**失败/无历史** → `passthrough(req.query)`（`rewrite.py:55-57`）。
  **守卫**：guard 已脱敏的 question 才喂改写（在 guard 之后算；若 guard 在 planner 内，则这里用 req.query
  原文——需在 handler 早段也跑一次 guard 或接受小风险；实现时取"handler 早段 guard 一次"）。
- **缓存键一致**：`:212-213`/`:426-427` 的 `intent=""`/`rewritten_query=req.query` 换成
  `intent=intent_str`、`rewritten_query=rewrite_result.rewritten_query`；embedding（`:201`）改用
  `rewrite_result.rewritten_query` 以与 L2 语义一致，保持"单次 embed 读写共用"不变量
  （`test_query_cache_degradation.py:98-115` 锁定）。

### 刀 3：协议透传（内核 protocol.py）
- `PlannerContext`（`:147-182`）加 `intent: str = ""`、`rewritten_query: str = ""`（带默认，旧用例零影响）；
- `Plan`（`:120-144`）同样加两字段；handler 在 `:344-355` 构造 ctx 时填入。
- **不改共享 QueryRequest/QueryResponse 契约**（QueryResponse.intent 已有）。

### 刀 4：plan() 内消费（deterministic.py:83-168）
- 插在 **L1 短路之后（:148）、decide_route 之前（:150）**——`is_chitchat` 短路与 eval 基线
  完全不变（`test_planner_protocol.py:110-115,281-296`）。
- `question_for_route = ctx.rewritten_query or question`；用其调 `decide_route`（`:151`）并写入 `sub_query`（`:156`）；
  `question` 保留原文供 `_compose`（`:177,399`）与历史写回（`query_router.py:440`）。
  `_run_capability` 的 `plan.sub_query or question`（`:345`）自然拿到改写结果，rag/sql 检索生效。
- re-plan（`:222-232`）构造的 ctx 不带新字段 → passthrough，安全降级。

### 刀 5：事件与观测
- **不新增 StreamEventType**（避免改前端 events.ts/图例/handler/门禁）：`execute()` 开头
  route 事件之后 yield `StreamEvent(type="status", payload={"intent": {...}, "rewrite": {...}})`，
  `serialize_stream_event:817-818` 原样透传。
- `QueryResponse.intent` 填 `intent_str`（已有字段，零契约变更）。

### 刀 6：单测
- `tests/planner/test_planner_protocol.py`（照 `:118-133` 范式）：开关关=行为不变；开=classify_intent/
  rewrite 被调用、`sub_query==rewritten`、route 不变；异常降级；golden `:281-296` 仍绿。
- `tests/api/test_query_cache_degradation.py`（照 `:118-129`）：断言 `get_calls[0].intent/rewritten_query`
  与 `set_calls[0]` 一致；保留"单次 embed"性质（`:98-115`）。
- 内核形状复用 `test_rewrite_contract.py`、桥接复用 `test_intent_bridge.py`。零网络。

### 刀 7：验收
- 单测全过 + ruff 绿 + doc-sync + 前端门禁不变（无事件字典变更）。
- **未覆盖（内网不通）**：生产灰度验证、golden eval 真跑（行为变更必须 eval 后才默认开）、
  `classify_intent` 真 LLM 路径（单测用 fake）。

## 3. 影响面与边界
- 默认关，不影响现有 eval 基线；开后才改行为。
- 不新增事件类型、不改共享契约；缓存键改动与功能接线同批（避免读写不对称）。
- 联邦/KS 算法不复制：app 侧 `intent_rewrite.py` 是单一实现，复用内核门面。
- re-plan / 异常 / mock 语义 → 逐级 passthrough 降级，不阻断主链路。

## 4. 实施记录与验收（2026-12-01）

### 已完成（全 opt-in 默认关）
- config.py 加 `intent_enabled`/`rewrite_enabled`（默认 false，env `INTENT_*`/`REWRITE_*`）。
- 内核 protocol.py：PlannerContext + Plan 加 `intent`/`rewritten_query`（带默认，旧调用方零影响）。
- 新 `applications/agent_server/intent_rewrite.py`：app 侧单一实现，`rewrite_query_for_query(query, messages, model)`
  → 内核 RewriteResult；无历史/无 LLM/异常 → passthrough（零网络、零跨包 import）。
- query_router.py handler 早段（缓存读前）算意图/改写：
  `classify_intent(req.query, model=planner_runtime.llm)`（显式传 model 避开无凭据 ValueError；
  `embedding_real=false` 时 intent 留空），改写需历史时单独读 checkpointer（仅 rewrite_enabled 时）；
  缓存读/写的 `intent=""`/`rewritten_query=req.query` 换成 `intent_str`/`_cache_query`（改写后文本），
  embedding 也打在改写文本上（保持单次 embed 读写共用）；PlannerContext 填入两字段。
- deterministic.py：L1 短路后用 `ctx.rewritten_query or question` 调 decide_route 并进 sub_query；
  question 保留原文（_compose/历史写回）；execute 开头发 `status` 事件带 intent/rewrite（零前端门禁变更）。

### 读数（rev=本机 commit，内网不通未部署）
- 单测全过：`tests/planner/test_planner_protocol.py` 20 passed（含 golden 基线 + 2 新增层次2用例）、
  `tests/api/test_query_cache_degradation.py` 5 passed（含默认关缓存键零回归）、
  `tests/test_intent_rewrite.py` 4 passed、`test_rewrite_contract.py` 4 passed；ruff 全改文件通过；doc-sync 绿。
- 默认关时逐字零回归（golden 基线、缓存键原样均已验）。

### 未覆盖 / 待环境（内网不通）
- 生产灰度验证（INTENT_ENABLED/REWRITE_ENABLED 开启后真 LLM 路径）；
- golden eval 真跑（行为变更必须 eval 门禁后才建议默认开）；
- 事件 status 帧的前端可视（未改前端，status 已既有类型）。

## 5. 回滚
- `INTENT_ENABLED=false` + `REWRITE_ENABLED=false` 一键关；代码保留，行为逐字回到修复前。
