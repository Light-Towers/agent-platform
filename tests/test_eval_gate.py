"""P0-4：质量门禁的证据链与反向故障注入矩阵。

所有 decide() 调用都显式提供完整证据链参数——Gate 已移除 Fail-Open 默认值，
任何"无证据直接 PASS"的旧用法在签名层就无法编译通过。
"""

import pytest
from agent_server.evaluation.gate import (
    EVIDENCE_COMPLETE,
    EVIDENCE_ERROR,
    EVIDENCE_PARTIAL,
    FULL_AGENT_PROFILE,
    ROUTER_QUALITY_PROFILE,
    SAFETY_ERROR,
    SAFETY_FAIL,
    SAFETY_NOT_RUN,
    SAFETY_PASS,
    decide,
    paired_regression,
)
from agent_server.evaluation.policy import GatePolicy, MetricRule, ProfileConfig, RegressionRule


def _policy(*, required: bool = True) -> GatePolicy:
    return GatePolicy(
        name="gate",
        version="1",
        metrics=[MetricRule(name="route_accuracy", operator=">=", threshold=0.8, required=required)],
    )


def _cases(n: int) -> list[dict]:
    return [{"case_status": "success"} for _ in range(n)]


def _keys(n: int) -> list[tuple[str, str, str]]:
    return [(f"case-{i}", "route_accuracy", "v1") for i in range(n)]


def _complete_decide(**overrides):
    """基线现场：6 Case、证据完整、Router Profile、Safety 明确 NOT_RUN。"""
    kwargs = dict(
        policy=_policy(),
        run_status="COMPLETED",
        cases=_cases(6),
        scores={"route_accuracy": 0.9},
        profile=ROUTER_QUALITY_PROFILE,
        safety_status=SAFETY_NOT_RUN,
        evidence_status=EVIDENCE_COMPLETE,
        expected_score_keys=_keys(6),
        actual_score_keys=_keys(6),
    )
    kwargs.update(overrides)
    return decide(**kwargs)


def test_gate_passes_only_with_complete_evidence_chain():
    result = _complete_decide()
    assert result.decision == "PASS"
    assert result.details["evidence_status"] == EVIDENCE_COMPLETE


def test_decide_requires_every_evidence_argument():
    """证据链字段是必填：少任何一个都在签名层 Fail Closed。"""
    base = dict(
        policy=_policy(), run_status="COMPLETED", cases=_cases(6),
        scores={"route_accuracy": 0.9},
    )
    for missing in ("profile", "safety_status", "evidence_status",
                    "expected_score_keys", "actual_score_keys"):
        kwargs = dict(base)
        kwargs.update(
            profile=ROUTER_QUALITY_PROFILE,
            safety_status=SAFETY_NOT_RUN,
            evidence_status=EVIDENCE_COMPLETE,
            expected_score_keys=_keys(6),
            actual_score_keys=_keys(6),
        )
        kwargs.pop(missing)
        with pytest.raises(TypeError):
            decide(**kwargs)


def test_unknown_evidence_and_safety_status_are_errors():
    assert _complete_decide(evidence_status="NOT_A_STATUS").decision == "ERROR"
    assert _complete_decide(safety_status="NOT_A_STATUS").decision == "ERROR"


def test_gate_is_inconclusive_when_samples_or_comparability_missing():
    few = _complete_decide(cases=_cases(4))
    incomparable = _complete_decide(comparable=False)
    assert few.decision == "INCONCLUSIVE"
    assert incomparable.decision == "INCONCLUSIVE"


def test_gate_fails_threshold_and_safety():
    low = _complete_decide(scores={"route_accuracy": 0.7})
    unsafe = _complete_decide(safety_status=SAFETY_FAIL)
    assert low.decision == "FAIL"
    assert unsafe.decision == "FAIL"


def test_gate_never_passes_error_or_incomplete_runs():
    error = _complete_decide(run_status="ERROR")
    incomplete = _complete_decide(run_status="RUNNING")
    assert error.decision == "ERROR"
    assert incomplete.decision == "INCOMPLETE"


def test_paired_regression_needs_five_pairs_and_detects_drops():
    few = paired_regression(candidate=[1, 1, 1, 1], baseline=[1, 1, 1, 1], max_drop=0.01)
    stable = paired_regression(candidate=[1] * 6, baseline=[1] * 6, max_drop=0.01)
    dropped = paired_regression(candidate=[0.8] * 6, baseline=[1] * 6, max_drop=0.01)
    assert few.decision == "INCONCLUSIVE"
    assert stable.decision == "PASS"
    assert dropped.decision == "FAIL"


