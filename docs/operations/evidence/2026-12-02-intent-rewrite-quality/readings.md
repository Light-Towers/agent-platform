# 2026-12-02 意图/改写真 LLM 质量观察 + token 计量口径

> 读数绑 Pod / rev，2026-12-02 实取。强度分档：**已验证（生产真 LLM 观察）**。
> 关联：`2026-12-02-intent-rewrite-default-on/readings.md`（默认开启部署）。

## 1. 真 LLM 意图质量（生产 5 问，绑 Pod `765f945987-vkb42`）

| 问题 | route | intent | rewrite_changed | 判断 |
|---|---|---|---|---|
| 统计各地区的订单数量 | sql | `text_to_sql` | true | ✓ 标签正确 |
| 知识库里关于 LangGraph 检查点的文档怎么说的 | rag | `rag_knowledge` | true | ✓ |
| 帮我写一首关于秋天的诗 | direct | `direct` | true | ✓ |
| 那它上个月呢 | sql | `direct` | true | ⚠ 单轮无历史，改写补时间词致路由 sql（质量边界，非 bug） |
| 帮我查一下本周发布的最新 LLM 新闻 | search | `web_search` | false（无历史 passthrough） | ✓ |

**结论**：5 问中 4 问意图标签正确；唯一偏差是**单轮无历史的指代追问**——无上下文下 intent 判 direct
合理，但改写 LLM 补了"上个月"致路由偏移到 sql。这是"无历史单轮追问"的固有质量边界，登记为调优项
（多轮带历史时改写有上下文，行为预期更准）。所有请求 HTTP 200、无异常。

## 2. token 计量口径（实取）

- 生产 SSE status 帧 `tokens_used=331` 来自 `ExecutionContext`（execute 阶段，`deterministic.py:302`）——
  **不含 handler 早段的意图/改写 LLM**。
- 早段 LLM 用 `planner_runtime.llm`（`FallbackChatModel`），其 `primary=ChatOpenAI` 构造期挂了
  `LangchainCallbackHandler`，`LANGFUSE_HOST/PUBLIC_KEY/SECRET_KEY` 均配齐 ⇒
  **早段意图/改写的 token 与 trace 已在 Langfuse 中**（观测面已覆盖，不是盲区）。
- 边界说明：`PlannerRuntime._on_llm_usage` 在 `execution()` 边界外因 `ctx=None` 丢弃 usage
  （`protocol.py:479-487`）——这是"请求内 SSE 帧汇总不含早段"的根因，属设计边界（防跨执行预算污染），
  非缺陷。要做请求内精确汇总需改 LLM 客户端装配（on_usage 临时替换，有并发串扰风险）⇒ 不属本批，登记跟进。

## 3. A1 调优后复测（2026-12-02，新镜像 `6e812e26f492e`）

prompt 边界 + 过度改写守卫上线后复测同样问题：
- "那它上个月呢"：route 从 `sql` → `search`（仍非 direct），rewrite_changed=true、rewrite_len=16；
  守卫未触发（16 字符未超 2倍+4、未引入能力关键词）。
- 另两问路由正确（sql/rag），但 rewrite_changed 有随机性（LLM 有时不改写）。

**诚实结论**：A1 降低了过度改写（长度/能力词膨胀会 passthrough，单测证实），但**未完全消除**
"有历史 + 指代追问"的路由偏移——根因是改写 LLM 把旧历史的实体/时间带入与当前无关的问题，
属"上下文相关性"深水区，需更精细判据，超出小改动范围。登记为后续调优项，不宣称已解决。

## 4. 结论

- 意图识别/改写默认开启后，生产真 LLM 路径**确实在跑且标签基本正确**，端到端带鉴权 /query 全 200。
- token 计量：观测面（Langfuse）已覆盖早段；SSE 帧口径不含早段已写清，无静默假绿。
- 跟进项：有历史指代追问的改写上下文相关性（A1 部分改善，未根治）；请求内 SSE 帧精确 token 汇总
  （需改 LLM 装配，评估后再做）。
