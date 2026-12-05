"""统一执行副作用策略（Evaluation Execution Policy）。

P0-5：评测必须"零 Memory / Cache / Session / Checkpoint 写入"，且 Policy 缺失或
不可验证时 **Fail Closed**——不允许静默降级成生产模式。

设计要点：

* :class:`EvaluationExecutionPolicy` 是不可变值对象，可由 ``to_dict()`` 规范化后参与指纹。
* 生产默认 ``execution_policy=None``，所有守卫直接放行，行为完全不变。
* 评测执行经 :func:`evaluation_scope` 标记"当前 task 处于评测上下文"，并把 Policy
  放入 ContextVar；各写入边界调用 :func:`guard_effect` 强制检查。
* "评测上下文已标记但 Policy 丢失"时 ``guard_effect`` 一律抛错，这就是 Fail Closed。
"""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, AsyncIterator, Iterator

CACHE_DISABLED = "disabled"
CACHE_READ_ONLY = "read_only"
CACHE_MIRROR_PRODUCTION = "mirror_production"
_CACHE_POLICIES = frozenset({CACHE_DISABLED, CACHE_READ_ONLY, CACHE_MIRROR_PRODUCTION})

# 评测允许的效果白名单（读取 + 外部观测；任何写效果都不允许）
READ_EFFECT = "read"
OBSERVE_EFFECT = "observe"
FORBIDDEN_EVALUATION_EFFECTS = frozenset(
    {"write", "memory_write", "cache_write", "session_write", "checkpoint_write"}
)

# 写入边界使用的效果名
MEMORY_WRITE = "memory_write"
CACHE_READ = "cache_read"
CACHE_WRITE = "cache_write"
SESSION_WRITE = "session_write"
CHECKPOINT_WRITE = "checkpoint_write"


class EvaluationPolicyError(RuntimeError):
    """评测副作用策略缺失、非法或写入被拒（Fail Closed）。"""


@dataclass(frozen=True)
class EvaluationExecutionPolicy:
    """一次执行的副作用策略；字段顺序即规范化指纹顺序。"""

    evaluation_mode: bool = False
    disable_memory_write: bool = False
    disable_cache_read: bool = False
    disable_cache_write: bool = False
    disable_session_write: bool = False
    allowed_effects: frozenset[str] = frozenset()
    cache_policy: str = CACHE_MIRROR_PRODUCTION

    def __post_init__(self) -> None:
        if self.cache_policy not in _CACHE_POLICIES:
            raise EvaluationPolicyError(f"未知 cache_policy：{self.cache_policy!r}")
        if self.cache_policy == CACHE_DISABLED and not (
            self.disable_cache_read and self.disable_cache_write
        ):
            raise EvaluationPolicyError("cache_policy=disabled 必须同时禁用缓存读写")
        if self.cache_policy == CACHE_READ_ONLY and not self.disable_cache_write:
            raise EvaluationPolicyError("cache_policy=read_only 必须禁用缓存写")
        if self.evaluation_mode:
            if not (self.disable_memory_write and self.disable_session_write):
                raise EvaluationPolicyError("评测模式必须禁用 Memory 与 Session 写入")
            if self.allowed_effects & FORBIDDEN_EVALUATION_EFFECTS:
                raise EvaluationPolicyError("评测模式不允许声明任何写效果")
            if self.disable_cache_write is False:
                raise EvaluationPolicyError("评测模式必须禁用缓存写")

    @classmethod
    def production(cls) -> "EvaluationExecutionPolicy":
        return cls()

    @classmethod
    def from_flags(
        cls,
        *,
        evaluation_mode: bool,
        disable_memory_write: bool = True,
        disable_cache_read: bool = True,
        disable_cache_write: bool = True,
        disable_session_write: bool = True,
        allowed_effects: frozenset[str] | None = None,
        cache_policy: str | None = None,
    ) -> "EvaluationExecutionPolicy":
        """由调用方显式开关构造；缓存语义未给时按读写开关推导。"""
        if cache_policy is None:
            if disable_cache_read and disable_cache_write:
                cache_policy = CACHE_DISABLED
            elif disable_cache_write:
                cache_policy = CACHE_READ_ONLY
            else:
                cache_policy = CACHE_MIRROR_PRODUCTION
        return cls(
            evaluation_mode=evaluation_mode,
            disable_memory_write=disable_memory_write,
            disable_cache_read=disable_cache_read,
            disable_cache_write=disable_cache_write,
            disable_session_write=disable_session_write,
            allowed_effects=(
                frozenset({READ_EFFECT, OBSERVE_EFFECT})
                if allowed_effects is None
                else frozenset(allowed_effects)
            ),
            cache_policy=cache_policy,
        )

    @classmethod
    def for_evaluation(cls) -> "EvaluationExecutionPolicy":
        return cls.from_flags(evaluation_mode=True)

    def validate(self) -> None:
        """显式校验入口；构造已校验，此处供执行边界在持有时再次确认。"""
        if not isinstance(self.evaluation_mode, bool):
            raise EvaluationPolicyError("evaluation_mode 必须是 bool")
        if not isinstance(self.allowed_effects, frozenset):
            raise EvaluationPolicyError("allowed_effects 必须是 frozenset")
        self.__post_init__()

    def validate_evaluation(self) -> None:
        """评测入口专用校验：生产策略不得冒充评测策略。

        ``allows()`` 对非评测模式一律放行是生产语义；一旦评测 scope 已激活，
        传入 production policy 就等于绕过写隔离。此处在入口处直接拒绝。
        """
        self.validate()
        if not self.evaluation_mode:
            raise EvaluationPolicyError("评测执行不接受 evaluation_mode=False 的生产策略")

    def allows(self, effect: str) -> bool:
        if not self.evaluation_mode:
            return True
        if effect in FORBIDDEN_EVALUATION_EFFECTS:
            return False
        # 缓存读取不是写效果：由 cache_policy 决定，不由 allowed_effects 白名单决定。
        if effect == CACHE_READ:
            return not self.disable_cache_read
        return effect in self.allowed_effects

    def to_dict(self) -> dict[str, Any]:
        return {
            "evaluation_mode": self.evaluation_mode,
            "disable_memory_write": self.disable_memory_write,
            "disable_cache_read": self.disable_cache_read,
            "disable_cache_write": self.disable_cache_write,
            "disable_session_write": self.disable_session_write,
            "allowed_effects": sorted(self.allowed_effects),
            "cache_policy": self.cache_policy,
        }


