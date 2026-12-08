"""P0-2：评测服务层的 Case Score / Run Metric 分写与数据完整性门禁。"""

import asyncio
import json
from contextlib import asynccontextmanager

import agent_server.api.evaluation_service as service
import pytest


def _call_with(pool, fragment):
    for sql, args in pool.calls:
        if fragment in sql:
            return sql, args
    raise AssertionError(f"SQL not found: {fragment}")


class _Cursor:
    def __init__(self, row=None, rows=None, rowcount=1):
        self._row = row
        self._rows = rows if rows is not None else []
        self.rowcount = rowcount

    async def fetchone(self):
        return self._row

    async def fetchall(self):
        return self._rows


class _FakePool:
    def __init__(self, *, row=None, rows=None, rowcount=1, responses=None):
        self.row = row
        self.rows = rows
        self.rowcount = rowcount
        self.responses = list(responses or [])
        self.calls: list[tuple[str, tuple]] = []

    @asynccontextmanager
    async def connection(self):
        yield self

    @asynccontextmanager
    async def transaction(self):
        yield self

    async def execute(self, sql, params):
        self.calls.append((sql, params))
        if self.responses:
            return self.responses.pop(0)
        return _Cursor(self.row, self.rows, self.rowcount)


def test_mark_orphan_runs_only_reclaims_expired_leases(monkeypatch):
    pool = _FakePool(rowcount=2)
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    assert asyncio.run(service.mark_orphan_runs(tenant_id="admin")) == 2
    sql, _ = pool.calls[0]
    assert "lease_until IS NOT NULL AND lease_until < now()" in sql
    assert "worker_id=''" in sql


def test_acquire_and_renew_run_lease(monkeypatch):
    pool = _FakePool(rowcount=1)
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    assert asyncio.run(service.acquire_run_lease(
        run_id="run-1", tenant_id="admin", worker_id="pod-a"
    )) is True
    assert asyncio.run(service.renew_run_lease(
        run_id="run-1", tenant_id="admin", worker_id="pod-a"
    )) is True
    assert "worker_id=%s" in pool.calls[1][0]
    assert "lease_until" in pool.calls[1][0]


def test_update_run_metadata_rejects_terminal_run(monkeypatch):
    pool = _FakePool(row=("COMPLETED",))
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="终态 Run"):
        asyncio.run(service.update_run_metadata(
            "run-1", {"fingerprint": "x"}, tenant_id="admin"
        ))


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
    assert "evidence_status" in columns
    assert "PENDING" in args


def test_create_case_includes_forensic_snapshot_column(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    asyncio.run(
        service.create_case(
            tenant_id="admin", run_id="run-1", forensic_snapshot={"schema_version": "1"}
        )
    )
    sql, args = _call_with(pool, "INSERT INTO evaluation_cases")
    columns = sql.split("INSERT INTO evaluation_cases (", 1)[1].split(")", 1)[0].split(", ")
    assert "forensic_snapshot" in columns
    assert len(columns) == sql.count("%s") == len(args)
    assert json.loads(args[-1])["schema_version"] == "1"


def test_record_score_uses_case_metric_identity_and_rejects_nonfinite(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    asyncio.run(
        service.record_score(
            run_id="run-1",
            case_id="case-1",
            name="route_accuracy",
            value=1.0,
            metric_version="v1",
            metadata={"evaluation_run_id": "run-1"},
        )
    )

    sql, args = pool.calls[1]
    assert "ON CONFLICT (run_id, case_id, name, metric_version)" in sql
    assert "v1" in args
    assert json.loads(args[-1]) == {"evaluation_run_id": "run-1"}

    for bad in (float("nan"), float("inf"), None):
        with pytest.raises(service.DataIntegrityError):
            asyncio.run(
                service.record_score(
                    run_id="run-1", case_id="case-1", name="route_accuracy", value=bad
                )
            )
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.record_score(run_id="run-1", name="route_accuracy", value=1.0)
        )


def test_run_metric_write_rejects_bad_values_and_upserts(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    created = asyncio.run(
        service.create_run_metric(
            tenant_id="admin",
            run_id="run-1",
            name="route_accuracy",
            aggregate_value=0.8,
            sample_count=6,
            metric_version="v1",
            statistics={"matched": 5},
        )
    )
    assert created["name"] == "route_accuracy"
    sql, args = pool.calls[1]
    assert "ON CONFLICT (run_id, name, metric_version)" in sql
    assert "evaluation_run_metrics" in sql
    assert len(args) == len(service._METRIC_FIELDS)

    for bad in (float("nan"), float("-inf"), None):
        with pytest.raises(service.DataIntegrityError):
            asyncio.run(
                service.create_run_metric(
                    run_id="run-1", name="route_accuracy", aggregate_value=bad, metric_version="v1"
                )
            )
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.create_run_metric(
                run_id="run-1", name="route_accuracy", aggregate_value=1.0, sample_count=-1
            )
        )
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.create_run_metric(run_id="run-1", name="", aggregate_value=1.0)
        )

    asyncio.run(service.list_run_metrics(run_id="run-1", tenant_id="admin"))
    assert "tenant_id=%s" in pool.calls[-1][0]


