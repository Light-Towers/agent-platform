"""P2 Release Gate 服务层守门：幂等、证据契约、判决、审批状态分离。"""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from agent_server.api import release_gate_service as service

POLICY_HASH = "test-policy-hash"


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


def _gate_row(decision="FAIL", compare_result_id="cmp-1", profile="router_quality_profile", reasons=None):
    return (
        "gate-1", "default", "release-1", "git", "sha256:img", profile,
        "sha", "eval-v1", "run-1", "base-1", compare_result_id, "staging", "dep-1",
        datetime.now(timezone.utc), "cfg-v1", "fp-1", decision,
        json.dumps(reasons or [], ensure_ascii=False, sort_keys=True),
        datetime.now(timezone.utc), datetime.now(timezone.utc),
    )


def _approval_row(state):
    return (
        "approval-1", "default", "gate-1", "server-admin", state, "reason", "hash",
        datetime.now(timezone.utc),
    )


def _evidence_rows(source_hash, *, include_safety=False, include_compare=True):
    specs = [
        ("RUN", "evaluation_runs"),
        ("RUN_GATE", "evaluation_gate_results"),
        ("METRIC", "evaluation_run_metrics"),
        ("SCORE", "evaluation_scores"),
        ("POLICY", "policy"),
        ("DEPLOYMENT", "deployment"),
    ]
    if include_safety:
        specs.append(("SAFETY", "evaluation_gate_results"))
    if include_compare:
        specs.append(("COMPARE", "evaluation_gate_results"))
    def _virtual_payload(etype: str):
        if etype == "POLICY":
            return {"policy_hash": POLICY_HASH, "regression_enabled": False, "baseline_required": False}
        if etype == "DEPLOYMENT":
            return {"deployment_id": "dep-1", "environment": "staging", "provenance": "VERIFIED"}
        return None

    rows = []
    for evidence_type, table in specs:
        payload = _virtual_payload(evidence_type)
        if payload is not None:
            digest = service.canonical_hash(payload)
            snapshot = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        else:
            digest, snapshot = source_hash, None
        rows.append((
            "e-" + evidence_type, "default", "gate-1", evidence_type, table,
            "cmp-1" if evidence_type == "COMPARE" else "ref-" + evidence_type,
            digest, None, snapshot,  # 9 列：末列 evidence_snapshot
        ))
    return rows


def test_virtual_evidence_hash_recheck_uses_snapshot(monkeypatch):
    """反例链：虚拟证据(POLICY)的快照 hash 被篡改 → verify 必须返回 False。"""
    payload = {"policy_hash": "abc", "version": "v1"}
    good_hash = service.canonical_hash(payload)
    row_good = (  # 9 元组，与 EVIDENCE_FIELDS 对齐（含 039 的 evidence_snapshot）
        "e-policy", "default", "gate-1", "POLICY", "policy", good_hash,
        good_hash, None, json.dumps(payload, sort_keys=True),
    )
    row_tampered = (
        "e-policy", "default", "gate-1", "POLICY", "policy", good_hash,
        good_hash, None, json.dumps({"policy_hash": "evil"}, sort_keys=True),
    )
    pool = _FakePool(responses=[_Cursor(rows=[row_good])])
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    assert asyncio.run(service.verify_gate_evidence_sources(gate_id="gate-1", tenant_id="default")) is True

    pool2 = _FakePool(responses=[_Cursor(rows=[row_tampered])])
    monkeypatch.setattr(service, "get_pool", lambda: pool2)
    assert asyncio.run(service.verify_gate_evidence_sources(gate_id="gate-1", tenant_id="default")) is False


def _trust_deployment(monkeypatch):
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(
            trusted_deployment_ids="dep-1",
            trusted_service_config_versions="cfg-v1",
            trusted_image_digests="sha256:img",
            trusted_deployment_registry=json.dumps({
                "dep-1": {
                    "image_digest": "sha256:img",
                    "service_config_version": "cfg-v1",
                    "environment": "staging",
                }
            }),
        ),
    )


