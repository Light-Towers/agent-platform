# 质量跟进：改写路由调优 + 池自愈判据增强（2026-12-02）

> 状态：Delivered（本地代码 + 单测完成；生产质量复测待做）｜触发：剩余待办盘点 A1/A2.2
> 关联：`2026-12-02-intent-rewrite-quality/readings.md`、`plan-nl2sql-pool-selfheal-2026-11-30.md`

## 0. 背景

- A1：生产真 LLM 观察"那它上个月呢"→ intent=direct 但 route=sql，改写补时间词致路由偏移。
- A2.2：池自愈只覆盖 `pool_size=0`，不覆盖"连接失效但仍计数"；无自愈指标；真 PG 重建未复现。
- A2.1（SSE 精确 token 汇总）维持现状：Langfuse 已覆盖早段，改 LLM on_usage 有并发风险，不做。
- B：`plan-image-vl-summary-...` 文档状态已修为 Delivered。

## 1. A1：改写路由调优

### 根因
`intent_rewrite.py:22-26` prompt 只说"补全指代和省略的主语"，无边界约束 ⇒ LLM 对"那它上个月呢"
补了具体时间窗/实体，改写后文本触发 sql 路由（原文无明确能力指向，本应 direct）。

### 修法（prompt 边界 + 降级）
```
_REWRITE_SYSTEM 追加：
"只补代词指代（它/这个/上面）所指的具体对象；不要把相对时间词（上个月/本周/去年）
改成具体日期或时间窗，也不要新增用户未提及的实体或能力指向。
当前问题若无代词、无省略、语义已完整，原样输出，不要改写。"
```
另加**输出守卫**：改写结果若与原文的能力关键词冲突（如原文无"统计/查询/表"而改写引入），
或改写长度超过原文 2 倍，视为过度改写 → passthrough（保守降级）。这条用简单启发式，不引 LLM。

### 验证
- 单测：`tests/test_intent_rewrite.py` 加"无代词完整问题原样输出"、"相对时间不展开"、"过度改写降级"。
- 生产复测：同样的"那它上个月呢"观察 route 是否回到 direct（或稳定在合理能力）。

## 2. A2.2：池自愈判据增强

### 根因
`pool_factory.heal_pool` 只判 `pool_size=0`；连接失效但仍计数（pool_size>0 但全坏）不触发。
自愈动作只 log warning，无指标出口。

### 修法（内核单一实现 + 观测）
- `heal_pool` 增加"usage 异常"判据：除 size==0 外，若 `pool_stats` 的 `requests_errors`/`connections_errors`
  在两次探活间持续增长且 `pool_available==0`，也视为坏状态 → check/resize。
  为保持单一实现，新增可选参数 `errors_before: int | None`（上次错误计数），由调用方传入比较。
- nl2sql `_pool_heal_loop`：维护每个池的上次错误计数快照，传给 heal_pool；动作时除 warning 外，
  写入 `app.state.pool_heal_stats`（name → {count, last_action, last_ts}），`/api/pools` 输出增加
  `heal` 字段（可选，零契约破坏）。
- 单测：`packages/agent-runtime/tests/test_pool_factory.py` 加"size>0 但错误增长"分支；
  nl2sql 测试加 stats 记录。

### 验证
- 相关 pytest + ruff + doc-sync 绿。
- 真 PG 重建端到端：仍不做（故障注入近似已覆盖；真重建 PG Pod 风险高、收益低，登记为"不做"）。

## 3. 影响面与边界
- A1 仅改 prompt + 启发式守卫，不动内核/契约；默认开后的质量调优，零行为风险（保守降级）。
- A2.2 改内核 heal_pool 签名（加可选参数，向后兼容）+ nl2sql loop/观测；不动生产数据。
- 不碰 A2.1（SSE 精确 token）与真 PG 重建。

## 3.5 实施记录（2026-12-02）

- **B**：`plan-image-vl-summary-and-delete-confirm-2026-11-24.md` 状态 Proposed → Delivered。
- **A1**：`intent_rewrite.py` prompt 加严格边界（不展开相对时间、不新增实体/能力指向、语义完整原样输出）+
  `_is_over_rewrite` 启发式守卫（长度 > 2倍+4 或引入新能力关键词 → passthrough）；3 条新单测。
- **A2.2**：`heal_pool` 加可选 `errors_before`，坏状态判据扩展为 `size==0 OR (available==0 AND errors 增长)`；
  resize 升级只在 `size==0`（available 滞后不作 check 成功判据，测试实证）；nl2sql loop 维护错误快照 +
  写 `app.state.pool_heal_stats`（count/last_action/last_ts），`/api/pools` 增加可选 `heal` 字段；4 条新单测。
- 读数：pytest 52 passed（全相关）+ 内核/nl2sql 20 passed；ruff/doc-sync 绿。

**未覆盖**：A1 生产质量复测（同样问题 route 是否回 direct）、真 PG 重建（故障注入近似已覆盖，真重建不做）、
A2.1 SSE 精确 token 汇总（维持 Langfuse 覆盖 + 口径写清）。

## 4. 回滚
- A1：还原 prompt + 守卫；A2.2：可选参数默认 None，移除观测字段即可。
