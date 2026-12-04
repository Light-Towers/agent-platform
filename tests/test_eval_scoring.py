from types import SimpleNamespace

from agent_server.evaluation.scoring import (
    compute_route_accuracy,
    load_golden,
    score_route_case,
)


def test_load_golden_skips_blank_lines(tmp_path):
    golden = tmp_path / "golden.jsonl"
    golden.write_text(
        '\n{"id":"1","question":"q1","expected_capability":"rag","expected_keywords":["a"]}\n\n',
        encoding="utf-8",
    )
    assert load_golden(golden) == [
        {"id": "1", "question": "q1", "expected_capability": "rag", "expected_keywords": ["a"]}
    ]


def test_score_route_case_keeps_expected_and_predicted():
    item = {"id": "1", "question": "q1", "expected_capability": "rag", "expected_keywords": ["a"]}
    hit = score_route_case(item, SimpleNamespace(capability="rag", reason="matched"))
    miss = score_route_case(item, SimpleNamespace(capability="sql", reason="missed"))

    assert hit["capability_ok"] is True
    assert hit["expected"] == "rag"
    assert hit["predicted"] == "rag"
    assert hit["reason"] == "matched"
    assert miss["capability_ok"] is False
    assert miss["predicted"] == "sql"


def test_compute_route_accuracy_handles_empty_and_partial():
    assert compute_route_accuracy([]) == (0, 0, 0.0)
    assert compute_route_accuracy([{"capability_ok": True}, {"capability_ok": False}]) == (1, 2, 0.5)
