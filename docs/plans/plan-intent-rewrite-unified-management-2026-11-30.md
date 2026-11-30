# 意图识别 / 改写统一管理（层次 1 + embedder 旁路修）（2026-11-30）

> 状态：Delivered｜触发：用户「那这些特性，是否可以统一起来管理？」→「是的，按推荐的继续」
> 拍板（2026-11-30）：mock 策略 = **允许降级但报状态**（不拒绝启动）；P19 门禁 = **白名单现有三处+内核**
> 原则：`docs/principles/README.md` P2/P3、架构三层齐备（单一实现 + 全局装配 + 强制门禁）
> 关联：`plan-intent-embedder-bypasses-provider-2026-10-10.md`（A/B/C 待拍板）、`plan-f-single-runtime-multi-planner.md`

## 0. 已拍板范围

- **统一范围 = 层次 1**：统一协议 + 配置开关，**不改算法行为**；层次 2（默认链路接线）另案。
- **embedder 旁路一并修**：采纳方案 A（classifier 改走内核 `get_embedder()`），但必须显式暴露降级状态，
  不能把一个静默换成另一个静默。

## 1. 根因与现状（实取）

| 能力 | 框架层 | 默认对外 `/query` |
|---|---|---|
| 意图识别 | ✅ 内核 `agent_core.intent` 已统一（TB-9） | 只用 `is_chitchat` 闲聊短路 + `decide_route` 能力分类；`classify_intent`/L2 零调用 |
| 意图改写 | ❌ 三处独立实现、契约不同构、内核无协议 | 一步没走（缓存键 `intent=""`/`rewritten_query=req.query` 铁证） |
| 语义真实性 | ❌ 意图 embedder 旁路，现网恒关键词降级 | 灯高估 + 有可用性代价（r12 260s 卡死） |

**三处改写契约不同构**（决定只能做适配器、不能合并算法）：
- 联邦 `rewrite_query(query, context)` → `str`
- KS `step_3_extract_info(query, history)` → `{item_names, rewritten_query}`（业务强耦合）
- nl2sql `apply_inheritance(query, quadruple)` → `(effective_query, substitutions)`（不动原文、带 trace）

## 2. 实施

### 刀 1：embedder 旁路修（方案 A + 降级可观测）

- `classifier.py`：删除直构 `LocalEmbedder()` 的 `_embedder()`，改走 `agent_core.memory.embedder.get_embedder()`。
  ⇒ 意图层与 RAG/记忆共用选型、`EMBEDDING_MODE`/`EMBEDDING_REQUIRE_REAL` 护栏。
- **降级状态显式化**（关键，防静默）：`IntentResult` 加 `embedding_backend: str`（来自 embedder 类名）
  与 `embedding_real: bool`。mock → `embedding_real=false`，并在 `source` 后缀标注 `degraded`；
  原型向量在 mock 下失去语义意义 ⇒ 该类结果 `need_clarify=True`，不参与高置信直出。
- **行为不破坏**：已有测试 `test_l1_does_not_raise_when_embedder_unavailable` / chitchat 短链路径保持；
  mock 下 L1 从"关键词降级"变为"hash 向量+显式降级"——相似度无意义，但网关不信任它（need_clarify），
  净效果与关键词降级一致，只是可观测。
- 修 r12 可用性代价：`get_embedder()` 的 mock/remote 路径不发外网请求，本地模型路径由统一入口持有，
  不再在请求路径上回连 huggingface（方案 §5 的根因）。

### 刀 2：QueryRewrite 统一协议（内核，零行为改动）

- `agent_core/intent/rewrite.py`（新）：`QueryRewrite` dataclass + `RewriteResult`：
  ```
  RewriteResult(
    rewritten_query: str,
    original_query: str,
    substitutions: list[str],      # trace 用（nl2sql 的 referent/time）
    source: str,                   # llm / rule / passthrough
    extras: dict,                  # KS 的 item_names 等业务扩展
  )
  ```
  协议函数 `apply_rewrite(...)` 只定义形状，不含算法。
- `agent_core/intent/__init__.py` 导出。

### 刀 3：三处薄适配器（不改算法）

- 联邦 `rewrite_node.py`：新增 `rewrite_as_result(query, context) -> RewriteResult`，包装现有 `rewrite_query`。
- KS `node_item_name_confirm.py`：新增适配函数，包装 `step_3_extract_info` 的输出。
- nl2sql `query_rewriter.py`：新增适配函数，包装 `apply_inheritance` 的 `(effective_query, substitutions)`。
- **约束**：只加适配函数，不删改原函数；原调用点行为零变化。