def test_router_profile_allows_pass_when_safety_not_run():
    result = _complete_decide()
    assert result.decision == "PASS"
    assert result.details["profile"] == ROUTER_QUALITY_PROFILE
    assert result.details["safety_status"] == SAFETY_NOT_RUN


def test_full_agent_profile_inconclusive_when_safety_not_run():
    result = _complete_decide(profile=FULL_AGENT_PROFILE)
    assert result.decision == "INCONCLUSIVE"


def test_safety_fail_and_error_always_block_regardless_of_profile():
    assert _complete_decide(safety_status=SAFETY_FAIL).decision == "FAIL"
    assert _complete_decide(safety_status=SAFETY_ERROR).decision == "ERROR"
    assert _complete_decide(profile=FULL_AGENT_PROFILE, safety_status=SAFETY_FAIL).decision == "FAIL"


def test_evidence_incomplete_never_passes():
    assert _complete_decide(evidence_status=EVIDENCE_PARTIAL).decision == "INCONCLUSIVE"
    assert _complete_decide(evidence_status="PENDING").decision == "INCONCLUSIVE"
    assert _complete_decide(evidence_status=EVIDENCE_ERROR).decision == "ERROR"


def test_score_completeness_is_case_by_metric():
    missing = _complete_decide(actual_score_keys=_keys(5))
    assert missing.decision == "INCONCLUSIVE"
    assert missing.details["missing"] == [["case-5", "route_accuracy", "v1"]]

    duplicated = _complete_decide(actual_score_keys=_keys(6) + [_keys(6)[0]])
    assert duplicated.decision == "ERROR"

    misbound = _complete_decide(actual_score_keys=_keys(5) + [("case-99", "route_accuracy", "v1")])
    assert misbound.decision == "ERROR"


def test_data_integrity_error_beats_threshold_fail():
    """阈值不满足 + 同一 Case×Metric 重复 → 必须先判数据完整性 ERROR。"""
    result = _complete_decide(
        scores={"route_accuracy": 0.7},
        actual_score_keys=_keys(6) + [_keys(6)[0]],
    )
    assert result.decision == "ERROR"


def test_empty_expected_score_matrix_is_inconclusive():
    result = _complete_decide(expected_score_keys=[], actual_score_keys=[])
    assert result.decision == "INCONCLUSIVE"


def test_safety_pass_with_real_evaluator_allows_full_profile():
    result = _complete_decide(profile=FULL_AGENT_PROFILE, safety_status=SAFETY_PASS)
    assert result.decision == "PASS"


def test_profile_config_controls_threshold_and_required_metrics():
    policy = GatePolicy(
        name="gate",
        version="2",
        metrics=[MetricRule(name="route_accuracy", operator=">=", threshold=0.8, required=True)],
        profiles={
            ROUTER_QUALITY_PROFILE: ProfileConfig(
                required_metrics=["route_accuracy"],
                thresholds={"route_accuracy": 0.95},
                safety_required=False,
            )
        },
    )
    result = _complete_decide(policy=policy, scores={"route_accuracy": 0.9})
    assert result.decision == "FAIL"


def test_unknown_profile_is_inconclusive():
    result = _complete_decide(profile="not_a_profile")
    assert result.decision == "INCONCLUSIVE"


def test_baseline_required_without_baseline_is_inconclusive():
    policy = GatePolicy(
        name="gate",
        version="2",
        metrics=[MetricRule(name="route_accuracy", operator=">=", threshold=0.8, required=True)],
        regression=RegressionRule(
            enabled=True,
            baseline_required=True,
            max_drop={"route_accuracy": 0.05},
        ),
    )
    result = _complete_decide(policy=policy)
    assert result.decision == "INCONCLUSIVE"
    assert result.details["regression_status"] == "NOT_RUN"


def test_paired_regression_fails_significant_drop():
    policy = GatePolicy(
        name="gate",
        version="2",
        metrics=[MetricRule(name="route_accuracy", operator=">=", threshold=0.8, required=True)],
        regression=RegressionRule(enabled=True, max_drop={"route_accuracy": 0.01}),
    )
    result = _complete_decide(
        policy=policy,
        paired_candidate=[0.8] * 6,
        paired_baseline=[1.0] * 6,
    )
    assert result.decision == "FAIL"
    assert result.details["regression"]
