"""V1 Coverage Validator：Run 固化 expected set vs 实际 Case 集合的独立复核。"""

from agent_server.api.evaluation_service import validate_run_coverage
from agent_server.evaluation.scoring import expected_case_ids_hash


def _run(case_ids, *, status="COMPLETED", with_hash=True):
    ids = sorted(set(case_ids))
    meta = {"expected_case_ids": ids}
    if with_hash:
        meta["expected_case_ids_hash"] = expected_case_ids_hash(ids)
    return {"run_status": status, "metadata_snapshot": meta}


def test_coverage_valid_when_sets_match():
    result = validate_run_coverage(_run(["1", "2"]), [
        {"dataset_item_id": "1", "case_status": "success"},
        {"dataset_item_id": "2", "case_status": "success"},
    ])
    assert result["valid"] is True


def test_coverage_invalid_when_case_missing():
    result = validate_run_coverage(_run(["1", "2", "3"]), [
        {"dataset_item_id": "1", "case_status": "success"},
    ])
    assert result["valid"] is False
    assert result["missing_case_ids"] == ["2", "3"]


def test_coverage_invalid_on_unexpected_duplicate_error():
    result = validate_run_coverage(_run(["1"]), [
        {"dataset_item_id": "1", "case_status": "success"},
        {"dataset_item_id": "1", "case_status": "success"},
        {"dataset_item_id": "99", "case_status": "success"},
    ])
    assert result["valid"] is False
    assert result["duplicate_case_ids"] == ["1"]
    assert result["unexpected_case_ids"] == ["99"]


def test_coverage_invalid_when_run_not_completed_or_hash_mismatch():
    assert validate_run_coverage(_run(["1"], status="RUNNING"), [
        {"dataset_item_id": "1", "case_status": "success"},
    ])["valid"] is False
    # V1：hash 必填，缺失即 Coverage Invalid
    assert validate_run_coverage(_run(["1"], with_hash=False), [
        {"dataset_item_id": "1", "case_status": "success"},
    ])["valid"] is False


def test_coverage_invalid_when_case_skipped_or_unknown_status():
    """P1 反例：skipped / unknown 不得被当作已执行，Coverage 必须 fail-closed。"""
    for bad_status in ("skipped", "error", "CREATED", "weird"):
        result = validate_run_coverage(_run(["1", "2"]), [
            {"dataset_item_id": "1", "case_status": "success"},
            {"dataset_item_id": "2", "case_status": bad_status},
        ])
        assert result["valid"] is False, bad_status
        assert "2" in result["missing_case_ids"], bad_status
        assert "2" in result["non_success_case_ids"], bad_status


def test_coverage_invalid_on_duplicate_expected_ids():
    run = _run(["1", "2"])
    run["metadata_snapshot"]["expected_case_ids"] = ["1", "1", "2"]
    result = validate_run_coverage(run, [
        {"dataset_item_id": "1", "case_status": "success"},
        {"dataset_item_id": "2", "case_status": "success"},
    ])
    assert result["valid"] is False
    assert "duplicate" in result["reason"]
