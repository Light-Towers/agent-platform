import asyncio
import json
from contextlib import asynccontextmanager

import agent_server.api.evaluation_service as service
import pytest


class _FakePool:
    def __init__(self, *, row=None, rows=None):
        self.row = row
        self.rows = rows or []
        self.calls: list[tuple[str, tuple]] = []

    @asynccontextmanager
    async def connection(self):
        yield self

    async def execute(self, sql, params):
        self.calls.append((sql, params))
        return _Cursor(self.row, self.rows)


class _Cursor:
    def __init__(self, row, rows):
        self._row = row
        self._rows = rows

    async def fetchone(self):
        return self._row

    async def fetchall(self):
        return self._rows


def test_create_run_writes_snapshot_and_returns_row(monkeypatch):
    snapshot = {"capabilities": {"rag": "v1"}}
    pool = _FakePool(
        row={
            "id": "run-1",
            "run_status": "CREATED",
            "metadata_snapshot": json.dumps(snapshot, ensure_ascii=False, sort_keys=True),
        }
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    result = asyncio.run(
        service.create_run(
            tenant_id="admin",
            git_commit="abc123",
            dataset_sha256="sha",
            metadata_snapshot=snapshot,
        )
    )

    assert result["run_status"] == "CREATED"
    assert "INSERT INTO evaluation_runs" in pool.calls[0][0]
    assert "admin" in pool.calls[0][1]
    assert json.loads(result["metadata_snapshot"])["capabilities"] == {"rag": "v1"}


def test_create_run_insert_column_count_matches_values(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    asyncio.run(service.create_run(tenant_id="admin"))
    sql, args = pool.calls[0]
    columns = sql.split("INSERT INTO evaluation_runs (", 1)[1].split(")", 1)[0].split(", ")
    assert len(columns) == sql.count("%s") == len(args)


def test_record_score_uses_idempotent_key_and_metadata(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    asyncio.run(
        service.record_score(
            run_id="run-1",
            case_id="case-1",
            name="route_accuracy",
            value=1.0,
            score_id="score-1",
            metadata={"evaluation_run_id": "run-1"},
        )
    )

    sql, args = pool.calls[0]
    assert "ON CONFLICT (run_id, case_id, name, score_id)" in sql
    assert "score-1" in args
    assert json.loads(args[-1]) == {"evaluation_run_id": "run-1"}


def test_list_runs_includes_gate_decision(monkeypatch):
    # 现网 psycopg 返回 tuple；新列若不在字段表里会被 zip 截断，这里按真实形状守门。
    tuple_row = tuple(f"v{i}" for i in range(len(service._RUN_FIELDS))) + ("PASS",)
    pool = _FakePool(rows=[tuple_row])
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    rows = asyncio.run(service.list_runs(tenant_id="admin"))

    assert "gate_decision" in pool.calls[0][0]
    assert rows[0]["gate_decision"] == "PASS"


def test_external_ids_are_written_to_their_own_columns(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    asyncio.run(
        service.update_run_external_ids("run-1", experiment_id="exp-1", experiment_url="http://lf/exp/1")
    )
    asyncio.run(
        service.link_langfuse_ids(
            run_id="run-1", case_id="internal-1", trace_id="lf-trace-1", langfuse_score_id="lf-score-1"
        )
    )

    sqls = [sql for sql, _ in pool.calls]
    assert any("langfuse_experiment_id" in sql and "evaluation_runs" in sql for sql in sqls)
    assert any("evaluation_cases SET trace_id" in sql for sql in sqls)
    assert any("langfuse_score_id" in sql and "evaluation_scores" in sql for sql in sqls)
    assert any("lf-trace-1" in args for _, args in pool.calls)
    assert any("lf-score-1" in args for _, args in pool.calls)


def test_missing_pool_fails_closed(monkeypatch):
    monkeypatch.setattr(service, "get_pool", lambda: None)
    with pytest.raises(RuntimeError, match="连接池不可用"):
        asyncio.run(service.get_run("run-1"))
