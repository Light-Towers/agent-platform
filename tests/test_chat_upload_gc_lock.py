"""chat upload GC 的 advisory lock 必须是合法 bigint。"""

from __future__ import annotations

import re
from pathlib import Path

_MAIN = (Path(__file__).resolve().parents[1] / "applications/agent_server/main.py").read_text(encoding="utf-8")


def test_chat_upload_gc_advisory_lock_is_bigint():
    assert "SELECT pg_try_advisory_xact_lock(%s::bigint)" in _MAIN
    assert 'SELECT pg_try_advisory_xact_lock(%s)", (lock_key,)' not in _MAIN


def test_chat_upload_gc_lock_key_fits_bigint():
    match = re.search(r"lock_key\s*=\s*(0x[0-9A-Fa-f]+)", _MAIN)
    assert match is not None
    key = int(match.group(1), 16)
    assert 0 <= key <= 2**63 - 1
