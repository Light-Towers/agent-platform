"""replay CLI 必须走当前唯一有效的 Bearer 通道。"""

from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = (_ROOT / "scripts/release_gate_replay_check.py").read_text(encoding="utf-8")


def test_replay_script_uses_bearer_not_retired_api_key_header():
    assert 'headers = {"Authorization": f"Bearer {api_key}"}' in _SCRIPT
    assert '"X-API-Key":' not in _SCRIPT
    assert "'X-API-Key':" not in _SCRIPT