_evaluation_active: ContextVar[bool] = ContextVar("evaluation_execution_active", default=False)
_policy_var: ContextVar[EvaluationExecutionPolicy | None] = ContextVar(
    "evaluation_execution_policy", default=None
)


def current_policy() -> EvaluationExecutionPolicy | None:
    return _policy_var.get()


def is_evaluation_active() -> bool:
    return _evaluation_active.get()


def bind_policy(
    policy: EvaluationExecutionPolicy | None,
) -> tuple[Token, Token] | None:
    """在 Runtime 执行边界绑定 Policy；非评测策略返回 None（生产零开销）。"""
    if policy is None or not policy.evaluation_mode:
        return None
    policy.validate()
    return (_evaluation_active.set(True), _policy_var.set(policy))


def unbind_policy(tokens: tuple[Token, Token] | None) -> None:
    if tokens is None:
        return
    _policy_var.reset(tokens[1])
    _evaluation_active.reset(tokens[0])


@contextmanager
def evaluation_scope(
    policy: EvaluationExecutionPolicy | None, *, required: bool = False
) -> Iterator[None]:
    """绑定评测上下文。``required=True`` 时即使 policy 为 None 也标记评测态——
    此时任何写入守卫都会 Fail Closed（用于"Policy 丢失"故障注入）。
    """
    if policy is None and not required:
        yield
        return
    if policy is not None:
        # 评测 scope 一旦标记，就只能持有评测策略；production policy 注入即 Fail Closed。
        policy.validate_evaluation()
    active_token = _evaluation_active.set(True)
    policy_token = _policy_var.set(policy)
    try:
        yield
    finally:
        _policy_var.reset(policy_token)
        _evaluation_active.reset(active_token)


@asynccontextmanager
async def evaluation_async_scope(
    policy: EvaluationExecutionPolicy | None, *, required: bool = False
) -> AsyncIterator[None]:
    with evaluation_scope(policy, required=required):
        yield


def require_evaluation_policy(
    policy: EvaluationExecutionPolicy | None,
) -> EvaluationExecutionPolicy:
    """评测入口取策略的唯一合法形状：None / 生产策略都 Fail Closed。"""
    if policy is None:
        raise EvaluationPolicyError("评测执行缺少 ExecutionPolicy（Fail Closed）")
    policy.validate_evaluation()
    return policy


def guard_effect(
    effect: str, *, policy: EvaluationExecutionPolicy | None = None
) -> None:
    """所有副作用写入边界的统一检查点。

    生产态（未标记评测）零开销放行；评测态下 Policy 缺失或效果未放行时抛
    :class:`EvaluationPolicyError`，绝不允许降级为生产行为。
    """
    if not _evaluation_active.get():
        return
    effective = policy if policy is not None else _policy_var.get()
    # 评测态下 production policy 不是"默认放行"，而是越权：直接 Fail Closed。
    if effective is None or not effective.evaluation_mode or not effective.allows(effect):
        raise EvaluationPolicyError(
            f"评测执行拒绝副作用 {effect!r}：Policy 缺失/生产策略/未放行（Fail Closed）"
        )


__all__ = [
    "CACHE_DISABLED",
    "CACHE_READ_ONLY",
    "CACHE_MIRROR_PRODUCTION",
    "CACHE_READ",
    "CACHE_WRITE",
    "CHECKPOINT_WRITE",
    "MEMORY_WRITE",
    "SESSION_WRITE",
    "EvaluationExecutionPolicy",
    "EvaluationPolicyError",
    "bind_policy",
    "current_policy",
    "require_evaluation_policy",
    "evaluation_async_scope",
    "evaluation_scope",
    "guard_effect",
    "is_evaluation_active",
    "unbind_policy",
]
