# -*- coding: utf-8 -*-
"""P2 Release Gate / Scorecard / Approval 服务层。

只聚合 P0/P1 已有证据，不重新评分、不执行发布。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from agent_core.logging import get_logger
from agent_runtime.db import get_pool

logger = get_logger(__name__)

GATE_FIELDS = (
    "id", "tenant_id", "release_id", "candidate_git_rev", "image_digest", "profile",
    "dataset_sha256", "evaluator_version", "candidate_run_id", "baseline_run_id",
    "compare_result_id", "environment", "deployment_id", "deployment_timestamp",
    "service_config_version", "candidate_fingerprint", "decision", "reasons",
    "created_at", "decided_at",
)
EVIDENCE_FIELDS = (
    "id", "tenant_id", "gate_id", "evidence_type", "evidence_table", "evidence_id",
    "evidence_hash", "created_at",
)
SCORECARD_FIELDS = (
    "id", "tenant_id", "scope_key", "environment", "profile", "deployment_id",
    "image_digest", "service_config_version", "window_start", "window_end",
    "snapshot", "source_run_ids", "computed_at",
)
APPROVAL_FIELDS = (
    "id", "tenant_id", "gate_id", "actor", "state", "reason", "evidence_hash", "created_at",
)

EVIDENCE_TABLES = frozenset(
    {"evaluation_runs", "evaluation_gate_results", "evaluation_scores", "evaluation_run_metrics"}
)
APPROVAL_STATES = frozenset({"PENDING", "APPROVED", "REJECTED", "ACCEPTED_WITH_RISK"})
_DECISION_RANK = {"PASS": 3, "FAIL": 2, "INCONCLUSIVE": 1, "ERROR": 0, "PENDING": 4}


class DataIntegrityError(RuntimeError):
    """证据不完整、引用不存在或状态不合法。"""


def _new_id() -> str:
    return uuid.uuid4().hex


def _dump(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )


def _load(value: Any, default: Any) -> Any:
    if not value:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _row(row, fields):
    if row is None:
        return None
    data = dict(zip(fields, tuple(row)))
    for key in ("reasons", "snapshot", "source_run_ids"):
        if key in data:
            data[key] = _load(data[key], [] if key != "snapshot" else {})
    return data


def canonical_hash(payload: Any) -> str:
    """规范化 JSON SHA-256；密钥类字段一律剔除。"""
    forbidden = ("key", "token", "secret", "password", "credential")

    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                str(k): clean(v)
                for k, v in value.items()
                if not any(word in str(k).lower() for word in forbidden)
            }
        if isinstance(value, (list, tuple)):
            return [clean(v) for v in value]
        return value

    raw = _dump(clean(payload)).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _pool():
    pool = get_pool()
    if pool is None:
        raise RuntimeError("连接池不可用")
    return pool


async def _fetchone(sql: str, params: tuple[Any, ...] = ()):
    async with _pool().connection() as conn:
        cursor = await conn.execute(sql, params)
        return await cursor.fetchone()


async def _fetchall(sql: str, params: tuple[Any, ...] = ()):
    async with _pool().connection() as conn:
        cursor = await conn.execute(sql, params)
        return await cursor.fetchall()


async def _execute(sql: str, params: tuple[Any, ...] = ()) -> int:
    async with _pool().connection() as conn:
        cursor = await conn.execute(sql, params)
        return int(cursor.rowcount or 0)


def _candidate_fingerprint(fields: dict[str, Any]) -> str:
    return canonical_hash(
        {
            "candidate_git_rev": fields.get("candidate_git_rev", ""),
            "image_digest": fields.get("image_digest", ""),
            "dataset_sha256": fields.get("dataset_sha256", ""),
            "evaluator_version": fields.get("evaluator_version", ""),
            "candidate_run_id": fields.get("candidate_run_id", ""),
            "deployment_id": fields.get("deployment_id", ""),
            "service_config_version": fields.get("service_config_version", ""),
        }
    )


async def create_release_gate(**fields: Any) -> dict[str, Any]:
    tenant = fields.get("tenant_id", "")
    release_id = fields["release_id"]
    profile = fields.get("profile", "router_quality_profile")
    fingerprint = fields.get("candidate_fingerprint") or _candidate_fingerprint(fields)
    existing = await _fetchone(
        "SELECT * FROM release_gates "
        "WHERE tenant_id=%s AND release_id=%s AND profile=%s AND candidate_fingerprint=%s",
        (tenant, release_id, profile, fingerprint),
    )
    if existing is not None:
        return _row(existing, GATE_FIELDS)
    conflict = await _fetchone(
        "SELECT id FROM release_gates "
        "WHERE tenant_id=%s AND release_id=%s AND profile=%s AND candidate_fingerprint<>%s LIMIT 1",
        (tenant, release_id, profile, fingerprint),
    )
    if conflict is not None:
        raise DataIntegrityError("release_id 已绑定另一份候选指纹；请新建 release_id")

    values = (
        fields.get("id") or _new_id(), tenant, release_id,
        fields.get("candidate_git_rev", ""), fields.get("image_digest", ""), profile,
        fields.get("dataset_sha256", ""), fields.get("evaluator_version", ""),
        fields.get("candidate_run_id", ""), fields.get("baseline_run_id", ""),
        fields.get("compare_result_id", ""), fields.get("environment", "staging"),
        fields.get("deployment_id", ""), fields.get("deployment_timestamp"),
        fields.get("service_config_version", ""), fingerprint,
        "PENDING", _dump(fields.get("reasons", [])),
        datetime.now(timezone.utc), None,
    )
    columns = ", ".join(GATE_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    row = await _fetchone(
        f"INSERT INTO release_gates ({columns}) VALUES ({placeholders}) RETURNING *", values
    )
    return _row(row, GATE_FIELDS) or {"id": values[0], "decision": "PENDING"}


async def get_release_gate(*, gate_id: str, tenant_id: str) -> dict[str, Any] | None:
    row = await _fetchone(
        "SELECT * FROM release_gates WHERE id=%s AND tenant_id=%s", (gate_id, tenant_id)
    )
    return _row(row, GATE_FIELDS)


async def list_release_gates(
    *, tenant_id: str, limit: int = 50, offset: int = 0, environment: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    where = "WHERE tenant_id=%s AND (%s::text IS NULL OR environment=%s)"
    params: tuple[Any, ...] = (tenant_id, environment, environment)
    rows = await _fetchall(
        f"SELECT * FROM release_gates {where} ORDER BY created_at DESC LIMIT %s OFFSET %s",
        params + (min(max(limit, 1), 200), max(offset, 0)),
    )
    total_row = await _fetchone(f"SELECT COUNT(*) FROM release_gates {where}", params)
    return [_row(row, GATE_FIELDS) or {} for row in rows], int(total_row[0] if total_row else 0)


async def get_gate_result_id(*, run_id: str, tenant_id: str, result_type: str) -> str:
    row = await _fetchone(
        "SELECT id FROM evaluation_gate_results "
        "WHERE run_id=%s AND tenant_id=%s AND result_type=%s ORDER BY created_at DESC LIMIT 1",
        (run_id, tenant_id, result_type),
    )
    return str(row[0]) if row else ""


async def load_evidence_payload(*, evidence_table: str, evidence_id: str, tenant_id: str) -> Any:
    if evidence_table not in EVIDENCE_TABLES:
        raise DataIntegrityError(f"evidence_table 不在白名单：{evidence_table}")
    row = await _fetchone(
        f"SELECT * FROM {evidence_table} WHERE id=%s AND tenant_id=%s",
        (evidence_id, tenant_id),
    )
    if row is None:
        raise DataIntegrityError(f"证据不存在或租户不匹配：{evidence_table}/{evidence_id}")
    return list(row)


async def add_evidence(
    *, gate_id: str, tenant_id: str, evidence_type: str, evidence_table: str, evidence_id: str,
    evidence_payload: Any = None,
) -> dict[str, Any]:
    payload = await load_evidence_payload(
        evidence_table=evidence_table, evidence_id=evidence_id, tenant_id=tenant_id
    )
    digest = canonical_hash(payload)
    values = (
        _new_id(), tenant_id, gate_id, evidence_type, evidence_table, evidence_id,
        digest, datetime.now(timezone.utc),
    )
    columns = ", ".join(EVIDENCE_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    row = await _fetchone(
        f"INSERT INTO release_gate_evidence ({columns}) VALUES ({placeholders}) RETURNING *", values
    )
    return _row(row, EVIDENCE_FIELDS) or {"id": values[0], "evidence_hash": digest}


async def decide_release_gate(*, gate_id: str, tenant_id: str) -> dict[str, Any]:
    gate = await get_release_gate(gate_id=gate_id, tenant_id=tenant_id)
    if gate is None:
        raise DataIntegrityError("release gate 不存在")

    evidence_rows = await _fetchall(
        "SELECT * FROM release_gate_evidence WHERE gate_id=%s AND tenant_id=%s",
        (gate_id, tenant_id),
    )
    if not evidence_rows:
        raise DataIntegrityError("release gate 缺少证据引用")
    for evidence in evidence_rows:
        typed = _row(evidence, EVIDENCE_FIELDS) or {}
        payload = await load_evidence_payload(
            evidence_table=str(typed.get("evidence_table") or ""),
            evidence_id=str(typed.get("evidence_id") or ""),
            tenant_id=tenant_id,
        )
        if canonical_hash(payload) != typed.get("evidence_hash"):
            raise DataIntegrityError("证据 hash 与源记录不一致")

    run_gate = await _fetchone(
        "SELECT decision, result_detail FROM evaluation_gate_results "
        "WHERE run_id=%s AND tenant_id=%s AND result_type='RUN_GATE' "
        "ORDER BY created_at DESC LIMIT 1",
        (gate["candidate_run_id"], tenant_id),
    )
    if run_gate is None:
        raise DataIntegrityError("候选 Run 缺少自身 Gate 判决")

    decision = str(run_gate[0])
    reasons = ["candidate RUN_GATE=" + decision]
    compare_id = str(gate.get("compare_result_id") or "")
    if compare_id:
        compare_row = await _fetchone(
            "SELECT decision, result_detail FROM evaluation_gate_results "
            "WHERE id=%s AND tenant_id=%s AND result_type='COMPARE'",
            (compare_id, tenant_id),
        )
        if compare_row is None:
            raise DataIntegrityError("compare_result_id 不存在或不是 COMPARE 结果")
        compare_decision = str(compare_row[0])
        reasons.append("compare=" + compare_decision)
        if _DECISION_RANK.get(compare_decision, 0) < _DECISION_RANK.get(decision, 0):
            decision = compare_decision
    else:
        reasons.append("regression_status=NOT_RUN（未配置 compare_result_id）")

    await _execute(
        "UPDATE release_gates SET decision=%s, reasons=%s, decided_at=%s WHERE id=%s AND tenant_id=%s",
        (decision, _dump(reasons), datetime.now(timezone.utc), gate_id, tenant_id),
    )
    updated = await get_release_gate(gate_id=gate_id, tenant_id=tenant_id)
    return updated or {"id": gate_id, "decision": decision, "reasons": reasons}


async def record_approval(
    *, gate_id: str, tenant_id: str, actor: str, state: str, reason: str = ""
) -> dict[str, Any]:
    if state not in APPROVAL_STATES:
        raise DataIntegrityError(f"未知审批状态：{state}")
    gate = await get_release_gate(gate_id=gate_id, tenant_id=tenant_id)
    if gate is None:
        raise DataIntegrityError("release gate 不存在")
    if state == "APPROVED" and gate["decision"] != "PASS":
        raise DataIntegrityError("Gate 非 PASS，不得 APPROVED")
    if state == "ACCEPTED_WITH_RISK" and gate["decision"] == "ERROR":
        raise DataIntegrityError("ERROR 状态不得风险接受")

    evidence_hash = canonical_hash({"gate_id": gate_id, "decision": gate["decision"], "state": state})
    values = (_new_id(), tenant_id, gate_id, actor, state, reason, evidence_hash, datetime.now(timezone.utc))
    columns = ", ".join(APPROVAL_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    row = await _fetchone(
        f"INSERT INTO quality_approvals ({columns}) VALUES ({placeholders}) RETURNING *", values
    )
    return _row(row, APPROVAL_FIELDS) or {"id": values[0], "state": state}


async def build_scorecard(
    *, tenant_id: str, scope_key: str, environment: str, profile: str,
    window_start: datetime, window_end: datetime,
    deployment_id: str = "", image_digest: str = "", service_config_version: str = "",
) -> dict[str, Any]:
    rows = await _fetchall(
        """
        SELECT r.id, r.run_status, r.evidence_status, m.value, g.decision
        FROM evaluation_runs r
        LEFT JOIN evaluation_run_metrics m
          ON m.run_id=r.id AND m.tenant_id=r.tenant_id AND m.name='route_accuracy'
        LEFT JOIN evaluation_gate_results g
          ON g.run_id=r.id AND g.tenant_id=r.tenant_id AND g.result_type='RUN_GATE'
        WHERE r.tenant_id=%s AND r.created_at>=%s AND r.created_at<=%s AND r.profile=%s
        ORDER BY r.created_at DESC
        """,
        (tenant_id, window_start, window_end, profile),
    )
    values = [float(row[3]) for row in rows if row[3] is not None]
    snapshot = {
        "run_count": len(rows),
        "completed_count": sum(1 for row in rows if row[1] == "COMPLETED"),
        "evidence_complete_count": sum(1 for row in rows if row[2] == "COMPLETE"),
        "pass_count": sum(1 for row in rows if row[4] == "PASS"),
        "route_accuracy_mean": sum(values) / len(values) if values else None,
    }
    values_row = (
        _new_id(), tenant_id, scope_key, environment, profile, deployment_id, image_digest,
        service_config_version, window_start, window_end, _dump(snapshot),
        _dump([str(row[0]) for row in rows]), datetime.now(timezone.utc),
    )
    columns = ", ".join(SCORECARD_FIELDS)
    placeholders = ", ".join(["%s"] * len(values_row))
    row = await _fetchone(
        f"""
        INSERT INTO quality_scorecards ({columns}) VALUES ({placeholders})
        ON CONFLICT (tenant_id, scope_key, environment, profile, window_start) DO UPDATE SET
            snapshot=EXCLUDED.snapshot, source_run_ids=EXCLUDED.source_run_ids,
            computed_at=EXCLUDED.computed_at, image_digest=EXCLUDED.image_digest,
            deployment_id=EXCLUDED.deployment_id,
            service_config_version=EXCLUDED.service_config_version
        RETURNING *
        """,
        values_row,
    )
    return _row(row, SCORECARD_FIELDS) or {"id": values_row[0], "snapshot": snapshot}


async def list_scorecards(*, tenant_id: str, scope_key: str | None = None) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT * FROM quality_scorecards "
        "WHERE tenant_id=%s AND (%s::text IS NULL OR scope_key=%s) ORDER BY window_start DESC",
        (tenant_id, scope_key, scope_key),
    )
    return [_row(row, SCORECARD_FIELDS) or {} for row in rows]
