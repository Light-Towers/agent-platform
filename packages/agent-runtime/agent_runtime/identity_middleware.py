"""身份断言中间件（ADR-0007 A3/A4）：纯 ASGI、框架无关，从头部解析租户并绑定上下文。

置于 agent-runtime（身份中间件层，随 ``identity`` extra）；不 import FastAPI/Starlette——只读
ASGI ``scope`` 的 headers，绝不消费请求体（避免 receive 缓冲问题；body 里的 ``tenant_id`` 由 A5
双读在路由层处理）。**ContextVar 绑定在本中间件内 set/reset**，纯 ASGI 与端点共享上下文，故
下游 ``server_tenant_id()`` / A2 的 ``_sanitize_identity`` 能读到真实断言租户。

挂载：
- **网关 / agent_server**：验签 ``Authorization: Bearer <RS256 JWT>`` → 绑定 tenant/user。
- **子服务（经网关接入者，如 kefu-service / nl2sql-service）**：验签 ``X-Internal-Tenant``
  HMAC 头（软模式：缺→软/硬，伪造→拒）。统一经 ``agent_runtime.identity_assembly.mount_identity_gate``
  装配（含启动守卫与档位留痕）。
  ⚠️ knowledge-service 与 exhibition-agent 目前各跑**自己那套**门卫
  （``TenantHeaderMiddleware`` / ``X-Execution-Context``），**未复用本中间件**——原文此处写
  「knowledge-service 等」是不成立的（它零依赖 agent-runtime），收敛方案与口径见
  ``docs/plans/plan-identity-gate-6of6-2026-10-16.md`` §2/§5。

行为（信任边界，observe 默认）：
1. 有合法 Bearer → 绑定，放行。
2. Bearer 非法/过期 → 401（fail-closed）。
3. 有合法内部签名头 → 绑定，放行；头伪造 → 401。
4. 无任何凭据 → 部署 ``SINGLE_TENANT`` 则绑定之（软）；否则 observe 模式交路由既有逻辑
   （provided>default，兼容存量），``TENANT_JWT_ENFORCE=true`` 则 401。
"""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from agent_core.guardrails.errors import error_body, error_code_for_status
from agent_core.logging import get_logger
from agent_core.tracing import generate_request_id, get_request_id, set_request_context

from agent_runtime.identity import (
    IdentityError,
    apply_tenant_context,
    env_bool,
    extract_bearer,
    resolve_startup_tenant_mode,
    verify_internal_header,
    verify_token,
)
from agent_runtime.workspace_registry import reset_role_context, reset_tenant_context, reset_user_context

logger = get_logger(__name__)

logger = get_logger(__name__)

__all__ = ["IdentityMiddleware"]

_Verify = Callable[[str], Any]  # token -> TokenClaims
_Apply = Callable[..., Any]  # (tenant, user, role) -> tokens（1a：role 随三元组同批绑定）
_Reset = Callable[[Any], None]


def _verify_header_value(value: str):
    """内部签名头校验器（接受头值字符串）：返回 (tenant, user)，伪造/过期抛 IdentityError。"""
    return verify_internal_header(value)


def _header(scope: dict, name: str) -> str | None:
    target = name.lower().encode()
    for key, value in scope.get("headers", []):
        if key.lower() == target:
            return value.decode()
    return None


def _looks_like_jwt(token: str) -> bool:
    """JWT 形态判断：三段 `.` 分隔且 header 段 base64url 以 `eyJ` 开头（`{"` 编码）。

    区分"真正的租户 JWT"与"不透明 Bearer（如某些部署把静态 API_KEY 放 Authorization）"：
    后者不是本中间件的凭据 → 交下游既有认证，避免误拒。
    """
    parts = token.split(".")
    return len(parts) == 3 and parts[0].startswith("eyJ")


