# P8/P15 既存红根治（2026-12-02）

> 状态：Approved（用户「看看还有哪些剩余的治本的问题…处理掉…走完整端到端」）｜来源：`scripts/lint_architecture.py` RC=1
> 原则：lint 已指定修法；不破 eval/基线；不改业务契约。非代码重构，属消除已红不变量。

## 1. P8 — 对外响应体不得回显异常消息/堆栈
- 位置：`applications/agent_server/api/health_router.py` `health_nl2sql` except 分支。
- 现状：`"error": f"{type(exc).__name__}: {str(exc)[:120]}"` → 外发异常类型+消息（CodeQL `py/stack-trace-exposure` 根因）。
- 修：`from agent_core.guardrails.errors import mask_exception_for_client`；
  `"error": mask_exception_for_client(exc, logger=logger, context="health_nl2sql", message="nl2sql health probe failed")`；
  加 `logging.getLogger(__name__)`。异常全貌仅入服务端日志；**不参与返回值**。
- 不变：probe 降级 `ok=False`、`sql_backend=None`、`pools={}`；200/非200 行为不变。

## 2. P15 — 出站签发符号只准出现在棘轮基线登记位；登记位须真有签发符号
- 位置：`scripts/lint_architecture.py` `_SIGN_SITE_ALLOWED` 含 `scripts/reimport_kb_to_milvus.py`。
- 现状：扫描 `_SIGN_SYMBOLS={sign_internal_header,build_internal_headers}` 在该脚本**零命中** ⇒ `P15 必检签发位缺失`；
  且该脚本 **2026-11-18 已改**为纯 `pymilvus` 直连搬切片、**不发任何出站 HTTP、不签名**，其 docstring 也说明“不用 KS /reimport”；
  基线注释（2026-11-17）仍写“必须签 X-Internal-Tenant”——**注释已与代码脱节**。
- 修：**从 `_SIGN_SITE_ALLOWED` 摘除 `scripts/reimport_kb_to_milvus.py`**；修正陈旧注释。
- **不**给该脚本硬加签名（无出站面可签，加假签名反而新增无主契约面）。
- 其余 8 个登记位不动；P15 棘轮只收紧不放松；反证单测 `tests/governance/test_role_feature_gates.py` 不回归。

## 3. 边界
不改 `mask_exception_for_client`；不改 P8 启发式；不改 `_SIGN_SYMBOLS`；不改 eval。

## 4. 验收
- `uv run python scripts/lint_architecture.py` **P8+P15 绿**（RC=0）；P1-P19 不回归。
- P8/P15 反证单测不回归；ruff 绿；随后 **完整端到端** `make test` 等价（Windows 无 make：`uv run pytest ...` 全 session + ruff + eval + 架构门禁 + doc-sync）。