def test_evidence_status_update_is_independent_and_validated(monkeypatch):
    pool = _FakePool(rowcount=1)
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    assert asyncio.run(
        service.update_evidence_status(
            run_id="run-1", status=service.EVIDENCE_PARTIAL, tenant_id="admin"
        )
    ) == 1
    assert "evidence_status" in _call_with(pool, "UPDATE evaluation_runs SET evidence_status")[0]
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(service.update_evidence_status(run_id="run-1", status="OK"))


def test_link_langfuse_ids_returns_real_count_and_rejects_bad_binding(monkeypatch):
    responses = [
        _Cursor(row=None),                       # Run 锁检查：非终态
        _Cursor(row=None),                       # 无已绑定 owner
        _Cursor(rows=[("internal-1", "")]),      # 恰好一条 Case Score
        _Cursor(rowcount=1),                     # case trace 更新
        _Cursor(rowcount=1),                     # score 更新
    ]
    pool = _FakePool(responses=responses)
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    assert asyncio.run(
        service.link_langfuse_ids(
            run_id="run-1",
            case_id="internal-1",
            trace_id="lf-trace-1",
            langfuse_score_id="lf-score-1",
        )
    ) == 1

    # 空关联
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.link_langfuse_ids(
                run_id="run-1", case_id="internal-1", trace_id="", langfuse_score_id=""
            )
        )

    # 错绑：外部 id 已属于别的 Case
    wrong = _FakePool(responses=[_Cursor(row=None), _Cursor(row=("other-case",))])
    monkeypatch.setattr(service, "get_pool", lambda: wrong)
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.link_langfuse_ids(
                run_id="run-1", case_id="internal-1", trace_id="", langfuse_score_id="lf-score-1"
            )
        )

    # 重复：目标 Case 已绑另一个外部 id
    dup = _FakePool(
        responses=[
            _Cursor(row=None),
            _Cursor(row=None),
            _Cursor(rows=[("internal-1", "lf-score-old")]),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: dup)
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.link_langfuse_ids(
                run_id="run-1", case_id="internal-1", trace_id="", langfuse_score_id="lf-score-1"
            )
        )

    # 实际更新 0 行（错租户/错 run）不得假绿
    zero = _FakePool(
        responses=[
            _Cursor(row=None),
            _Cursor(row=None),
            _Cursor(rows=[("internal-1", "")]),
            _Cursor(rowcount=0),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: zero)
    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.link_langfuse_ids(
                run_id="run-1",
                case_id="internal-1",
                tenant_id="other-tenant",
                trace_id="",
                langfuse_score_id="lf-score-1",
            )
        )


def test_link_langfuse_ids_rejects_terminal_run(monkeypatch):
    pool = _FakePool(row=("COMPLETED",))
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="终态 Run"):
        asyncio.run(
            service.link_langfuse_ids(
                run_id="run-1", case_id="internal-1", tenant_id="admin",
                trace_id="lf-trace-2", langfuse_score_id="lf-score-2",
            )
        )
    assert len(pool.calls) == 1
    assert "FOR UPDATE" in pool.calls[0][0]


