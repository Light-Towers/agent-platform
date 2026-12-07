"""五态质量门禁：执行完整性、证据充分性、可比性、阈值、回归与安全检查。

P0-4 的核心纪律：**任何 PASS 都必须有完整证据链**。证据不完整、Safety 未执行且
Profile 要求 Safety、Score 缺失/重复/错绑，一律不得 PASS。

Fail Closed 纪律（2026-12-05 审核修订）：

* ``profile`` / ``safety_status`` / ``evidence_status`` / ``expected_score_keys`` /
  ``actual_score_keys`` 全部是**必填**参数——调用方必须显式给出证据链，
  不允许靠默认值"补齐"成 PASS。
* 未知 evidence / safety 状态一律按 ERROR 处理。
* Score 完整性（重复/错绑 ERROR、缺项 INCONCLUSIVE）在阈值 FAIL **之前**判定，
  避免"阈值不满足 + 数据完整性错误"被误判成普通 FAIL。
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
_EVIDENCE_STATUSES = frozenset(
    {EVIDENCE_PENDING, EVIDENCE_COMPLETE, EVIDENCE_PARTIAL, EVIDENCE_ERROR}
)

# Safety 状态：来自真实评测器或明确 NOT_RUN，绝不默认 PASS
SAFETY_PASS = "PASS"
SAFETY_FAIL = "FAIL"
SAFETY_NOT_RUN = "NOT_RUN"
SAFETY_ERROR = "ERROR"
_SAFETY_STATUSES = frozenset({SAFETY_PASS, SAFETY_FAIL, SAFETY_NOT_RUN, SAFETY_ERROR})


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


def _safety_required(*, profile: str, policy: GatePolicy, cfg: Any | None = None) -> bool:
    """Profile 配置优先；无配置时保留 P0 兼容语义。"""
    if cfg is not None:
        return bool(cfg.safety_required)
    if profile == ROUTER_QUALITY_PROFILE:
        return False
    return profile in SAFETY_REQUIRED_PROFILES or policy.safety.required


def decide(
    *,
    policy: GatePolicy,
    run_status: str,
    cases: list[Mapping[str, Any]],
    scores: Mapping[str, float],
    profile: str,
    safety_status: str,
    evidence_status: str,
    expected_score_keys: Sequence[tuple[str, str, str]],
    actual_score_keys: Sequence[tuple[str, str, str]],
    comparable: bool = True,
    baseline_scores: Mapping[str, float] | None = None,
    paired_candidate: Sequence[float] | None = None,
    paired_baseline: Sequence[float] | None = None,
) -> GateDecision:
    """按固定优先级产出决策；缺失证据链参数不可调用，证据不全绝不判 PASS。

    所有证据相关参数均为必填：历史 ``safety_pass`` / ``evidence_status=None``
    默认放行的形状已被移除，任何调用方都必须显式陈述它拿到的证据。
    """
    reasons: list[str] = []
    status = safety_status if safety_status in _SAFETY_STATUSES else SAFETY_ERROR
    evidence = evidence_status if evidence_status in _EVIDENCE_STATUSES else EVIDENCE_ERROR
    details: dict[str, Any] = {
        "profile": profile,
        "safety_status": status,
        "evidence_status": evidence,
    }
    regression_status = "DISABLED"
    if policy.regression.enabled:
        regression_status = (
            "RUN"
            if paired_candidate is not None
            and paired_baseline is not None
            or baseline_scores
            else "NOT_RUN"
        )
    details["regression_status"] = regression_status
    if policy.regression.enabled and policy.regression.baseline_required and regression_status == "NOT_RUN":
        return GateDecision(INCONCLUSIVE, ["策略要求 baseline，但未提供可比的 baseline 证据"], details)
    profile_cfg = policy.get_profile(profile)
    known_profiles = {ROUTER_QUALITY_PROFILE, FULL_AGENT_PROFILE}
    if profile_cfg is None and profile not in known_profiles:
        return GateDecision(INCONCLUSIVE, [f"未知 Profile：{profile}"], details)
    if profile_cfg is not None and (
        not profile_cfg.required_metrics or not profile_cfg.thresholds
    ):
        return GateDecision(INCONCLUSIVE, [f"Profile 配置不完整：{profile}"], details)

    if profile_cfg is not None:
        metric_rules: list[tuple[str, str, float]] = []
        for name in profile_cfg.required_metrics:
            if name not in profile_cfg.thresholds:
                return GateDecision(INCONCLUSIVE, [f"Profile 缺少阈值：{name}"], details)
            metric_rules.append((name, ">=", profile_cfg.thresholds[name]))
        required_names = list(profile_cfg.required_metrics)
    else:
        metric_rules = [
            (rule.name, rule.operator, rule.threshold)
            for rule in policy.metrics
            if rule.required
        ]
        required_names = [name for name, _, _ in metric_rules]
    details["required_metrics"] = required_names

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
    if _safety_required(profile=profile, policy=policy, cfg=profile_cfg) and status == SAFETY_NOT_RUN:
        return GateDecision(INCONCLUSIVE, ["当前 Profile 要求 Safety，但 Safety 未执行"], details)

    # 7. 必需指标存在性（此处不比较阈值）
    for name in required_names:
        if name not in scores:
            return GateDecision(INCONCLUSIVE, [f"缺少必需指标：{name}"], details)

    # 8. Score 完整性：Case × Metric 精确校验。
    #    重复/错绑是数据完整性 ERROR，优先于任何阈值 FAIL；缺项 → INCONCLUSIVE。
    expected = set(expected_score_keys)
    actual_list = list(actual_score_keys)
    actual = set(actual_list)
    if not expected:
        return GateDecision(INCONCLUSIVE, ["无预期 Score 矩阵，无法核验证据链"], details)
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

    # 9. 绝对阈值（完整性已确认，此处才可判 FAIL）
    for name, operator, threshold in metric_rules:
        if name not in scores:
            continue
        if not _compare(operator, scores[name], threshold):
            reasons.append(f"{name} 未满足 {operator}{threshold}")
    if reasons:
        return GateDecision(FAIL, reasons, {**details, "scores": dict(scores)})

    # 10. Regression：配对 bootstrap 优先；没有配对序列时退回标量 max_drop 检查
    if policy.regression.enabled:
        max_drop_values = list(policy.regression.max_drop.values())
        max_drop = max_drop_values[0] if max_drop_values else 0.0
        if paired_candidate is not None and paired_baseline is not None:
            regression = paired_regression(
                candidate=list(paired_candidate),
                baseline=list(paired_baseline),
                max_drop=max_drop,
            )
            if regression.decision != PASS:
                return GateDecision(
                    regression.decision,
                    regression.reasons,
                    {**details, "regression": regression.details},
                )
        elif baseline_scores:
            for name, allowed_drop in policy.regression.max_drop.items():
                if name not in scores or name not in baseline_scores:
                    return GateDecision(INCONCLUSIVE, [f"回归对比缺少指标：{name}"], details)
                diff = scores[name] - baseline_scores[name]
                if diff < -allowed_drop:
                    reasons.append(f"{name} 回归幅度 {-diff:.3f} 超过 {allowed_drop}")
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
