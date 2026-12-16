"""chat upload GC 的 advisory lock 必须显式绑定 bigint。"""

from __future__ import annotations

from pathlib import Path

_MAIN = (Path(__file__).resolve().parents[1] / "applications/agent_server/main.py").read_text(encoding="utf-8")


def test_chat_upload_gc_advisory_lock_is_bigint():
    assert "SELECT pg_try_advisory_xact_lock(%s::bigint)" in _MAIN
    assert 'SELECT pg_try_advisory_xact_lock(%s)", (lock_key,)' not in _MAIN