async def _send_json(
    send: Callable[[dict], Awaitable[None]],
    status: int,
    msg: str,
    *,
    code: str | None = None,
    request_id: str | None = None,
) -> None:
    rid = request_id or get_request_id() or generate_request_id()
    set_request_context(request_id=rid)
    body = json.dumps(error_body(code or error_code_for_status(status), msg, rid)).encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"x-trace-id", rid.encode()),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class IdentityMiddleware:
    def __init__(
        self,
        app: Callable[[dict, Callable, Callable], Awaitable[None]],
        *,
        verify: _Verify | None = None,
        apply: _Apply = apply_tenant_context,
        reset: _Reset | None = None,
        verify_header: Callable | None = _verify_header_value,
        token_header: str = "Authorization",
        enforce_missing: bool | None = None,
        single_tenant: str | None | Callable[[], str | None] = None,
        skip_paths: tuple[str, ...] = ("/health", "/healthz", "/metrics", "/docs", "/openapi.json", "/redoc", "/ws"),
        skip_prefixes: tuple[str, ...] = (),
    ) -> None:
        self.app = app
        self._verify = verify or verify_token
        self._apply = apply
        self._reset = reset or self._default_reset
        self._verify_header = verify_header
        self._token_header = token_header
        # enforce 默认读环境 TENANT_JWT_ENFORCE（子服务软模式设 verify_header + 环境不置 enforce 即可）
        self._enforce_missing = env_bool("TENANT_JWT_ENFORCE", False) if enforce_missing is None else enforce_missing
        self._single_tenant = single_tenant
        self._skip = skip_paths
        self._skip_prefixes = tuple(p.rstrip("/") for p in skip_prefixes if p)

    @staticmethod
    def _default_reset(tokens) -> None:
        tenant_token, user_token, role_token = tokens
        reset_tenant_context(tenant_token)
        reset_user_context(user_token)
        reset_role_context(role_token)

    def _resolve_single(self) -> str | None:
        if callable(self._single_tenant):
            return self._single_tenant()
        if self._single_tenant is not None:
            return self._single_tenant
        mode, tenant = resolve_startup_tenant_mode()
        return tenant if mode == "single" else None

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        path = scope.get("path", "")
        if (
            scope.get("type") != "http"
            or path in self._skip
            or any(path == prefix or path.startswith(prefix + "/") for prefix in self._skip_prefixes)
        ):
            await self.app(scope, receive, send)
            return

        raw = _header(scope, self._token_header)
        if self._token_header.lower() == "authorization":
            # Authorization：仅当 Bearer 形如 JWT 才当租户凭据；不透明 Bearer（静态 API_KEY）交下游既有认证。
            bearer = extract_bearer(raw)
            is_credential = bool(bearer) and _looks_like_jwt(bearer)
        else:
            # 专用头（如 X-Tenant-JWT）：存在即视为租户 JWT。
            bearer = raw
            is_credential = bool(bearer)
        if is_credential and bearer:
            try:
                claims = self._verify(bearer)
            except IdentityError as e:
                await _send_json(send, 401, f"身份令牌无效: {e}", code="IDENTITY_TOKEN_INVALID")
                return
            except Exception:
                # 验签器自身异常 ⇒ fail-closed。典型成因：镜像缺 PyJWT[crypto]，而
                # `identity.py` 的 `import jwt` 是惰性的，只有客户端真发来 JWT 形令牌时才炸。
                # 既不能降级成「没身份」放行（那是把伪造当匿名），也不能让它变成 500
                # （攻击者可控输入触发未捕获异常）。异常文本不回显，只进服务端日志。
                logger.exception("[identity] JWT 验签器异常，按 fail-closed 拒绝")
                await _send_json(send, 401, "身份令牌无法验证（服务端验签不可用）", code="IDENTITY_VERIFIER_UNAVAILABLE")
                return
            # role 是 1a 新增的可选 claim：getattr 防御测试注入的最小 mock（无 role 属性时按 None）。
            await self._run(claims.tenant_id, claims.user_id, getattr(claims, "role", None), scope, receive, send)
            return

        if self._verify_header is not None:
            hdr = _header(scope, "X-Internal-Tenant")
            if hdr:
                try:
                    result = self._verify_header(hdr)
                except IdentityError as e:
                    await _send_json(send, 401, f"内部签名头无效: {e}", code="IDENTITY_HEADER_INVALID")
                    return
                except Exception:
                    logger.exception("[identity] 内部签名头验签器异常，按 fail-closed 拒绝")
                    await _send_json(send, 401, "内部签名头无法验证（服务端验签不可用）", code="IDENTITY_VERIFIER_UNAVAILABLE")
                    return
                except Exception:
                    logger.exception("[identity] 内部签名头验签器异常，按 fail-closed 拒绝")
                    await _send_json(send, 401, "内部签名头无法验证（服务端验签不可用）")
                    return
                if result is not None:
                    # 1c/D11：验签器返回 (tenant, user, role)；旧验签器与测试注入的最小
                    # mock 仍是二元组 ⇒ 宽容解包，role 缺省 None（消费侧走 viewer 兜底）。
                    if len(result) == 3:
                        tenant, user, role = result
                    else:
                        tenant, user = result
                        role = None
                    await self._run(tenant, user, role, scope, receive, send)
                    return

        single = self._resolve_single()
        if single:
            # 单租户部署无用户/角色断言 ⇒ None（消费侧 viewer 兜底，D9）。
            await self._run(single, None, None, scope, receive, send)
            return

        if self._enforce_missing:
            await _send_json(send, 401, "缺少身份凭据（TENANT_JWT_ENFORCE）", code="IDENTITY_REQUIRED")
            return
        # observe：无凭据交下游（路由 provided>default 既有语义）
        await self.app(scope, receive, send)

    async def _run(
        self,
        tenant: str,
        user: str | None,
        role: str | None,
        scope: dict,
        receive: Callable,
        send: Callable,
    ) -> None:
        tokens = self._apply(tenant, user, role)
        try:
            await self.app(scope, receive, send)
        finally:
            self._reset(tokens)

