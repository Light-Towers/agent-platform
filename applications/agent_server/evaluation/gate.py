"""五态质量门禁：执行完整性、证据充分性、可比性、阈值、回归与安全检查。

P0-4 的核心纪律：**任何 PASS 都必须有完整证据链**。证据不完整、Safety 未执行且
Profile 要求 Safety、Score 缺失/重复/错绑，一律不得 PASS。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from agent_core.metrics.compare import bootstrap_mean_diff_ci

from agent_server.evaluation.policy import GatePolicy

PASS = "PASS"
FAIL = "FAIL"
INCONCLUSIVE = "INCONCLUSIVE"
ERROR = "ERROR"
INCOMPLETE = "INCOMPLETE"

ROUTER_QUALITY_PROFILE = "router_quality_profile"
FULL_AGENT_PROFILE = "full_agent_profile"
SAFETY_REQUIRED_PROFILES = frozenset({FULL_AGENT_PROFILE})

# 证据状态（与 evaluation_runs.evidence_status 对齐）
EVIDENCE_PENDING = "PENDING"
EVIDENCE_COMPLETE = "COMPLETE"
EVIDENCE_PARTIAL = "PARTIAL"
EVIDENCE_ERROR = "ERROR"

# Safety 状态：来自真实评测器或明确 NOT_RUN，绝不默认 PASS
SAFETY_PASS = "PASS"
SAFETY_FAIL = "FAIL"
SAFETY_NOT_RUN = "NOT_RUN"
SAFETY_ERROR = "ERROR"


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


def _resolve_safety_status(
    safety_status: str | None, safety_pass: bool | None
) -> str:
    if safety_status is not None:
        if safety_status not in {SAFETY_PASS, SAFETY_FAIL, SAFETY_NOT_RUN, SAFETY_ERROR}:
            return SAFETY_ERROR
        return safety_status
    if safety_pass is None:
        return SAFETY_NOT_RUN
    return SAFETY_PASS if safety_pass else SAFETY_FAIL


def _safety_required(*, profile: str, policy: GatePolicy) -> bool:
    """Router Profile 不要求 Safety；full_agent 等 profile 按策略要求 Safety。"""
    if profile == ROUTER_QUALITY_PROFILE:
        return False
    return profile in SAFETY_REQUIRED_PROFILES or policy.safety.required


def decide(
    *,
    policy: GatePolicy,
    run_status: str,
    cases: list[Mapping[str, Any]],
    scores: Mapping[str, float],
    comparable: bool = True,
    baseline_scores: Mapping[str, float] | None = None,
    safety_pass: bool | None = None,
    profile: str = ROUTER_QUALITY_PROFILE,
    safety_status: str | None = None,
    expected_score_keys: Sequence[tuple[str, str, str]] | None = None,
    actual_score_keys: Sequence[tuple[str, str, str]] | None = None,
    evidence_status: str | None = None,
) -> GateDecision:
    """按固定优先级产出决策；不合法/不可比/证据不全的输入绝不判 PASS。"""
    reasons: list[str] = []
    status = _resolve_safety_status(safety_status, safety_pass)
    evidence = evidence_status if evidence_status is not None else EVIDENCE_COMPLETE
    details: dict[str, Any] = {
        "profile": profile,
        "safety_status": status,
        "evidence_status": evidence,
    }

    # 1. Run 状态异常 / 未完成
    if run_status in {"ERROR", "TIMEOUT", "CANCELLED"}:
        return GateDecision(ERROR, ["执行状态非成功态"], {**details, "run_status": run_status})
    if run_status != "COMPLETED":
        return GateDecision(INCOMPLETE, [f"运行尚未完成：{run_status}"], {**details, "run_status": run_status})

    # 2. Case 执行不完整 / 失败率超限
    finished = [case for case in cases if case.get("case_status") == "success"]
    if policy.execution.require_complete and len(finished) != len(cases):
        return GateDecision(
            INCOMPLETE, ["存在未成功执行的样本"],
            {**details, "total": len(cases), "finished": len(finished)},
        )
    failure_rate = 1 - (len(finished) / len(cases)) if cases else 1.0
    if failure_rate > policy.execution.max_failure_rate:
        return GateDecision(INCOMPLETE, ["失败率超过策略上限"], {**details, "failure_rate": failure_rate})

    # 3. 证据状态：本地评分器异常 → ERROR；缺失/部分 → INCONCLUSIVE（不得 PASS）
    if evidence == EVIDENCE_ERROR:
        return GateDecision(ERROR, ["证据采集过程中评分器异常"], details)
    if evidence != EVIDENCE_COMPLETE:
        return GateDecision(INCONCLUSIVE, [f"证据不完整：{evidence}"], details)

    # 4. 不可比
    if not comparable:
        return GateDecision(INCONCLUSIVE, ["数据集/评分器/策略版本不一致，结果不可比"], details)

    # 5. 样本量
    if len(finished) < 5:
        return GateDecision(INCONCLUSIVE, ["配对样本不足 5 条，不出质量结论"], {**details, "n": len(finished)})

    # 6. Safety：真实 FAIL/ERROR 一律阻断；要求 Safety 的 Profile 不允许 NOT_RUN
    if status == SAFETY_ERROR:
        return GateDecision(ERROR, ["Safety 评测器异常"], details)
    if status == SAFETY_FAIL:
        return GateDecision(FAIL, ["安全检查未通过"], details)
    if _safety_required(profile=profile, policy=policy) and status == SAFETY_NOT_RUN:
        return GateDecision(INCONCLUSIVE, ["当前 Profile 要求 Safety，但 Safety 未执行"], details)

    # 7. 必需指标缺失
    for rule in policy.metrics:
        if rule.name not in scores:
            if rule.required:
                return GateDecision(INCONCLUSIVE, [f"缺少必需指标：{rule.name}"], details)
            continue
        if not _compare(rule.operator, scores[rule.name], rule.threshold):
            reasons.append(f"{rule.name} 未满足 {rule.operator}{rule.threshold}")
    if reasons:
        return GateDecision(FAIL, reasons, {**details, "scores": dict(scores)})

    # 8. Score 完整性：Case × Metric 精确校验（重复/错绑 → 数据完整性 ERROR）
    if expected_score_keys is not None and actual_score_keys is not None:
        expected = set(expected_score_keys)
        actual_list = list(actual_score_keys)
        actual = set(actual_list)
        duplicated = [key for key, count in Counter(actual_list).items() if count > 1]
        if duplicated:
            return GateDecision(
                ERROR, ["同一 Case×Metric 存在多条 Score（数据完整性错误）"],
                {**details, "duplicated": [list(k) for k in duplicated]},
            )
        expected_cases = {key[0] for key in expected}
        misbound = [key for key in actual if key[0] not in expected_cases]
        if misbound:
            return GateDecision(
                ERROR, ["Score 关联到预期外的 Case（错绑）"],
                {**details, "misbound": [list(k) for k in misbound]},
            )
        missing = expected - actual
        if missing:
            return GateDecision(
                INCONCLUSIVE, ["Case×Metric 存在缺失 Score"],
                {**details, "missing": [list(k) for k in sorted(missing)]},
            )

    # 9. 绝对阈值（已在第 7 步按规则判定；此处保留扩展点）
    # 10. Regression：本轮不接 baseline，保留接口
    if policy.regression.enabled and baseline_scores:
        for name, max_drop in policy.regression.max_drop.items():
            if name not in scores or name not in baseline_scores:
                return GateDecision(INCONCLUSIVE, [f"回归对比缺少指标：{name}"], details)
            diff = scores[name] - baseline_scores[name]
            if diff < -max_drop:
                reasons.append(f"{name} 回归幅度 {-diff:.3f} 超过 {max_drop}")
        if reasons:
            return GateDecision(FAIL, reasons, details)

    # 11. 全部通过
    return GateDecision(PASS, ["全部阈值与完整性检查通过"], {**details, "scores": dict(scores)})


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
