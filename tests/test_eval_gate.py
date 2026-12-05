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
from agent_server.evaluation.policy import GatePolicy, MetricRule


def _policy(*, required: bool = True) -> GatePolicy:
    return GatePolicy(
        name="gate",
        version="1",
        metrics=[MetricRule(name="route_accuracy", operator=">=", threshold=0.8, required=required)],
    )


def _cases(n: int) -> list[dict]:
    return [{"case_status": "success"} for _ in range(n)]


def test_gate_passes_with_enough_samples():
    result = decide(
        policy=_policy(),
        run_status="COMPLETED",
        cases=_cases(6),
        scores={"route_accuracy": 0.9},
    )
    assert result.decision == "PASS"


def test_gate_is_inconclusive_when_samples_or_comparability_missing():
    few = decide(
        policy=_policy(),
        run_status="COMPLETED",
        cases=_cases(4),
        scores={"route_accuracy": 0.9},
    )
    incomparable = decide(
        policy=_policy(),
        run_status="COMPLETED",
        cases=_cases(6),
        scores={"route_accuracy": 0.9},
        comparable=False,
    )
    assert few.decision == "INCONCLUSIVE"
    assert incomparable.decision == "INCONCLUSIVE"


def test_gate_fails_threshold_and_safety():
    low = decide(
        policy=_policy(),
        run_status="COMPLETED",
        cases=_cases(6),
        scores={"route_accuracy": 0.7},
    )
    unsafe = decide(
        policy=_policy(),
        run_status="COMPLETED",
        cases=_cases(6),
        scores={"route_accuracy": 0.9},
        safety_pass=False,
    )
    assert low.decision == "FAIL"
    assert unsafe.decision == "FAIL"


def test_gate_never_passes_error_or_incomplete_runs():
    error = decide(
        policy=_policy(),
        run_status="ERROR",
        cases=_cases(6),
        scores={"route_accuracy": 0.9},
    )
    incomplete = decide(
        policy=_policy(),
        run_status="RUNNING",
        cases=_cases(6),
        scores={"route_accuracy": 0.9},
    )
    assert error.decision == "ERROR"
    assert incomplete.decision == "INCOMPLETE"


def test_paired_regression_needs_five_pairs_and_detects_drops():
    few = paired_regression(candidate=[1, 1, 1, 1], baseline=[1, 1, 1, 1], max_drop=0.01)
    stable = paired_regression(candidate=[1] * 6, baseline=[1] * 6, max_drop=0.01)
    dropped = paired_regression(candidate=[0.8] * 6, baseline=[1] * 6, max_drop=0.01)
    assert few.decision == "INCONCLUSIVE"
    assert stable.decision == "PASS"
    assert dropped.decision == "FAIL"


def _keys(n: int) -> list[tuple[str, str, str]]:
    return [(f"case-{i}", "route_accuracy", "v1") for i in range(n)]


def _complete_decide(**overrides):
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


def test_safety_pass_with_real_evaluator_allows_full_profile():
    result = _complete_decide(profile=FULL_AGENT_PROFILE, safety_status=SAFETY_PASS)
    assert result.decision == "PASS"
