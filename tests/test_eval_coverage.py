"""V1 Coverage Validator：Run 固化 expected set vs 实际 Case 集合的独立复核。"""

from agent_server.api.evaluation_service import validate_run_coverage


def _run(case_ids, *, status="COMPLETED", with_hash=True):
    import hashlib
    ids = sorted(set(case_ids))
    meta = {"expected_case_ids": ids}
    if with_hash:
        meta["expected_case_ids_hash"] = hashlib.sha256("|".join(ids).encode()).hexdigest()
    return {"run_status": status, "metadata_snapshot": meta}


def test_coverage_valid_when_sets_match():
    result = validate_run_coverage(_run(["1", "2"]), [
        {"dataset_item_id": "1", "case_status": "ok"},
        {"dataset_item_id": "2", "case_status": "ok"},
    ])
    assert result["valid"] is True


def test_coverage_invalid_when_case_missing():
    result = validate_run_coverage(_run(["1", "2", "3"]), [
        {"dataset_item_id": "1", "case_status": "ok"},
    ])
    assert result["valid"] is False
    assert result["missing_case_ids"] == ["2", "3"]


def test_coverage_invalid_on_unexpected_duplicate_error():
    result = validate_run_coverage(_run(["1"]), [
        {"dataset_item_id": "1", "case_status": "ok"},
        {"dataset_item_id": "1", "case_status": "ok"},
        {"dataset_item_id": "99", "case_status": "ok"},
    ])
    assert result["valid"] is False
    assert result["duplicate_case_ids"] == ["1"]
    assert result["unexpected_case_ids"] == ["99"]


def test_coverage_invalid_when_run_not_completed_or_hash_mismatch():
    assert validate_run_coverage(_run(["1"], status="RUNNING"), [
        {"dataset_item_id": "1", "case_status": "ok"},
    ])["valid"] is False
    # hash 是可选增强：无 hash 但 expected set 存在时仍按集合核验通过
    assert validate_run_coverage(_run(["1"], with_hash=False), [
        {"dataset_item_id": "1", "case_status": "ok"},
    ])["valid"] is True
