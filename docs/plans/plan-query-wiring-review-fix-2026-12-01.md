# 层次2 接线 code review 修复（2026-12-01）

> 状态：Delivered（本地修复 + 单测完成；生产灰度/eval 待内网）｜触发：对 `014d0863`（层次2接线）的 code review
> 原则：P4 边界先行、P3 单一实现、用户视角（护栏不可旁路）
> 关联：`plan-query-intent-rewrite-wiring-2026-12-01.md`（原接线方案）

## 0. 已核实的问题（实取，非推断）

| # | 问题 | 证据 |
|---|---|---|
| P0-1 | 改写/意图早段绕过 guard，未脱敏文本进 LLM/embedding/缓存 | 早段 `query_router.py:88-109`；guard 在 `deterministic.py:87-102`；agent_server 无更早 guard 中间件 |
| P1-2 | L2 意图结果丢 `embedding_real`，低置信问题 intent 恒不进缓存键 | `llm_judge.py:83-88` 构造 IntentResult 不传该字段（默认 False）；handler `query_router.py:99` 因此清空 intent_str |
| P1-3 | 最多 2 LLM + 1 embedding 前置于所有准入/并发/预算闸门且不计量 | 早段 `:88-109`；闸门 cost `:159` / admission `:169` / coordinator `:202` 全在其后 |
| P2-4 | blocked/compaction/chitchat 短路的 Plan 不带 intent/rewritten_query | `deterministic.py:91-148` 三处 Plan 构造缺字段，但缓存写用改写文本 |
| P2-5 | 历史上提未复用（方案称避免二次读盘，实现读两次） | `query_router.py:103` 早读 + `:373` 再读 messages |
| P2-6 | 一个 try 包 classify+rewrite，`_resolve_client` 在 try 外致改写连带跳过 | `query_router.py:93-108`；`llm_judge.py:70` |
| P2-7 | status 事件下发改写全文（隐私出站面） | `deterministic.py:189-193` payload 含 rewritten_query 原文 |
| P2-8 | P19 白名单漏登记第四处改写实现 `intent_rewrite.py` | `lint_architecture.py:1749-1759` 白名单三处，符号正则不匹配新函数 |
| P3-9 | re-plan 丢字段、缺 handler flag-on E2E / golden eval | `deterministic.py:234-244` |
| P3-10 | nl2sql 自愈仅覆盖 `pool_size=0`（判据窄、无指标） | `pool_factory.py:135-170` |

## 1. 修复范围（本批）

**全部修复 P0-1 / P1-2 / P1-3 / P2-4~8**；P3-9 补 re-plan 字段 + 单测（golden eval 真跑留内网）；P3-10 登记为跟进（nl2sql 侧另案，不属本批接线）。

### 刀 1：P0-1 guard 上提（安全硬伤，最高优先）
- 在 handler 早段、**意图/改写计算之前**调 `guard_input(req.query)`：
  - `blocked` → 直接短路（复用现有 blocked Plan 的响应形状或 AppError），不进任何 LLM/embedding/缓存。
  - 用 `redacted_text` 作为意图/改写/embedding/缓存的输入（即 `_raw_query = redacted`，改写基于脱敏文本）。
- planner 内 guard 保留（纵深防御）；`deterministic.plan()` 的 `route_query = guard(ctx.rewritten_query or question)`——
  改写后文本再过一次 guard（防改写 LLM 引入注入）。
- 测试：PII 输入 + `rewrite_enabled=true` 时，断言改写 LLM/embedding 收到的文本不含原始 PII。

### 刀 2：P1-2 L2 真实性透传
- `llm_judge.py` L2 成功分支：`IntentResult(..., embedding_backend="l2_llm", embedding_real=True)`——
  L2 是真 LLM 判定，应视为真语义；handler 的 `if _intent.embedding_real` 即可正确放行。
- 测试：L1 低置信 + L2 成功 → intent 进缓存键。

### 刀 3：P1-3 闸门顺序 + 计量
- 把意图/改写早段从 `:88-109` **移到** cost/admission/coordinator 闸门之后（`:210` 之前、缓存读之前）。
  这样并发/预算先拦截，不付 LLM/embedding 成本。