def test_list_runs_includes_gate_decision_and_real_count(monkeypatch):
    # 现网 psycopg 返回 tuple；新列若不在字段表里会被 zip 截断，这里按真实形状守门。
    tuple_row = tuple(f"v{i}" for i in range(len(service._RUN_FIELDS))) + ("PASS",)
    pool = _FakePool(
        responses=[_Cursor(rows=[tuple_row]), _Cursor(row=(17,))]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    rows = asyncio.run(service.list_runs(tenant_id="admin"))

    assert "gate_decision" in pool.calls[0][0]
    assert rows[0]["gate_decision"] == "PASS"
    assert len(rows) == 1
    assert rows.total == 17
    assert "COUNT(*)" in pool.calls[1][0]


def test_external_ids_are_written_to_their_own_columns(monkeypatch):
    pool = _FakePool(
        responses=[
            _Cursor(row=None),  # update_run_external_ids: run select FOR UPDATE
            _Cursor(rowcount=1),  # update_run_external_ids: update
            _Cursor(row=None),  # link_langfuse_ids: run select FOR UPDATE
            _Cursor(row=None),  # link_langfuse_ids: owner
            _Cursor(rows=[("internal-1", "")]),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
        ]
    )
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


@pytest.mark.parametrize(
    "fn",
    [
        lambda: service.get_run(run_id="run-1", tenant_id="admin"),
        lambda: service.get_cases(run_id="run-1", tenant_id="admin"),
        lambda: service.get_scores(run_id="run-1", tenant_id="admin"),
        lambda: service.get_gate(run_id="run-1", tenant_id="admin"),
    ],
)
def test_detail_queries_require_and_apply_tenant_filter(monkeypatch, fn):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    asyncio.run(fn())
    assert "tenant_id=%s" in pool.calls[0][0]
    assert "admin" in pool.calls[0][1]


def test_missing_pool_fails_closed(monkeypatch):
    monkeypatch.setattr(service, "get_pool", lambda: None)
    with pytest.raises(RuntimeError, match="连接池不可用"):
        asyncio.run(service.get_run(run_id="run-1", tenant_id="admin"))


def test_set_baseline_switches_old_and_sets_new_in_transaction(monkeypatch):
    pool = _FakePool(
        responses=[
            _Cursor(rowcount=1),
            _Cursor(row=(1,), rowcount=1),
            _Cursor(rowcount=1),
            _Cursor(row=("run-1",), rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    asyncio.run(
        service.set_baseline(
            run_id="run-1",
            tenant_id="admin",
            dataset_sha256="sha",
            evaluator_version="v1",
            profile="router_quality_profile",
        )
    )
    assert "pg_advisory_xact_lock" in pool.calls[0][0]
    assert "evidence_status='COMPLETE'" in pool.calls[1][0]
    assert "run_status='COMPLETED'" in pool.calls[1][0]
    assert "result_type" in pool.calls[1][0]
    assert "='PASS'" in pool.calls[1][0]
    assert "is_baseline=false" in pool.calls[2][0]
    assert "is_baseline=true" in pool.calls[3][0]


def test_set_baseline_does_not_clear_old_when_target_invalid(monkeypatch):
    pool = _FakePool(
        responses=[_Cursor(rowcount=1), _Cursor(row=None, rowcount=0)]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.set_baseline(
                run_id="bad-run",
                tenant_id="admin",
                dataset_sha256="sha",
                evaluator_version="v1",
                profile="router_quality_profile",
            )
        )
    assert len(pool.calls) == 2
    assert not any("is_baseline=false" in sql for sql, _ in pool.calls)


def test_request_cancel_and_orphan_marking_use_status_guard(monkeypatch):
    pool = _FakePool(rowcount=1)
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    assert asyncio.run(service.request_cancel(run_id="run-1", tenant_id="admin")) == 1
    assert "cancel_requested=true" in pool.calls[0][0]
    assert "run_status = ANY" in pool.calls[0][0]

    assert asyncio.run(service.mark_orphan_runs(tenant_id="admin")) == 1
    assert "run_status='ERROR'" in pool.calls[1][0]


def test_list_case_scores_maps_rows(monkeypatch):
    pool = _FakePool(
        rows=[("1", "route_accuracy", 1.0, "v1", "db-score-1", "score-1", "lf-score-1", "LINKED")]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    rows = asyncio.run(service.list_case_scores(run_id="run-1", tenant_id="admin"))
    assert rows == [
        {
            "case_id": "1", "name": "route_accuracy", "value": 1.0, "metric_version": "v1",
            "row_id": "db-score-1", "score_id": "score-1",
            "langfuse_score_id": "lf-score-1", "persist_status": "LINKED",
        }
    ]


def test_update_run_fingerprints_writes_server_fields(monkeypatch):
    pool = _FakePool(rowcount=1)
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    updated = asyncio.run(
        service.update_run_fingerprints(
            run_id="run-1",
            tenant_id="admin",
            config_fingerprint="fp",
            policy_version="1",
            policy_hash="hash",
            evaluator_config_version="eval-v1",
            evaluator_version="route-exact-match.v1",
            agent_version="git-rev",
            image_digest="sha256:abc",
        )
    )
    assert updated == 1
    sql, args = _call_with(pool, "config_fingerprint=%s")
    assert "config_fingerprint=%s" in sql
    assert "evaluator_version=%s" in sql
    assert "fp" in args and "hash" in args and "sha256:abc" in args


def test_get_gate_reads_only_run_gate(monkeypatch):
    pool = _FakePool(
        row=("g1", "admin", "run-1", "1", "PASS", "{}", None, "RUN_GATE")
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    gate = asyncio.run(service.get_gate(run_id="run-1", tenant_id="admin"))
    assert gate["decision"] == "PASS"
    assert gate["result_type"] == "RUN_GATE"
    sql, args = pool.calls[0]
    assert "result_type=%s" in sql
    assert service.RUN_GATE in args