def _trust_policy(monkeypatch, *, baseline_required=False):
    policy = SimpleNamespace(
        regression=SimpleNamespace(enabled=True, baseline_required=baseline_required)
    )
    monkeypatch.setattr(service, "load_policy", lambda path: (policy, POLICY_HASH))


def _decide_responses(*, gate_decision="PASS", run_gate_decision="FAIL", compare_decision="PASS", compare_detail=None):
    source_row = _gate_row("PASS")
    source_hash = service.canonical_hash(list(source_row))
    detail = compare_detail or {
        "comparison": True, "candidate_run_id": "run-1",
        "baseline_run_id": "base-1", "comparable": True,
    }
    return [
        _Cursor(row=_gate_row(gate_decision)),
        _Cursor(rows=_evidence_rows(source_hash)),
        _Cursor(row=source_row),
        _Cursor(row=source_row),
        _Cursor(row=source_row),
        _Cursor(row=source_row),
        _Cursor(row=source_row),
        _Cursor(row=("COMPLETED", "COMPLETE", "router_quality_profile")),
        _Cursor(row=(run_gate_decision, "{}")),
        _Cursor(row=("cmp-1", "run-1", json.dumps(detail))),
        _Cursor(row=("sha", "eval-v1", "router_quality_profile")),
        _Cursor(row=("sha", "eval-v1", "router_quality_profile")),
        _Cursor(row=(compare_decision, "{}")),
        _Cursor(rowcount=1),
        _Cursor(row=_gate_row("FAIL", reasons=["candidate RUN_GATE=PASS", "compare=PASS"])),
    ]


def test_decide_rejects_terminal_gate_write(monkeypatch):
    """反例链：Gate 已终态 → 底层 decide_update 必须拒绝重判。"""
    pool = _FakePool(responses=[_Cursor(rowcount=0)])
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    # 直接验证 SQL 保护：decide 的 UPDATE 带 decision='PENDING' 且 rowcount=0 时抛错。
    # 用 compute 的 monkeypatch 隔离，只测写回守卫。
    async def fake_compute(**kwargs):
        return {"decision": "PASS", "reasons": []}

    monkeypatch.setattr(service, "_compute_release_gate_decision", fake_compute)
    with pytest.raises(service.DataIntegrityError, match="终态"):
        asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))
    assert any("decision='PENDING'" in call[0] for call in pool.calls)


def test_decide_rejects_compare_evidence_field_mismatch(monkeypatch):
    source_row = _gate_row("PASS")
    source_hash = service.canonical_hash(list(source_row))
    rows = _evidence_rows(source_hash)
    rows = [
        (eid, tenant, gid, etype, etable, "cmp-2" if etype == "COMPARE" else evid,
         ehash, created, snapshot)
        for eid, tenant, gid, etype, etable, evid, ehash, created, snapshot in rows
    ]
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS")),
            _Cursor(rows=rows),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=("COMPLETED", "COMPLETE", "router_quality_profile")),
            _Cursor(row=_gate_row("PASS")),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    _trust_policy(monkeypatch)
    with pytest.raises(service.DataIntegrityError, match="COMPARE 证据与 Gate 字段不一致"):
        asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))


def test_replay_is_read_only_and_reports_mismatch(monkeypatch):
    source_row = _gate_row("FAIL")
    source_hash = service.canonical_hash(list(source_row))
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="")),
            _Cursor(rows=_evidence_rows(source_hash, include_compare=False)),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=("COMPLETED", "COMPLETE", "router_quality_profile")),
            _Cursor(row=("FAIL", "{}")),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    _trust_policy(monkeypatch)

    result = asyncio.run(service.replay_release_gate_decision(
        gate_id="gate-1", tenant_id="default"
    ))
    assert result["stored_decision"] == "PASS"
    assert result["replay_decision"] == "FAIL"
    assert result["matches"] is False
    assert result["verdict"] == "DECISION_MISMATCH"
    assert all("UPDATE" not in call[0] and "INSERT" not in call[0] for call in pool.calls)


