"""五态质量门禁：执行完整性、可比性、阈值、回归与安全检查。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from agent_core.metrics.compare import bootstrap_mean_diff_ci

from agent_server.evaluation.policy import GatePolicy

PASS = "PASS"
FAIL = "FAIL"
INCONCLUSIVE = "INCONCLUSIVE"
ERROR = "ERROR"
INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True)
class GateDecision:
    decision: str
    reasons: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


def _compare(operator: str, value: float, threshold: float) -> bool:
    if operator == ">=":
        return value >= threshold
    if operator == "<=":
        return value <= threshold
    return value == threshold


def decide(
    *,
    policy: GatePolicy,
    run_status: str,
    cases: list[Mapping[str, Any]],
    scores: Mapping[str, float],
    comparable: bool = True,
    baseline_scores: Mapping[str, float] | None = None,
    safety_pass: bool = True,
) -> GateDecision:
    """按固定优先级产出决策；不合法/不可比的输入绝不判 PASS。"""
    reasons: list[str] = []
    if run_status in {"ERROR", "TIMEOUT", "CANCELLED"}:
        return GateDecision(ERROR, ["执行状态非成功态"], {"run_status": run_status})
    if run_status != "COMPLETED":
        return GateDecision(INCOMPLETE, [f"运行尚未完成：{run_status}"], {"run_status": run_status})

    finished = [case for case in cases if case.get("case_status") == "success"]
    if policy.execution.require_complete and len(finished) != len(cases):
        return GateDecision(INCOMPLETE, ["存在未成功执行的样本"], {"total": len(cases), "finished": len(finished)})
    failure_rate = 1 - (len(finished) / len(cases)) if cases else 1.0
    if failure_rate > policy.execution.max_failure_rate:
        return GateDecision(INCOMPLETE, ["失败率超过策略上限"], {"failure_rate": failure_rate})

    if not comparable:
        return GateDecision(INCONCLUSIVE, ["数据集/评分器/策略版本不一致，结果不可比"])
    if len(finished) < 5:
        return GateDecision(INCONCLUSIVE, ["配对样本不足 5 条，不出质量结论"], {"n": len(finished)})
    if policy.safety.required and not safety_pass:
        return GateDecision(FAIL, ["安全检查未通过"])

    for rule in policy.metrics:
        if rule.name not in scores:
            if rule.required:
                return GateDecision(INCONCLUSIVE, [f"缺少必需指标：{rule.name}"])
            continue
        if not _compare(rule.operator, scores[rule.name], rule.threshold):
            reasons.append(f"{rule.name} 未满足 {rule.operator}{rule.threshold}")
    if reasons:
        return GateDecision(FAIL, reasons, {"scores": dict(scores)})

    if policy.regression.enabled and baseline_scores:
        for name, max_drop in policy.regression.max_drop.items():
            if name not in scores or name not in baseline_scores:
                return GateDecision(INCONCLUSIVE, [f"回归对比缺少指标：{name}"])
            diff = scores[name] - baseline_scores[name]
            if diff < -max_drop:
                reasons.append(f"{name} 回归幅度 {-diff:.3f} 超过 {max_drop}")
        if reasons:
            return GateDecision(FAIL, reasons)

    return GateDecision(PASS, ["全部阈值与完整性检查通过"], {"scores": dict(scores)})


def paired_regression(
    *,
    candidate: list[float],
    baseline: list[float],
    max_drop: float,
) -> GateDecision:
    """配对 bootstrap 回归判断：CI 跨 0 视为噪声，样本不足不出结论。"""
    if len(candidate) != len(baseline):
        return GateDecision(INCONCLUSIVE, ["配对序列长度不等"])
    if len(candidate) < 5:
        return GateDecision(INCONCLUSIVE, ["配对样本不足 5 条"], {"n": len(candidate)})
    result = bootstrap_mean_diff_ci(candidate, baseline, n_resamples=2000, seed=0)
    if result["significant"] and result["mean_diff"] < 0 and -result["mean_diff"] > max_drop:
        return GateDecision(FAIL, ["配对 bootstrap 检出显著回归"], result)
    return GateDecision(PASS, ["未检出显著回归"], result)
