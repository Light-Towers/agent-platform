"""P3 Release Management 服务层守门：Gate 消费、状态机与幂等创建。"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest
from agent_server.api import evaluation_service as eval_service
from agent_server.api import release_gate_service as gate_service
from agent_server.api import release_service as service


class _Cursor:
    def __init__(self, row=None, rows=None, rowcount=1):
        self.row = row
        self.rows = rows or []
        self.rowcount = rowcount

    async def fetchone(self):
        return self.row

    async def fetchall(self):
        return self.rows


class _FakePool:
    def __init__(self, *, row=None, rows=None, responses=None, rowcount=1):
        self.row = row
        self.rows = rows
        self.responses = list(responses or [])
        self.rowcount = rowcount
        self.calls = []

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


def _artifact_row():
    return (
        "artifact-1", "default", "release-1", "git", "sha256:img", "cfg-v1",
        "hash-1", "manual", "admin", datetime.now(timezone.utc),
    )


def _bypass_cross_stage_checks(monkeypatch):
    async def noop(**kwargs):
        return None

    async def evidence_ok(**kwargs):
        return True

    monkeypatch.setattr(service, "_assert_artifact_matches_gate", noop)
    monkeypatch.setattr(gate_service, "verify_gate_evidence_sources", evidence_ok)

    import hashlib
    _ids = ["1", "2"]
    _h = hashlib.sha256("|".join(_ids).encode()).hexdigest()

    async def fake_get_run(**kwargs):
        return {"run_status": "COMPLETED", "metadata_snapshot": {"expected_case_ids": _ids, "expected_case_ids_hash": _h}}

    async def fake_get_cases(**kwargs):
        return [
            {"dataset_item_id": "1", "case_status": "ok"},
            {"dataset_item_id": "2", "case_status": "ok"},
        ]

    monkeypatch.setattr(eval_service, "get_run", fake_get_run)
    monkeypatch.setattr(eval_service, "get_cases", fake_get_cases)


def _artifact_row():
    return (
        "artifact-1", "default", "release-1", "git", "sha256:img", "cfg-v1",
        "hash-1", "manual", "admin", datetime.now(timezone.utc),
    )


def _release_row(status="DRAFT"):
    return (
        "release-row-1", "default", "release-1", "artifact-1", "staging", "gate-1",
        "", "fp-1", status, "", "admin", "", datetime.now(timezone.utc), None, None,
    )


def _gate(decision="PASS", decided_at=None):
    return {
        "id": "gate-1", "tenant_id": "default", "decision": decision,
        "candidate_fingerprint": "fp-1", "decided_at": decided_at,
    }


def _gate_row(decision="PASS", decided_at=None):
    now = datetime.now(timezone.utc)
    return (
        "gate-1", "default", "release-1", "git", "sha256:img", "router_quality_profile",
        "dataset", "eval-v1", "run-1", "base-1", "cmp-1", "staging", "dep-1",
        decided_at or now, "cfg-v1", "fp-1", decision, "[]", now, decided_at,
    )


async def _fake_get_gate(decision="PASS"):
    def _inner(**kwargs):
        return _gate(decision)
    return _inner


def test_as_utc_handles_time_boundaries():
    expected = datetime(2026, 12, 8, tzinfo=timezone.utc)
    assert service._as_utc("2026-12-08T00:00:00Z") == expected
    assert service._as_utc("2026-12-08T08:00:00+08:00") == expected
    assert service._as_utc("2026-12-08T00:00:00") == expected
    assert service._as_utc("invalid") is None


def test_assert_artifact_matches_gate_rejects_mismatch():
    gate = {
        "release_id": "release-1", "environment": "staging",
        "candidate_git_rev": "git-a", "image_digest": "sha256:a",
        "service_config_version": "cfg-a",
    }
    with pytest.raises(service.DataIntegrityError, match="Artifact 与 P2 Gate Candidate"):
        asyncio.run(
            service._assert_artifact_matches_gate(
                gate=gate, artifact=None, conn=None, release_id="release-1",
                environment="staging", git_rev="git-b", image_digest="sha256:a",
                config_version="cfg-a",
            )
        )


def test_assert_artifact_matches_gate_rejects_missing_identity_field():
    gate = {
        "release_id": "release-1", "environment": "",
        "candidate_git_rev": "git-a", "image_digest": "sha256:a",
        "service_config_version": "cfg-a",
    }
    with pytest.raises(service.DataIntegrityError, match="身份字段缺失"):
        asyncio.run(
            service._assert_artifact_matches_gate(
                gate=gate, artifact=None, conn=None, release_id="release-1",
                environment="staging", git_rev="git-a", image_digest="sha256:a",
                config_version="cfg-a",
            )
        )


def test_validate_blocks_when_evidence_source_changed(monkeypatch):
    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("DRAFT")),
            _Cursor(row=_gate_row("PASS", datetime.now(timezone.utc))),
            _Cursor(row=_artifact_row()),
            _Cursor(row=("approval-1", "APPROVED", "admin", "", datetime.now(timezone.utc), "hash")),
            _Cursor(rows=[]),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    async def noop(**kwargs):
        return None

    async def broken(**kwargs):
        return False

    monkeypatch.setattr(service, "_assert_artifact_matches_gate", noop)
    monkeypatch.setattr(gate_service, "verify_gate_evidence_sources", broken)
    monkeypatch.setattr(gate_service, "canonical_hash", lambda payload: "hash")

    async def fake_get_gate(**kwargs):
        return _gate("PASS")
    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    result = asyncio.run(
        service.validate_release(release_id="release-row-1", tenant_id="default", actor="admin")
    )
    assert result["status"] == "BLOCKED"
    assert result["status_reason"] == "evidence source changed"


def test_create_release_is_idempotent_and_binds_gate_fingerprint(monkeypatch):
    _bypass_cross_stage_checks(monkeypatch)
    pool = _FakePool(
        responses=[
            _Cursor(rowcount=1),
            _Cursor(row=_gate_row("PASS", datetime.now(timezone.utc))),
            _Cursor(row=None),
            _Cursor(row=_artifact_row()),
            _Cursor(row=_release_row()),
            _Cursor(rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    async def fake_get_gate(**kwargs):
        return _gate()
    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    release = asyncio.run(
        service.create_release(
            tenant_id="default", release_id="release-1", environment="staging",
            gate_id="gate-1", git_rev="git", image_digest="sha256:img",
            config_version="cfg-v1", actor="admin",
        )
    )
    assert release["id"] == "release-row-1"
    assert any("WHERE tenant_id=%s AND release_id=%s AND environment=%s" in sql for sql, _ in pool.calls)
    assert not any("ON CONFLICT" in sql for sql, _ in pool.calls)
    assert any("pg_advisory_xact_lock" in sql for sql, _ in pool.calls)
    assert any("RELEASE_CREATED" in str(params) for _, params in pool.calls)


def test_create_release_rejects_same_key_different_artifact(monkeypatch):
    _bypass_cross_stage_checks(monkeypatch)
    pool = _FakePool(
        responses=[
            _Cursor(rowcount=1),
            _Cursor(row=_gate_row("PASS", datetime.now(timezone.utc))),
            _Cursor(row=_release_row()),
            _Cursor(row=_artifact_row()),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    async def fake_get_gate(**kwargs):
        return _gate()
    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    with pytest.raises(service.DataIntegrityError, match="Artifact/Gate 不同"):
        asyncio.run(
            service.create_release(
                tenant_id="default", release_id="release-1", environment="staging",
                gate_id="gate-1", git_rev="other-git", image_digest="other-image",
                config_version="other-config", actor="admin",
            )
        )


def test_record_deployment_result_uses_business_id_and_rowcount(monkeypatch):
    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("DEPLOYING")),
            _Cursor(row=("sha256:img", "cfg-v1")),
            _Cursor(row=None),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    result = asyncio.run(
        service.record_deployment_result(
            release_id="release-row-1", tenant_id="default",
            deployment_id="business-dep-1", success=True,
            detail={"image_digest": "sha256:img", "config_version": "cfg-v1"}, actor="admin",
        )
    )
    assert result["status"] == "DEPLOYED"
    assert any(
        "deployment_id=%s" in sql and "AND status IN ('INTENTED','IN_PROGRESS')" in sql
        for sql, _ in pool.calls
    )


def test_duplicate_conflicting_deployment_result_rejected(monkeypatch):
    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("DEPLOYED")),
            _Cursor(row=("sha256:img", "cfg-v1")),
            _Cursor(row=("SUCCEEDED", '{"ok": true}')),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="不一致"):
        asyncio.run(
            service.record_deployment_result(
                release_id="release-row-1", tenant_id="default",
                deployment_id="business-dep-1", success=False, detail={"ok": False}, actor="admin",
            )
        )


@pytest.mark.parametrize(
    "status",
    ["AUTHORIZED", "DEPLOYING", "DEPLOYED", "FAILED", "ROLLING_BACK", "ROLLED_BACK", "CANCELLED"],
)
def test_validate_release_rejects_non_validatable_states(monkeypatch, status):
    pool = _FakePool(row=_release_row(status))
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="不允许重新 Validate"):
        asyncio.run(
            service.validate_release(
                release_id="release-row-1", tenant_id="default", actor="admin"
            )
        )
    assert len(pool.calls) == 1


def test_validate_release_ready_when_gate_pass_and_approval(monkeypatch):
    _bypass_cross_stage_checks(monkeypatch)
    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("DRAFT")),
            _Cursor(row=_gate_row("PASS", datetime.now(timezone.utc))),
            _Cursor(row=_artifact_row()),
            _Cursor(row=("approval-1", "APPROVED", "admin", "", datetime.now(timezone.utc), "hash")),
            _Cursor(rows=[]),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    monkeypatch.setattr(gate_service, "canonical_hash", lambda payload: "hash")

    async def fake_get_gate(**kwargs):
        return _gate("PASS")
    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    result = asyncio.run(
        service.validate_release(release_id="release-row-1", tenant_id="default", actor="admin")
    )
    assert result["status"] == "READY"
    assert any("FOR UPDATE" in sql for sql, _ in pool.calls)


def test_validate_release_blocks_when_approval_predates_gate_decision(monkeypatch):
    _bypass_cross_stage_checks(monkeypatch)
    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("DRAFT")),
            _Cursor(row=_gate_row("PASS", "2026-12-08T01:00:00+00:00")),
            _Cursor(row=_artifact_row()),
            _Cursor(row=("approval-1", "APPROVED", "admin", "", "2026-12-08T00:00:00Z", "hash")),
            _Cursor(rows=[]),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    monkeypatch.setattr(gate_service, "canonical_hash", lambda payload: "hash")

    async def fake_get_gate(**kwargs):
        return _gate("PASS", decided_at="2026-12-08T01:00:00+00:00")
    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    result = asyncio.run(
        service.validate_release(release_id="release-row-1", tenant_id="default", actor="admin")
    )
    assert result["status"] == "BLOCKED"


def test_validate_release_blocks_when_gate_fail_without_risk(monkeypatch):
    _bypass_cross_stage_checks(monkeypatch)
    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("DRAFT")),
            _Cursor(row=_gate_row("FAIL", datetime.now(timezone.utc))),
            _Cursor(row=_artifact_row()),
            _Cursor(rows=[]),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    async def fake_get_gate(**kwargs):
        return _gate("FAIL")
    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    result = asyncio.run(
        service.validate_release(release_id="release-row-1", tenant_id="default", actor="admin")
    )
    assert result["status"] == "BLOCKED"


def test_authorize_revalidates_approval_version(monkeypatch):
    _bypass_cross_stage_checks(monkeypatch)
    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("READY")),
            _Cursor(row=_gate_row("PASS", datetime.now(timezone.utc))),
            _Cursor(row=_artifact_row()),
            _Cursor(row=("approval-new", "APPROVED", "admin", "", datetime.now(timezone.utc), "hash")),
            _Cursor(rows=[]),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    monkeypatch.setattr(gate_service, "canonical_hash", lambda payload: "hash")

    async def fake_get_gate(**kwargs):
        return _gate("PASS")
    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    with pytest.raises(service.DataIntegrityError, match="Approval 已变化"):
        asyncio.run(
            service.authorize_release(
                release_id="release-row-1", tenant_id="default", actor="admin", reason=""
            )
        )


def test_authorize_requires_ready(monkeypatch):
    pool = _FakePool(row=_release_row("BLOCKED"))
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="READY"):
        asyncio.run(
            service.authorize_release(
                release_id="release-row-1", tenant_id="default", actor="admin", reason=""
            )
        )


def test_validate_blocks_when_coverage_invalid(monkeypatch):
    """反例链：Run Case 缺失 → Coverage Validator → Release 不得 READY。"""
    _bypass_cross_stage_checks(monkeypatch)

    import hashlib
    _h3 = hashlib.sha256("|".join(["1", "2", "3"]).encode()).hexdigest()

    async def fake_get_run(**kwargs):
        return {"run_status": "COMPLETED", "metadata_snapshot": {"expected_case_ids": ["1", "2", "3"], "expected_case_ids_hash": _h3}}

    async def fake_get_cases(**kwargs):
        return [{"dataset_item_id": "1", "case_status": "ok"}]  # 缺 2、3

    monkeypatch.setattr(eval_service, "get_run", fake_get_run)
    monkeypatch.setattr(eval_service, "get_cases", fake_get_cases)

    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("DRAFT")),
            _Cursor(row=_gate_row("PASS", datetime.now(timezone.utc))),
            _Cursor(row=_artifact_row()),
            _Cursor(row=("approval-1", "APPROVED", "admin", "", datetime.now(timezone.utc), "hash")),
            _Cursor(rows=[]),
            _Cursor(rowcount=1),
            _Cursor(rowcount=1),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    monkeypatch.setattr(gate_service, "canonical_hash", lambda payload: "hash")

    async def fake_get_gate(**kwargs):
        return _gate("PASS")

    monkeypatch.setattr(gate_service, "get_release_gate", fake_get_gate)

    result = asyncio.run(
        service.validate_release(release_id="release-row-1", tenant_id="default", actor="admin")
    )
    assert result["status"] == "BLOCKED"
    assert "coverage invalid" in result["status_reason"]


def test_deploy_guard_rejects_after_gate_change(monkeypatch):
    """反例链：Authorize 后 Gate 变化 → Deploy 必须拒绝。"""
    _bypass_cross_stage_checks(monkeypatch)

    import hashlib
    _h1 = hashlib.sha256("1".encode()).hexdigest()

    async def fake_get_run(**kwargs):
        return {"run_status": "COMPLETED", "metadata_snapshot": {"expected_case_ids": ["1"], "expected_case_ids_hash": _h1}}

    async def fake_get_cases(**kwargs):
        return [{"dataset_item_id": "1", "case_status": "ok"}]

    monkeypatch.setattr(eval_service, "get_run", fake_get_run)
    monkeypatch.setattr(eval_service, "get_cases", fake_get_cases)

    pool = _FakePool(
        responses=[
            _Cursor(row=_release_row("AUTHORIZED")),
            _Cursor(row=_gate_row("FAIL", datetime.now(timezone.utc))),  # 授权后 Gate 变 FAIL
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    monkeypatch.setattr(gate_service, "canonical_hash", lambda payload: "hash")

    with pytest.raises(service.DataIntegrityError, match="Gate/Approval 证据校验失败|Deploy 前"):
        asyncio.run(
            service.start_deployment(
                release_id="release-row-1", tenant_id="default", actor="admin"
            )
        )
