from agent_server.evaluation.gate import decide, paired_regression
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