def test_replay_fail_closed_when_virtual_evidence_snapshot_missing(monkeypatch):
    """反例链：历史 Gate 缺 evidence_snapshot → Replay 不得返回可信 MATCH。"""
    source_row = _gate_row("FAIL")
    source_hash = service.canonical_hash(list(source_row))
    # _evidence_rows 是 8 元组，POLICY 无第 9 列 snapshot → _row 映射为 None
    rows = _evidence_rows(source_hash, include_compare=False)
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="")),
            _Cursor(rows=rows),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    _trust_policy(monkeypatch)

    result = asyncio.run(service.replay_release_gate_decision(
        gate_id="gate-1", tenant_id="default"
    ))
    assert result["verdict"] != "MATCH"
    assert result["verdict"] in {"EVIDENCE_INVALID", "REPLAY_ERROR"}


def test_replay_current_config_change_does_not_affect_verdict(monkeypatch):
    source_row = _gate_row("FAIL")
    source_hash = service.canonical_hash(list(source_row))
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="")),
            _Cursor(rows=_evidence_rows(source_hash, include_compare=False)),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=("COMPLETED", "COMPLETE", "router_quality_profile")),
            _Cursor(row=("FAIL", "{}")),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)

    def _wrong_policy(_path):
        policy = SimpleNamespace(
            regression=SimpleNamespace(enabled=True, baseline_required=False)
        )
        return policy, "different-policy-hash"

    # R1：replay 只用历史快照，当前 policy/registry 变化不得影响历史判决复现。
    monkeypatch.setattr(service, "load_policy", _wrong_policy)
    monkeypatch.setattr(service, "deployment_provenance", lambda fields: ("UNVERIFIED", ["current registry changed"]))
    result = asyncio.run(service.replay_release_gate_decision(
        gate_id="gate-1", tenant_id="default"
    ))
    # 历史快照算出 FAIL（RUN_GATE 绑定 FAIL），stored=PASS → DECISION_MISMATCH；
    # 证明复算基于历史快照，而非当前 policy/registry（否则会是 POLICY_VERSION_MISMATCH / UNVERIFIED）。
    assert result["verdict"] == "DECISION_MISMATCH"
    assert result["replay_decision"] == "FAIL"
    assert all("UPDATE" not in call[0] and "INSERT" not in call[0] for call in pool.calls)


def test_replay_tampered_policy_snapshot_is_invalid(monkeypatch):
    """反例链：篡改历史 POLICY 快照 → Replay 不得返回可信 MATCH。"""
    source_row = _gate_row("FAIL")
    source_hash = service.canonical_hash(list(source_row))
    rows = _evidence_rows(source_hash, include_compare=False)
    tampered = []
    for row in rows:
        if row[3] == "POLICY":
            payload = json.loads(row[8])
            payload["baseline_required"] = True
            tampered.append(row[:8] + (json.dumps(payload, sort_keys=True),))
        else:
            tampered.append(row)
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="")),
            _Cursor(rows=tampered),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    result = asyncio.run(service.replay_release_gate_decision(
        gate_id="gate-1", tenant_id="default"
    ))
    assert result["verdict"] == "EVIDENCE_INVALID"
    assert result["matches"] is False