### 刀 4：统一配置开关

- 配置层新增 `INTENT_ENABLED` / `REWRITE_ENABLED`（默认 false，保持现状 opt-in）。
- 联邦 `main_agent.py:441` 的散读 env 改为读统一配置（保留 env 覆盖能力）。
- KS 的 `enable_item_name_confirm=True` 硬编码保持 KS 自身默认（不改行为），但登记进统一台账。
- nl2sql 靠 `session_id` 隐式触发保持（不改行为），登记进台账。

### 刀 5：架构门禁

- `lint_architecture.py` 新增 P19：禁止新建服务自建 rewrite 算法实现（白名单 = 三处现有适配器 + 内核协议），
  与既有 P17（富回答单一转换）同款结构。
- verify 反证：注入违规样本必须报红（自证能咬）。

## 3. 影响面与迁移

- **零行为改动**（层次 1）：三处算法不变、默认链路不变、开关默认值不变。唯一行为变化是刀 1 的降级状态显式化
  （mock 下结果标注 degraded + need_clarify，净路由效果与关键词降级一致）。
- **迁移**：无数据迁移；无镜像重建（纯 Python，但需部署到各服务生效——绑 rev 取证）。

## 4. 验收

1. 内核单测：意图 embedder 走 `get_embedder()`；mock 下 `embedding_real=false` + source 带 degraded、need_clarify；
   chitchat 短链/空 query/异常降级路径全过（不破坏既有 14+ 用例）。
2. 协议单测：`RewriteResult` 形状；三处适配器输出符合协议，原算法输出逐字节不变。
3. 门禁：P19 自证（注入违规实现报红）+ 真面过。
4. 全套：`make lint` + 相关 pytest session + doc-sync。
5. **未覆盖**：默认 `/query` 链路仍不走意图/改写（层次 2 另案）；生产生效需部署 + rev 绑定取证。

## 5. 实施记录与验证（2026-11-30）

- 刀 1：`classifier._embedder()` 改走内核 `get_embedder()`；`IntentResult` 加 `embedding_backend`/`embedding_real`；
  mock 后端 → `source="l1_degraded"` + 强制 `need_clarify`，`is_chitchat` 不信 degraded 结果（防误短路）。
  **连带修复**：实测发现 classifier 违反 `EmbeddingProvider.embed(list[str])` 协议——传单字符串给
  MockEmbedder 会按字符生成多条向量 → 形状错乱抛异常 → 静默 `l1_fallback`（mock 下看不到 degraded）。
  改为协议调用 `embed([text])[0]`（`_prototype_vector` + `classify_l1` 两处），测试 fake 强制断言入参为 list。
  修复后 mock 读数：`统计各地区的订单数量 → l1_degraded / real=False / need_clarify=True`，业务句不再误判闲聊。
- 刀 2：内核 `intent/rewrite.py` 新增 `RewriteResult`/`passthrough`，`__init__` 导出。
- 刀 3：三处薄适配器（联邦 `rewrite_query_as_result` / KS `extract_info_as_result` / nl2sql `apply_inheritance_as_result`），
  **只加函数不改原算法**。
- 刀 4：联邦 `agent/config.py` 收口 `intent_enabled()`/`rewrite_enabled()`，`main_agent.py` 改读（env 运行时可覆盖）。
- 刀 5：`lint_architecture.py` P19（协议在位 + 白名单外禁自建改写符号），自证：注入违规样本咬住、白名单放行。

**读数**（rev 见 commit）：
- pytest 分组（Makefile session 口径，跨目录混跑会因同名 conftest 冲突，非本批问题）：
  内核 19 passed / 根 tests/intent 3 passed / nl2sql 2 passed / 联邦 8 passed。
- `ruff check` 全改文件 All checks passed；`verify` 无前端改动。
- `lint_architecture.py`：**P19 通过**；整体 rc=1 的 P8（health_router.py:112 回显异常）/ P15（出站签发符号）
  为 **HEAD 既存红**（HEAD 版本同款代码，本批未涉及这两文件），非本批引入。

**未覆盖 / 待环境**：
- 默认 `/query` 链路仍不走意图/改写（层次 2 另案）；生产生效需部署 + rev 绑定取证。
- 联邦/KS 适配器为薄映射（str/dict → RewriteResult），靠 ruff + 代码审查保证，未加会触发真实 LLM 的重依赖单测。

## 6. 不做（边界）

- 不改 KS / nl2sql / 联邦算法；不改默认链路接线；不合并三处实现（会丢 nl2sql trace / KS 商品名语义）。
- 不引入第三方依赖。
