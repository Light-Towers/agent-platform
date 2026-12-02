# 意图识别/改写开关默认开启（2026-12-02）

> 状态：Approved（用户拍板：层次2 两个开关 + 改代码默认值 True + 重部署）→ 实施中
> 原则：P2 配置与代码分离（env 仍可覆盖）、P4 边界先行
> 关联：`plan-query-wiring-review-fix-2026-12-01.md`（硬伤已修）、`2026-12-02-agent-platform-wiring-deploy/readings.md`

## 0. 前提（已满足）

review 指出的开启态硬伤全部修复并有测试覆盖（P0-1 护栏、P1-2 L2 标志、P1-3 闸门顺序/cache-hit 零 LLM）。
本地 eval 15/15=100%、48 单测绿、P19 门禁绿。代码已上线生产镜像 `8e5aef701859c`（flag 默认关）。

## 1. 为何可以默认开

- 护栏时序正确：guard 上提，未脱敏文本不进 LLM/embedding/缓存；改写文本再 guard。
- 成本可控：意图/改写计算在准入/并发/预算闸门之后；cache hit 走 L1 原文探测，零额外 LLM。
- 降级完备：classify/rewrite 独立 try；L2/mock 语义异常逐级 passthrough；re-plan 继承字段。
- 隐私：status 只发标签/长度标志，不发改写全文。

## 2. 实施

### 刀 1：改默认值（agent_server/config.py）
```
intent_enabled: bool = True    # 原 False
rewrite_enabled: bool = True   # 原 False
```
env 仍可覆盖（`INTENT_ENABLED=false` 可关）。

### 刀 2：测试适配（避免默认开导致测试全红）
现有测试依赖默认关语义，改为**显式设 flag**（判据不依赖全局默认值，更稳健）：
- `tests/planner/test_planner_protocol.py::test_plan_no_rewrite_uses_original`：显式设 `get_settings` 返回
  `rewrite_enabled=False`（保持"关时逐字原文"判据）；新增一条默认开时 `ctx` 空改写仍原文（无历史/无 LLM 的降级路径）。
- `tests/api/test_query_cache_degradation.py::test_cache_key_uses_original_query_when_wiring_off`：显式 patch 关。
- `tests/api/test_query_wiring_guard.py`：两个用例已显式开/关，不受影响。
- **新增**：默认开 + 真 LLM 不可用（本机 llm=False）时，全链路降级为原文且 /query 仍 200（零阻断）。

### 刀 3：验证
- 全相关 pytest 绿；ruff + doc-sync + P19 绿；eval 15/15 仍过。
- **未覆盖（本机无 LLM key）**：真 LLM 路径的意图/改写质量——生产用真 LLM，开启后需观察 SSE status 事件的
  `intent`/`rewrite_changed`（不漏全文）与路由准确率。

### 刀 4：重部署（绑 rev）
- 241 checkout 最新 HEAD → 重建 agent-platform 镜像 → 三台分发 → rollout。
- 验证：新 Pod 内 `get_settings().intent_enabled/rewrite_enabled == True`；`/health` 200；
  一次带鉴权 /query（需 token，之前 401 是没带 token）看 status 事件含 intent/rewrite 标志。

## 3. 影响面与边界
- 默认开后：所有新部署的 agent_server 都走意图识别 + 改写（L1 真语义 + 闸门后 + cache hit 零额外 LLM）。
- env `INTENT_ENABLED=false`/`REWRITE_ENABLED=false` 仍可临时关闭（回滚开关）。
- 不改共享契约、不新增事件类型。

## 4. 回滚
- 快速：deployment env 注入 `INTENT_ENABLED=false`/`REWRITE_ENABLED=false`（无需改代码）。
- 彻底：改回默认值 False + 重部署。