@pytest.mark.parametrize("enabled,baseline_required,expect_inconclusive", [
    (False, True, False),   # enabled=false → 不强制 baseline，PASS 保持
    (True, False, False),   # baseline_required=false → 不强制
    (True, True, True),     # 两者都 true → 缺 Compare 判 INCONCLUSIVE
])
def test_replay_uses_same_baseline_formula_as_decide(
    monkeypatch, enabled, baseline_required, expect_inconclusive
):
    """R1 公式一致性：Replay 必须复用 DECIDE 的 enabled AND baseline_required。"""
    source_row = _gate_row("PASS")
    source_hash = service.canonical_hash(list(source_row))
    rows = _evidence_rows(source_hash, include_compare=False)
    patched = []
    for row in rows:
        if row[3] == "POLICY":
            payload = {
                "policy_hash": POLICY_HASH,
                "regression_enabled": enabled,
                "baseline_required": baseline_required,
            }
            # 索引 6 是 evidence_hash（索引 5 是 evidence_id）；必须与新快照一致
            patched.append(row[:6] + (service.canonical_hash(payload),) + row[7:8] + (json.dumps(payload, sort_keys=True),))
        else:
            patched.append(row)
    # gate=PASS、RUN_GATE=PASS、无 Compare；gate 绑定 compare_result_id 为空
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="")),
            _Cursor(rows=patched),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=("COMPLETED", "COMPLETE", "router_quality_profile")),
            _Cursor(row=("PASS", "{}")),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    result = asyncio.run(service.replay_release_gate_decision(
        gate_id="gate-1", tenant_id="default"
    ))
    assert result["replay_decision"] != "", f"replay failed: verdict={result['verdict']}"
    if expect_inconclusive:
        assert result["replay_decision"] == "INCONCLUSIVE"
        assert result["verdict"] == "EVIDENCE_INVALID"
    else:
        assert result["replay_decision"] == "PASS"
        assert result["verdict"] == "MATCH"


def test_replay_unexpected_error_verdict(monkeypatch):
    async def _boom(**_kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(service, "_compute_release_gate_decision", _boom)
    result = asyncio.run(service.replay_release_gate_decision(
        gate_id="gate-1", tenant_id="default"
    ))
    assert result["verdict"] == "REPLAY_ERROR"
    assert result["matches"] is False
    assert "unexpected" not in str(result)


def test_canonical_hash_ignores_key_order_and_sensitive_fields():
    left = service.canonical_hash({"b": 2, "a": 1, "api_key": "secret"})
    right = service.canonical_hash({"a": 1, "b": 2, "token": "other"})
    assert left == right
    assert len(left) == 64


def test_create_release_gate_is_idempotent(monkeypatch):
    pool = _FakePool(responses=[_Cursor(row=None), _Cursor(row=_gate_row())])
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    gate = asyncio.run(
        service.create_release_gate(
            tenant_id="default", release_id="release-1", candidate_run_id="run-1"
        )
    )
    assert gate["id"] == "gate-1"
    assert len(pool.calls) == 2
    assert "ON CONFLICT" in pool.calls[1][0]


def test_create_release_gate_rejects_fingerprint_conflict(monkeypatch):
    pool = _FakePool(responses=[_Cursor(row=("old-gate",))])
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="候选指纹"):
        asyncio.run(
            service.create_release_gate(
                tenant_id="default", release_id="release-1",
                candidate_run_id="run-2", candidate_fingerprint="fp-2",
            )
        )


def test_decide_release_gate_takes_worst_of_run_gate_and_compare(monkeypatch):
    pool = _FakePool(responses=_decide_responses())
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    _trust_policy(monkeypatch)

    result = asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))
    assert result["decision"] == "FAIL"
    assert "compare=PASS" in result["reasons"]
    run_gate_queries = [
        call for call in pool.calls
        if "FROM evaluation_gate_results" in call[0] and "result_type='RUN_GATE'" in call[0]
    ]
    assert len(run_gate_queries) == 1
    assert "ref-RUN_GATE" in run_gate_queries[0][1]
    assert "ORDER BY" not in run_gate_queries[0][0]


def test_baseline_required_without_compare_is_inconclusive(monkeypatch):
    source_row = _gate_row("PASS")
    source_hash = service.canonical_hash(list(source_row))
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="")),
            _Cursor(rows=_evidence_rows(source_hash, include_compare=False)),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=("COMPLETED", "COMPLETE", "router_quality_profile")),
            _Cursor(row=("PASS", "{}")),
            _Cursor(rowcount=1),
            _Cursor(row=_gate_row("INCONCLUSIVE", compare_result_id="")),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    _trust_policy(monkeypatch, baseline_required=True)

    result = asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))
    assert result["decision"] == "INCONCLUSIVE"


