import json

from agent_server.evaluation.policy import load_policy, reset_policy_cache


def _write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_load_policy_reads_version_and_hash(tmp_path):
    reset_policy_cache()
    path = tmp_path / "gate.json"
    _write(path, {"name": "gate", "version": "1", "metrics": []})

    policy, digest = load_policy(path)
    assert policy.version == "1"
    assert policy.execution.require_complete is True
    assert len(digest) == 8


def test_load_policy_falls_back_to_last_good_on_bad_json(tmp_path):
    reset_policy_cache()
    path = tmp_path / "gate.json"
    _write(path, {"name": "gate", "version": "2", "metrics": []})
    good, good_digest = load_policy(path)

    path.write_text("{not json", encoding="utf-8")
    fallback, fallback_digest = load_policy(path)

    assert fallback.version == good.version
    assert fallback_digest == good_digest


def test_load_policy_fails_closed_without_last_good(tmp_path):
    reset_policy_cache()
    path = tmp_path / "missing.json"
    path.write_text("{not json", encoding="utf-8")
    try:
        load_policy(path)
    except json.JSONDecodeError:
        return
    raise AssertionError("坏配置且无上一版时应 fail-closed")
