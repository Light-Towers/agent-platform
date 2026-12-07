"""质量门禁策略：文件热加载 + schema 校验 + 版本/内容 hash。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from agent_core.hot_text import clear_hot_text_cache, load_hot_text
from pydantic import BaseModel, Field, ValidationError

Operator = Literal[">=", "<=", "=="]


class MetricRule(BaseModel):
    name: str = Field(min_length=1)
    operator: Operator
    threshold: float
    required: bool = True


class ExecutionRule(BaseModel):
    require_complete: bool = True
    max_failure_rate: float = Field(default=0.01, ge=0.0, le=1.0)


class RegressionRule(BaseModel):
    enabled: bool = False
    baseline_required: bool = False
    baseline: str = "previous_approved_version"
    max_drop: dict[str, float] = Field(default_factory=dict)


class SafetyRule(BaseModel):
    required: bool = True
    fail_on_any_violation: bool = True


class ProfileConfig(BaseModel):
    required_metrics: list[str] = Field(default_factory=list)
    thresholds: dict[str, float] = Field(default_factory=dict)
    safety_required: bool = False


class GatePolicy(BaseModel):
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    execution: ExecutionRule = Field(default_factory=ExecutionRule)
    metrics: list[MetricRule] = Field(default_factory=list)
    regression: RegressionRule = Field(default_factory=RegressionRule)
    safety: SafetyRule = Field(default_factory=SafetyRule)
    profiles: dict[str, ProfileConfig] = Field(default_factory=dict)

    def get_profile(self, name: str) -> ProfileConfig | None:
        return self.profiles.get(name)


_LAST_GOOD: dict[Path, tuple[GatePolicy, str]] = {}


def reset_policy_cache() -> None:
    """仅供单测：清掉热文本缓存与上一版策略。"""
    clear_hot_text_cache()
    _LAST_GOOD.clear()


def load_policy(path: str | Path) -> tuple[GatePolicy, str]:
    """读取策略；坏配置回退上一版，从未成功过时 fail-closed。"""
    target = Path(path)
    text = load_hot_text(target, fallback="")
    if not text.strip():
        if target in _LAST_GOOD:
            return _LAST_GOOD[target]
        raise FileNotFoundError(str(target))

    try:
        payload: Any = json.loads(text)
        if not isinstance(payload, dict):
            raise ValueError("策略文件顶层必须是对象")
        policy = GatePolicy.model_validate(payload)
    except (json.JSONDecodeError, ValueError, ValidationError):
        if target in _LAST_GOOD:
            return _LAST_GOOD[target]
        raise

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
    _LAST_GOOD[target] = (policy, digest)
    return policy, digest