def test_compare_binding_mismatch_is_rejected(monkeypatch):
    detail = {
        "comparison": True, "candidate_run_id": "other-run",
        "baseline_run_id": "base-1", "comparable": True,
    }
    pool = _FakePool(responses=_decide_responses(compare_detail=detail))
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    _trust_policy(monkeypatch)

    with pytest.raises(service.DataIntegrityError, match="Candidate Run"):
        asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))


def test_full_agent_profile_requires_safety_evidence(monkeypatch):
    source_row = _gate_row("PASS")
    source_hash = service.canonical_hash(list(source_row))
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="", profile="full_agent_profile")),
            _Cursor(rows=_evidence_rows(source_hash, include_compare=False)),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="SAFETY"):
        asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))


def test_full_agent_profile_passes_with_safety_evidence(monkeypatch):
    source_row = _gate_row("PASS")
    source_hash = service.canonical_hash(list(source_row))
    final_gate = _gate_row(
        "PASS", compare_result_id="", profile="full_agent_profile",
        reasons=["candidate RUN_GATE=PASS", "deployment_provenance=VERIFIED"],
    )
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS", compare_result_id="", profile="full_agent_profile")),
            _Cursor(rows=_evidence_rows(source_hash, include_safety=True, include_compare=False)),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=source_row),
            _Cursor(row=("COMPLETED", "COMPLETE", "full_agent_profile")),
            _Cursor(row=("PASS", json.dumps({"safety_status": "PASS"}))),
            _Cursor(rowcount=1),
            _Cursor(row=final_gate),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    _trust_deployment(monkeypatch)
    _trust_policy(monkeypatch)

    result = asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))
    assert result["decision"] == "PASS"


def test_add_evidence_rejects_missing_source_record(monkeypatch):
    pool = _FakePool(row=None)
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="证据不存在"):
        asyncio.run(
            service.add_evidence(
                gate_id="gate-1", tenant_id="default", evidence_type="RUN",
                evidence_table="evaluation_runs", evidence_id="missing",
            )
        )


def test_decide_rejects_evidence_hash_mismatch(monkeypatch):
    source_row = _gate_row("PASS")
    pool = _FakePool(
        responses=[
            _Cursor(row=_gate_row("PASS")),
            _Cursor(rows=[
                ("e1", "default", "gate-1", "RUN_GATE", "evaluation_gate_results", "run-1", "bad-hash", None)
            ]),
            _Cursor(row=source_row),
        ]
    )
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="hash"):
        asyncio.run(service.decide_release_gate(gate_id="gate-1", tenant_id="default"))
    assert len(pool.calls) == 3


def test_approval_cannot_mark_non_pass_gate_approved(monkeypatch):
    pool = _FakePool(row=_gate_row("FAIL"))
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError):
        asyncio.run(
            service.record_approval(
                gate_id="gate-1", tenant_id="default", actor="server-admin",
                state="APPROVED", reason="",
            )
        )
    assert len(pool.calls) == 1


def test_v1_rejects_risk_acceptance_even_on_fail_gate(monkeypatch):
    """V1: 历史 ACCEPTED_WITH_RISK 可读，但不得再新建风险接受审批。"""
    pool = _FakePool(row=_gate_row("FAIL"))
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    with pytest.raises(service.DataIntegrityError, match="V1 不再接受风险接受"):
        asyncio.run(
            service.record_approval(
                gate_id="gate-1", tenant_id="default", actor="server-admin",
                state="ACCEPTED_WITH_RISK", reason="known regression",
            )
        )