- **cache hit 零额外 LLM**：先用原文做 L1 精确缓存探测（无 embedding、无意图/改写）；仅当 miss 才算意图/改写
  并做 L2 语义缓存探测。⇒ 命中缓存不付 LLM 成本（保留语义缓存省钱目的）。
  实现：`cache_backend.get` 分两次——第一次 `intent=""`/`rewritten_query=req.query`/`embedding=None`（L1），
  miss 后再算 `_cache_query` 并带 embedding 查第二次（L2）。注意"单次 embed 读写共用"不变量仍需保持。
- 计量：早段 LLM 的 usage 纳入请求级记录（`record_request_attributes` 增 `intent_wiring=true` 标志，
  精确 token 计量因 ctx 边界限制登记为跟进——与 cost governance 的集成属横切改动，另案）。
- 测试：cache hit 时额外 LLM 调用 = 0；闸门拒绝时早段 LLM 未被调用。

### 刀 4：P2-4 Plan 构造统一
- 抽 `_plan_from_ctx(ctx, **kw)`（deterministic.py），所有 Plan 构造（blocked/compaction/chitchat/decide_route）
  统一经它，自动带 intent/rewritten_query。消除三处遗漏。

### 刀 5：P2-5 历史上提复用
- 早段读 messages/snapshot 一次存局部，传给 PlannerContext；`:373` 不再二次读。
  仅 `rewrite_enabled` 时提前读（默认关零开销）。

### 刀 6：P2-6 拆分 try
- classify 与 rewrite 各自独立 try；`_resolve_client`（llm_judge.py:70）纳入 try；
  status payload 带降级标志（`intent_degraded` / `rewrite_degraded`）。

### 刀 7：P2-7 status 脱敏
- status payload 只发 `intent`（标签）+ `rewrite_changed`（bool）+ `rewrite_len`（int），**不发改写全文**。

### 刀 8：P2-8 P19 白名单登记
- `lint_architecture.py` 白名单加 `applications/agent_server/intent_rewrite.py`，符号正则加
  `rewrite_query_for_query`；注释同步（第四处改写实现，app 侧单一实现）。

### 刀 9：P3-9 re-plan 字段
- re-plan 构造 ctx 带 `ctx.intent`/`ctx.rewritten_query`（或从 plan 继承），status 连续。

## 1.5 实施记录（2026-12-01）

- **P0-1**：guard_input 上提到 handler 闸门后、意图/改写前；blocked 走 StreamingResponse 短路（release lease + cancel scheduler）；脱敏文本喂 LLM/embedding/缓存；planner 内改写文本再 guard（`route_query`）。
- **P1-2**：`llm_judge` L2 成功分支带 `embedding_backend="l2_llm"`/`embedding_real=True`。
- **P1-3**：早段移到 cost/admission/coordinator 闸门之后；缓存改两阶段——L1 原文探测（embedding=None）命中零额外 LLM，miss 才算意图/改写 + embed + L2；`record_request_attributes(intent_wiring_computed)` 观测标志（精确 token 计量受 ctx 边界限制，登记跟进）。
- **P2-4**：`_plan_from_ctx` 单一出口，4 处 Plan 构造统一透传 intent/rewritten_query。
- **P2-5**：历史上提一次（`_early_messages`），PlannerContext 复用，不再二次读。
- **P2-6**：classify/rewrite 独立 try；blocked 短路释放租约。
- **P2-7**：status 只发 `intent`/`rewrite_changed`/`rewrite_len`，不发改写全文。
- **P2-8**：P19 白名单加 `applications/agent_server/intent_rewrite.py` + 正则加 `rewrite_query_for_query`。
- **P3-9**：re-plan 的 ctx 继承 plan.intent/rewritten_query。

**读数**：pytest 48 passed（planner/cache/guard/rewrite/intent_l2/intent）；ruff 全改文件通过；
P19 门禁通过（含新白名单，注入违规咬住）；doc-sync 绿；既有 P8/P15 仍为 HEAD 既存红。

## 2. 影响面与边界
- 仍是 opt-in 默认关；关时逐字零回归（现有 57 passed 必须仍绿）。
- 缓存探测改为"L1 原文先行 → miss 再 L2 改写"，改变缓存命中语义需 golden eval 验证（内网）。
- 不改共享契约、不新增 SSE 事件类型、不引入依赖。

## 3. 验收
1. 现有 57 passed 全绿（默认关零回归）；新增用例全过。
2. ruff + doc-sync + P19 门禁（含新白名单）绿。
3. **未覆盖（内网）**：生产灰度、golden eval 真跑、精确 token 计量（跟进）。

## 4. 回滚
- flag 关即回原行为；本批是修复性改动，无数据迁移。
