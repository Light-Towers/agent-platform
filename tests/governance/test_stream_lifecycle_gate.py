"""P20 门禁自证：能咬住 API 层重复实现 SSE 生命周期。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("lint_architecture_p20", _ROOT / "scripts/lint_architecture.py")
assert _spec and _spec.loader
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)
_stream_lifecycle_violations = lint._stream_lifecycle_violations


def _root_with(tmp_path, rel: str, text: str):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    (tmp_path / "applications/agent_server/api/query_router.py").write_text(
        "from agent_runtime.stream_lifecycle import guarded_task_stream\n",
        encoding="utf-8",
    )
    return tmp_path


def test_gate_bites_local_lifecycle_definition(tmp_path):
    root = _root_with(
        tmp_path,
        "applications/agent_server/api/leak.py",
        "async def _guarded_task_stream(body):\n    yield body\n",
    )
    violations = _stream_lifecycle_violations(root)
    assert any("leak.py" in v for v in violations)


def test_gate_bites_missing_assembly(tmp_path):
    path = tmp_path / "applications/agent_server/api/query_router.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("pass\n", encoding="utf-8")
    violations = _stream_lifecycle_violations(tmp_path)
    assert any("未装配 agent_runtime.stream_lifecycle" in v for v in violations)