def test_evaluate_release_gate_idempotent_path_handles_db_tuples(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)

    async def fake_create(*, conn=None, **fields):
        return {"id": "gate-1", "profile": "router_quality_profile"}

    async def fake_fetchall(sql, params=(), conn=None):
        if "release_gate_evidence" in sql:
            return [("e1", "default", "gate-1", "RUN_GATE", "evaluation_gate_results", "g1", "hash", None)]
        return []

    async def fake_decide(*, gate_id, tenant_id, conn=None):
        return {"id": gate_id, "decision": "PASS"}

    monkeypatch.setattr(service, "create_release_gate", fake_create)
    monkeypatch.setattr(service, "_fetchall", fake_fetchall)
    monkeypatch.setattr(service, "decide_release_gate", fake_decide)

    result = asyncio.run(
        service.evaluate_release_gate(
            fields={
                "tenant_id": "default", "release_id": "release-1",
                "candidate_run_id": "run-1", "profile": "router_quality_profile",
            }
        )
    )
    assert result["decision"] == "PASS"


def test_deployment_provenance_rejects_missing_image_digest(monkeypatch):
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(
            trusted_deployment_ids="dep-1",
            trusted_service_config_versions="cfg-v1",
            trusted_image_digests="sha256:img",
            trusted_deployment_registry=json.dumps({
                "dep-1": {
                    "image_digest": "sha256:img",
                    "service_config_version": "cfg-v1",
                    "environment": "staging",
                }
            }),
        ),
    )
    status, reasons = service.deployment_provenance(fields={
        "deployment_id": "dep-1", "service_config_version": "cfg-v1",
        "environment": "staging", "image_digest": "",
    })
    assert status == "UNVERIFIED"
    assert any("image_digest 缺失" in reason for reason in reasons)


def test_candidate_fingerprint_includes_environment_and_policy():
    base = {"candidate_run_id": "run-1"}
    left = service._candidate_fingerprint({
        **base, "environment": "staging", "policy_hash": "p1",
    })
    right = service._candidate_fingerprint({
        **base, "environment": "production", "policy_hash": "p1",
    })
    another_policy = service._candidate_fingerprint({
        **base, "environment": "staging", "policy_hash": "p2",
    })
    assert len({left, right, another_policy}) == 3


def test_build_scorecard_sql_excludes_unverified_and_uses_deployment_key(monkeypatch):
    pool = _FakePool()
    monkeypatch.setattr(service, "get_pool", lambda: pool)
    asyncio.run(
        service.build_scorecard(
            tenant_id="default", scope_key="agent", environment="staging",
            profile="router_quality_profile",
            window_start=datetime.now(timezone.utc) - timedelta(days=1),
            window_end=datetime.now(timezone.utc),
        )
    )
    assert any("d.provenance='VERIFIED'" in sql for sql, _ in pool.calls)
    assert any("uq" not in sql and "service_config_version" in sql for sql, _ in pool.calls)


def test_environment_compare_returns_groups():
    card = {
        "scope_key": "agent", "profile": "router_quality_profile",
        "window_start": "2026-12-07T00:00:00Z", "window_end": "2026-12-07T01:00:00Z",
        "image_digest": "sha256:abc", "service_config_version": "cfg-v1",
    }
    result = service.compare_environment_scorecards([
        {**card, "environment": "staging"},
        {**card, "environment": "production"},
    ])
    assert result["comparable"] is True
    assert len(result["groups"]) == 1
    assert result["groups"][0]["comparable"] is True


def test_environment_compare_requires_same_scope_and_deployment():
    card = {
        "scope_key": "agent-a", "profile": "router_quality_profile",
        "window_start": "2026-12-07T00:00:00Z", "window_end": "2026-12-07T01:00:00Z",
        "image_digest": "sha256:abc", "service_config_version": "cfg-v1",
    }
    result = service.compare_environment_scorecards([
        {**card, "environment": "staging"},
        {**card, "environment": "production", "image_digest": "sha256:def"},
    ])
    assert result["comparable"] is False
