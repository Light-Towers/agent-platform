# -*- coding: utf-8 -*-
"""P3 Release Management 服务层。

消费 P2 Gate / Approval；不重新评测、不直接部署，只记录授权、部署结果与审计事实。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from agent_core.logging import get_logger
from agent_runtime.db import get_pool

from agent_server.api import evaluation_service as eval_service
from agent_server.api import release_gate_service as gate_service

logger = get_logger(__name__)

ARTIFACT_FIELDS = (
    "id", "tenant_id", "release_id", "git_rev", "image_digest", "config_version",
    "artifact_hash", "source", "created_by", "created_at",
)
RELEASE_FIELDS = (
    "id", "tenant_id", "release_id", "artifact_id", "environment", "gate_id",
    "approval_id", "gate_fingerprint", "status", "status_reason", "requested_by",
    "authorized_by", "created_at", "authorized_at", "finished_at",
)
DEPLOYMENT_FIELDS = (
    "id", "tenant_id", "release_id", "deployment_id", "kind", "status", "provider",
    "environment", "image_digest", "config_version", "result_detail", "started_at",
    "finished_at",
)
AUDIT_FIELDS = (
    "id", "tenant_id", "release_id", "environment", "event_type", "actor",
    "payload_hash", "created_at",
    "payload",  # 039：ADD COLUMN 追加在末尾，SELECT * 的列序必须同步
)
VALIDATABLE_STATES = frozenset({"DRAFT", "BLOCKED", "READY"})


class DataIntegrityError(RuntimeError):
    """发布前置不满足、状态非法或证据不一致。"""


def _new_id() -> str:
    return uuid.uuid4().hex


def _as_utc(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _load(value: Any, default: Any) -> Any:
    if not value:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        import json
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _row(row, fields):
    if row is None:
        return None
    data = dict(zip(fields, tuple(row)))
    if "result_detail" in data:
        data["result_detail"] = _load(data["result_detail"], {})
    return data


def _pool():
    pool = get_pool()
    if pool is None:
        raise RuntimeError("连接池不可用")
    return pool


async def _fetchone(sql: str, params: tuple[Any, ...] = (), conn: Any = None):
    if conn is not None:
        cursor = await conn.execute(sql, params)
        return await cursor.fetchone()
    async with _pool().connection() as owned:
        cursor = await owned.execute(sql, params)
        return await cursor.fetchone()


async def _fetchall(sql: str, params: tuple[Any, ...] = (), conn: Any = None):
    if conn is not None:
        cursor = await conn.execute(sql, params)
        return await cursor.fetchall()
    async with _pool().connection() as owned:
        cursor = await owned.execute(sql, params)
        return await cursor.fetchall()


async def _execute(sql: str, params: tuple[Any, ...] = (), conn: Any = None) -> int:
    if conn is not None:
        cursor = await conn.execute(sql, params)
        return int(cursor.rowcount or 0)
    async with _pool().connection() as owned:
        cursor = await owned.execute(sql, params)
        return int(cursor.rowcount or 0)


async def _audit(
    *, conn: Any, tenant_id: str, release_id: str, environment: str,
    event_type: str, actor: str, payload: dict[str, Any],
) -> None:
    payload_hash = gate_service.canonical_hash(payload)
    values = (
        _new_id(), tenant_id, release_id, environment, event_type, actor,
        payload_hash, datetime.now(timezone.utc), _dump(payload),
    )
    columns = ", ".join(AUDIT_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    await _execute(
        f"INSERT INTO release_audit_events ({columns}) VALUES ({placeholders})",
        values, conn=conn,
    )


async def get_release(*, release_id: str, tenant_id: str) -> dict[str, Any] | None:
    row = await _fetchone(
        "SELECT * FROM releases WHERE id=%s AND tenant_id=%s", (release_id, tenant_id)
    )
    return _row(row, RELEASE_FIELDS)


async def list_releases(
    *, tenant_id: str, limit: int = 50, offset: int = 0, environment: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    where = "WHERE tenant_id=%s AND (%s::text IS NULL OR environment=%s)"
    params = (tenant_id, environment, environment)
    rows = await _fetchall(
        f"SELECT * FROM releases {where} ORDER BY created_at DESC LIMIT %s OFFSET %s",
        params + (min(max(limit, 1), 200), max(offset, 0)),
    )
    total = await _fetchone(f"SELECT COUNT(*) FROM releases {where}", params)
    return [_row(row, RELEASE_FIELDS) or {} for row in rows], int(total[0] if total else 0)


async def list_audit_events(*, release_id: str, tenant_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT * FROM release_audit_events WHERE release_id=%s AND tenant_id=%s "
        "ORDER BY created_at DESC",
        (release_id, tenant_id),
    )
    return [_row(row, AUDIT_FIELDS) or {} for row in rows]


async def _assert_artifact_matches_gate(
    *, gate: dict[str, Any], artifact: dict[str, Any] | None = None,
    conn: Any, release_id: str, environment: str,
    git_rev: str, image_digest: str, config_version: str,
) -> None:
    expected = {
        "release_id": str(gate.get("release_id") or ""),
        "environment": str(gate.get("environment") or ""),
        "git_rev": str(gate.get("candidate_git_rev") or ""),
        "image_digest": str(gate.get("image_digest") or ""),
        "config_version": str(gate.get("service_config_version") or ""),
    }
    actual = {
        "release_id": str(release_id or ""),
        "environment": str(environment or ""),
        "git_rev": str(git_rev or ""),
        "image_digest": str(image_digest or ""),
        "config_version": str(config_version or ""),
    }
    if artifact is not None:
        actual.update({
            "release_id": str(artifact.get("release_id") or ""),
            "git_rev": str(artifact.get("git_rev") or ""),
            "image_digest": str(artifact.get("image_digest") or ""),
            "config_version": str(artifact.get("config_version") or ""),
        })
    if any(not value for value in expected.values()):
        raise DataIntegrityError("P2 Gate Candidate 身份字段缺失，拒绝发布")
    if any(expected[key] != actual[key] for key in expected):
        raise DataIntegrityError("Release Artifact 与 P2 Gate Candidate 不一致")


async def create_release(
    *, tenant_id: str, release_id: str, environment: str, gate_id: str,
    git_rev: str, image_digest: str, config_version: str,
    source: str = "manual", actor: str = "",
) -> dict[str, Any]:
    gate = await gate_service.get_release_gate(gate_id=gate_id, tenant_id=tenant_id)
    if gate is None:
        raise DataIntegrityError("P2 Release Gate 不存在")
    async with _pool().connection() as precheck_conn:
        await _assert_artifact_matches_gate(
            gate=gate, conn=precheck_conn, release_id=release_id,
            environment=environment, git_rev=git_rev,
            image_digest=image_digest, config_version=config_version,
        )
    artifact_hash = gate_service.canonical_hash({
        "git_rev": git_rev, "image_digest": image_digest, "config_version": config_version,
    })
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _execute(
                "SELECT pg_advisory_xact_lock(hashtext(%s))",
                (f"release-create:{tenant_id}:{release_id}:{environment}",), conn=conn,
            )
            locked_gate = gate_service._row(
                await _fetchone(
                    "SELECT * FROM release_gates WHERE id=%s AND tenant_id=%s FOR UPDATE",
                    (gate_id, tenant_id), conn=conn,
                ),
                gate_service.GATE_FIELDS,
            )
            if locked_gate is None:
                raise DataIntegrityError("P2 Release Gate 不存在")
            await _assert_artifact_matches_gate(
                gate=locked_gate, conn=conn, release_id=release_id,
                environment=environment, git_rev=git_rev,
                image_digest=image_digest, config_version=config_version,
            )
            gate = locked_gate
            existing = _row(
                await _fetchone(
                    "SELECT * FROM releases "
                    "WHERE tenant_id=%s AND release_id=%s AND environment=%s",
                    (tenant_id, release_id, environment), conn=conn,
                ),
                RELEASE_FIELDS,
            )
            if existing is not None:
                existing_artifact = _row(
                    await _fetchone(
                        "SELECT * FROM release_artifacts WHERE id=%s AND tenant_id=%s",
                        (existing["artifact_id"], tenant_id), conn=conn,
                    ),
                    ARTIFACT_FIELDS,
                ) or {}
                if (
                    str(existing_artifact.get("artifact_hash") or "") != artifact_hash
                    or str(existing.get("gate_id") or "") != gate_id
                    or str(existing.get("gate_fingerprint") or "")
                    != str(gate.get("candidate_fingerprint") or "")
                ):
                    raise DataIntegrityError(
                        "同幂等键的 Release 已存在但 Artifact/Gate 不同，拒绝静默复用"
                    )
                return existing

            artifact_values = (
                _new_id(), tenant_id, release_id, git_rev, image_digest, config_version,
                artifact_hash, source, actor, datetime.now(timezone.utc),
            )
            columns = ", ".join(ARTIFACT_FIELDS)
            placeholders = ", ".join(["%s"] * len(artifact_values))
            artifact_row = await _fetchone(
                f"INSERT INTO release_artifacts ({columns}) VALUES ({placeholders}) RETURNING *",
                artifact_values, conn=conn,
            )
            artifact = _row(artifact_row, ARTIFACT_FIELDS) or {}

            release_values = (
                _new_id(), tenant_id, release_id, artifact["id"], environment, gate_id,
                "", str(gate.get("candidate_fingerprint") or ""), "DRAFT", "", actor,
                "", datetime.now(timezone.utc), None, None,
            )
            columns = ", ".join(RELEASE_FIELDS)
            placeholders = ", ".join(["%s"] * len(release_values))
            release_row = await _fetchone(
                f"INSERT INTO releases ({columns}) VALUES ({placeholders}) RETURNING *",
                release_values, conn=conn,
            )
            if release_row is None:
                raise DataIntegrityError("Release 创建失败")
            release = _row(release_row, RELEASE_FIELDS) or {}
            await _audit(
                conn=conn, tenant_id=tenant_id, release_id=release["id"],
                environment=release["environment"],
                event_type="RELEASE_CREATED", actor=actor,
                payload={"gate_id": gate_id, "artifact_id": artifact["id"], "environment": environment},
            )
            return release


async def _get_gate_for_update(*, gate_id: str, tenant_id: str, conn: Any) -> dict[str, Any]:
    row = await _fetchone(
        "SELECT * FROM release_gates WHERE id=%s AND tenant_id=%s FOR UPDATE",
        (gate_id, tenant_id), conn=conn,
    )
    gate = gate_service._row(row, gate_service.GATE_FIELDS)
    if gate is None:
        raise DataIntegrityError("P2 Release Gate 不存在")
    return gate


async def _gate_approval_state(
    *, release: dict[str, Any], tenant_id: str, conn: Any,
    locked_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    gate = locked_gate or await _get_gate_for_update(
        gate_id=release["gate_id"], tenant_id=tenant_id, conn=conn
    )
    if gate is None:
        raise DataIntegrityError("P2 Release Gate 不存在")
    if str(gate.get("candidate_fingerprint") or "") != release["gate_fingerprint"]:
        raise DataIntegrityError("Artifact 与 Gate 候选指纹不一致")
    artifact = await _fetchone(
        "SELECT * FROM release_artifacts WHERE id=%s AND tenant_id=%s",
        (release["artifact_id"], tenant_id), conn=conn,
    )
    await _assert_artifact_matches_gate(
        gate=gate, artifact=_row(artifact, ARTIFACT_FIELDS), conn=conn,
        release_id=release["release_id"], environment=release["environment"],
        git_rev="", image_digest="", config_version="",
    )

    evidence_ok = await gate_service.verify_gate_evidence_sources(
        gate_id=release["gate_id"], tenant_id=tenant_id, conn=conn
    )
    approval_row = await _fetchone(
        "SELECT id, state, actor, reason, created_at, evidence_hash "
        "FROM quality_approvals WHERE gate_id=%s AND tenant_id=%s "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (release["gate_id"], tenant_id), conn=conn,
    )
    approval_id = str(approval_row[0]) if approval_row else ""
    approval_state = str(approval_row[1]) if approval_row else ""
    binding_ok = False
    if approval_row is not None:
        evidence_rows = await _fetchall(
            "SELECT evidence_type, evidence_id, evidence_hash FROM release_gate_evidence "
            "WHERE gate_id=%s AND tenant_id=%s ORDER BY evidence_type, evidence_id",
            (release["gate_id"], tenant_id), conn=conn,
        )
        approval_payload = {
            "gate_id": release["gate_id"],
            "decision": str(gate.get("decision") or ""),
            "state": approval_state,
            "actor": str(approval_row[2] or ""),
            "reason": str(approval_row[3] or ""),
            "created_at": approval_row[4],
            "evidence": [list(item) for item in evidence_rows],
        }
        binding_ok = evidence_ok and (
            gate_service.canonical_hash(approval_payload) == str(approval_row[5] or "")
        )
        if gate.get("decided_at") is not None:
            approval_at = _as_utc(approval_row[4])
            decided_at = _as_utc(gate["decided_at"])
            binding_ok = binding_ok and approval_at is not None and decided_at is not None
            binding_ok = binding_ok and approval_at >= decided_at

    gate_decision = str(gate.get("decision") or "")
    if gate_decision in {"PASS", "FAIL", "INCONCLUSIVE"}:
        decided_at = _as_utc(gate.get("decided_at"))
        if decided_at is None:
            binding_ok = False
    # V1: 唯一有效发布决策 = Gate PASS + APPROVED。历史 ACCEPTED_WITH_RISK 记录
    # 仍可被读取用于审计，但不再构成有效发布凭据。
    state_ok = gate_decision == "PASS" and approval_state == "APPROVED"
    if not (state_ok and binding_ok):
        reason = (
            "evidence source changed"
            if not evidence_ok
            else "approval binding mismatch"
            if state_ok and not binding_ok
            else f"gate={gate_decision} approval={approval_state or 'NONE'} (V1 requires PASS+APPROVED)"
        )
    else:
        reason = "gate=PASS approval=APPROVED"
    return {
        "approval_id": approval_id,
        "approval_state": approval_state,
        "gate_decision": gate_decision,
        "state_ok": state_ok,
        "binding_ok": binding_ok,
        "reason": reason,
    }


async def validate_release(*, release_id: str, tenant_id: str, actor: str) -> dict[str, Any]:
    async with _pool().connection() as conn:
        async with conn.transaction():
            row = await _fetchone(
                "SELECT * FROM releases WHERE id=%s AND tenant_id=%s FOR UPDATE",
                (release_id, tenant_id), conn=conn,
            )
            release = _row(row, RELEASE_FIELDS)
            if release is None:
                raise DataIntegrityError("Release 不存在")
            if release["status"] not in VALIDATABLE_STATES:
                raise DataIntegrityError(
                    f"当前状态 {release['status']} 不允许重新 Validate"
                )
            gate = await _get_gate_for_update(
                gate_id=release["gate_id"], tenant_id=tenant_id, conn=conn
            )
            binding = await _gate_approval_state(
                release=release, tenant_id=tenant_id, conn=conn, locked_gate=gate
            )
            approval_id = str(binding["approval_id"] or "")
            ready = binding["state_ok"] and binding["binding_ok"]
            reason = str(binding["reason"])

            # V1 Coverage 门禁：Gate 绑定的 Candidate Run 必须覆盖完整 expected Case 集合。
            coverage = {"valid": False, "reason": "coverage not evaluated"}
            if ready:
                run_id = str(gate.get("candidate_run_id") or "")
                run = await eval_service.get_run(run_id=run_id, tenant_id=tenant_id)
                cases = await eval_service.get_cases(run_id=run_id, tenant_id=tenant_id)
                coverage = eval_service.validate_run_coverage(run, cases)
                if not coverage["valid"]:
                    ready = False
                    reason = f"coverage invalid: {coverage['reason']}"

            status = "READY" if ready else "BLOCKED"
            await _execute(
                "UPDATE releases SET status=%s, status_reason=%s, approval_id=%s WHERE id=%s AND tenant_id=%s",
                (status, reason, approval_id, release_id, tenant_id), conn=conn,
            )
            await _audit(
                conn=conn, tenant_id=tenant_id, release_id=release_id,
                environment=release["environment"],
                event_type="RELEASE_VALIDATED", actor=actor,
                payload={
                    "gate_id": release["gate_id"], "approval_id": approval_id,
                    "status": status, "coverage_valid": bool(coverage.get("valid")),
                    "coverage_reason": str(coverage.get("reason") or ""),
                },
            )
            return {
                "id": release_id,
                "status": status,
                "status_reason": reason,
                "approval_id": approval_id,
                "coverage": coverage,
            }


async def authorize_release(*, release_id: str, tenant_id: str, actor: str, reason: str) -> dict[str, Any]:
    async with _pool().connection() as conn:
        async with conn.transaction():
            row = await _fetchone(
                "SELECT * FROM releases WHERE id=%s AND tenant_id=%s FOR UPDATE",
                (release_id, tenant_id), conn=conn,
            )
            release = _row(row, RELEASE_FIELDS)
            if release is None:
                raise DataIntegrityError("Release 不存在")
            if release["status"] != "READY":
                raise DataIntegrityError("只有 READY 的 Release 可以授权")
            gate = await _get_gate_for_update(
                gate_id=release["gate_id"], tenant_id=tenant_id, conn=conn
            )
            binding = await _gate_approval_state(
                release=release, tenant_id=tenant_id, conn=conn, locked_gate=gate
            )
            if not (binding["state_ok"] and binding["binding_ok"]):
                raise DataIntegrityError("Gate/Approval 证据已变化，需重新 Validate")
            if str(binding["approval_id"] or "") != str(release["approval_id"] or ""):
                raise DataIntegrityError("Approval 已变化，需重新 Validate")
            now = datetime.now(timezone.utc)
            await _execute(
                "UPDATE releases SET status='AUTHORIZED', authorized_by=%s, authorized_at=%s, "
                "status_reason=%s WHERE id=%s AND tenant_id=%s",
                (actor, now, reason, release_id, tenant_id), conn=conn,
            )
            await _audit(
                conn=conn, tenant_id=tenant_id, release_id=release_id,
                environment=release["environment"],
                event_type="RELEASE_AUTHORIZED", actor=actor,
                payload={"reason": reason, "approval_id": release["approval_id"]},
            )
            return {"id": release_id, "status": "AUTHORIZED"}


async def start_deployment(*, release_id: str, tenant_id: str, actor: str) -> dict[str, Any]:
    async with _pool().connection() as conn:
        async with conn.transaction():
            row = await _fetchone(
                "SELECT * FROM releases WHERE id=%s AND tenant_id=%s FOR UPDATE",
                (release_id, tenant_id), conn=conn,
            )
            release = _row(row, RELEASE_FIELDS)
            if release is None:
                raise DataIntegrityError("Release 不存在")
            if release["status"] != "AUTHORIZED":
                raise DataIntegrityError("只有 AUTHORIZED 的 Release 可以部署")

            # V1 Deploy Guard：在同一事务内锁 Gate 并做最终重校（Release → Gate 锁顺序）。
            # 防止 T1 授权后证据/审批变化而 T6 仍凭历史 AUTHORIZED 部署。
            gate = await _get_gate_for_update(
                gate_id=release["gate_id"], tenant_id=tenant_id, conn=conn,
            )
            binding = await _gate_approval_state(
                release=release, tenant_id=tenant_id, conn=conn, locked_gate=gate,
            )
            if not (binding["state_ok"] and binding["binding_ok"]):
                raise DataIntegrityError(
                    "Deploy 前 Gate/Approval 证据校验失败：" + str(binding["reason"])
                )
            if str(binding["approval_id"] or "") != str(release["approval_id"] or ""):
                raise DataIntegrityError("Deploy 前 Approval 已变化，拒绝部署")

            # Coverage 最终复核（与 Validate 同一口径）
            run_id = str(gate.get("candidate_run_id") or "")
            run = await eval_service.get_run(run_id=run_id, tenant_id=tenant_id)
            cases = await eval_service.get_cases(run_id=run_id, tenant_id=tenant_id)
            if not eval_service.validate_run_coverage(run, cases)["valid"]:
                raise DataIntegrityError("Deploy 前 Coverage 复核失败，拒绝部署")

            artifact = _row(
                await _fetchone(
                    "SELECT * FROM release_artifacts WHERE id=%s AND tenant_id=%s",
                    (release["artifact_id"], tenant_id), conn=conn,
                ),
                ARTIFACT_FIELDS,
            )
            if artifact is None:
                raise DataIntegrityError("Release Artifact 不存在")
            record_id = _new_id()
            deployment_id = _new_id()
            values = (
                record_id, tenant_id, release_id, deployment_id, "DEPLOY", "INTENTED",
                "manual", release["environment"], artifact["image_digest"],
                artifact["config_version"], _dump({}),
                datetime.now(timezone.utc), None,
            )
            columns = ", ".join(DEPLOYMENT_FIELDS)
            placeholders = ", ".join(["%s"] * len(values))
            await _execute(
                f"INSERT INTO release_deployments ({columns}) VALUES ({placeholders})",
                values, conn=conn,
            )
            await _execute(
                "UPDATE releases SET status='DEPLOYING' WHERE id=%s AND tenant_id=%s",
                (release_id, tenant_id), conn=conn,
            )
            await _audit(
                conn=conn, tenant_id=tenant_id, release_id=release_id,
                environment=release["environment"],
                event_type="DEPLOYMENT_INTENTED", actor=actor,
                payload={"deployment_id": values[3], "kind": "DEPLOY"},
            )
            return {"id": release_id, "status": "DEPLOYING", "deployment_id": values[3]}


def _dump(value: Any) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


async def _finish_deployment(
    *, release_id: str, tenant_id: str, deployment_id: str,
    kind: str, active_status: str, done_status: str, callback_reason: str,
    success: bool, detail: dict[str, Any], actor: str, event_type: str,
) -> dict[str, Any]:
    async with _pool().connection() as conn:
        async with conn.transaction():
            release = _row(
                await _fetchone(
                    "SELECT * FROM releases WHERE id=%s AND tenant_id=%s FOR UPDATE",
                    (release_id, tenant_id), conn=conn,
                ),
                RELEASE_FIELDS,
            )
            if release is None:
                raise DataIntegrityError("Release 不存在")

            deployment_status = "SUCCEEDED" if success else "FAILED"
            deployment_row = await _fetchone(
                "SELECT image_digest, config_version FROM release_deployments "
                "WHERE tenant_id=%s AND release_id=%s AND deployment_id=%s AND kind=%s",
                (tenant_id, release_id, deployment_id, kind), conn=conn,
            )
            if deployment_row is None:
                raise DataIntegrityError("部署记录不存在")
            if success:
                callback_image = str(detail.get("image_digest") or "")
                callback_config = str(detail.get("config_version") or "")
                if not callback_image or not callback_config:
                    raise DataIntegrityError("部署结果缺少 Artifact 身份")
                if (
                    callback_image != str(deployment_row[0] or "")
                    or callback_config != str(deployment_row[1] or "")
                ):
                    raise DataIntegrityError("部署结果与 Release Artifact 身份不一致")
            existing = await _fetchone(
                "SELECT status, result_detail FROM release_deployments "
                "WHERE tenant_id=%s AND release_id=%s AND deployment_id=%s AND kind=%s",
                (tenant_id, release_id, deployment_id, kind), conn=conn,
            )
            if existing is not None and existing[0] in {"SUCCEEDED", "FAILED"}:
                if existing[0] == deployment_status and _load(existing[1], {}) == detail:
                    return {"id": release_id, "status": done_status, "idempotent": True}
                raise DataIntegrityError("部署结果已存在且与本次回调不一致")

            if release["status"] != active_status:
                raise DataIntegrityError(
                    f"只有 {active_status} 的 Release 可以写入 {kind} 结果"
                )

            updated = await _execute(
                "UPDATE release_deployments SET status=%s, result_detail=%s, finished_at=%s "
                "WHERE tenant_id=%s AND release_id=%s AND deployment_id=%s AND kind=%s "
                "AND status IN ('INTENTED','IN_PROGRESS')",
                (deployment_status, _dump(detail), datetime.now(timezone.utc),
                 tenant_id, release_id, deployment_id, kind), conn=conn,
            )
            if updated != 1:
                raise DataIntegrityError("部署记录不存在、类型不匹配或已完成")

            await _execute(
                "UPDATE releases SET status=%s, status_reason=%s, finished_at=%s "
                "WHERE id=%s AND tenant_id=%s",
                (done_status, callback_reason, datetime.now(timezone.utc), release_id, tenant_id),
                conn=conn,
            )
            await _audit(
                conn=conn, tenant_id=tenant_id, release_id=release_id,
                environment=release["environment"], event_type=event_type, actor=actor,
                payload={
                    "deployment_id": deployment_id, "kind": kind,
                    "success": success, "detail": detail,
                },
            )
            return {"id": release_id, "status": done_status, "idempotent": False}


async def record_deployment_result(
    *, release_id: str, tenant_id: str, deployment_id: str,
    success: bool, detail: dict[str, Any], actor: str,
) -> dict[str, Any]:
    return await _finish_deployment(
        release_id=release_id, tenant_id=tenant_id, deployment_id=deployment_id,
        kind="DEPLOY", active_status="DEPLOYING",
        done_status="DEPLOYED" if success else "FAILED",
        callback_reason="deployment callback", success=success, detail=detail,
        actor=actor, event_type="DEPLOYMENT_RESULT",
    )


async def rollback_intent(*, release_id: str, tenant_id: str, actor: str) -> dict[str, Any]:
    async with _pool().connection() as conn:
        async with conn.transaction():
            row = await _fetchone(
                "SELECT * FROM releases WHERE id=%s AND tenant_id=%s FOR UPDATE",
                (release_id, tenant_id), conn=conn,
            )
            release = _row(row, RELEASE_FIELDS)
            if release is None:
                raise DataIntegrityError("Release 不存在")
            if release["status"] not in {"DEPLOYED", "FAILED"}:
                raise DataIntegrityError("当前状态不允许人工回滚")
            artifact = _row(
                await _fetchone(
                    "SELECT * FROM release_artifacts WHERE id=%s AND tenant_id=%s",
                    (release["artifact_id"], tenant_id), conn=conn,
                ),
                ARTIFACT_FIELDS,
            )
            if artifact is None:
                raise DataIntegrityError("Release Artifact 不存在")
            record_id = _new_id()
            deployment_id = _new_id()
            values = (
                record_id, tenant_id, release_id, deployment_id, "ROLLBACK", "INTENTED",
                "manual", release["environment"], artifact["image_digest"],
                artifact["config_version"], _dump({}),
                datetime.now(timezone.utc), None,
            )
            columns = ", ".join(DEPLOYMENT_FIELDS)
            placeholders = ", ".join(["%s"] * len(values))
            await _execute(
                f"INSERT INTO release_deployments ({columns}) VALUES ({placeholders})",
                values, conn=conn,
            )
            await _execute(
                "UPDATE releases SET status='ROLLING_BACK' WHERE id=%s AND tenant_id=%s",
                (release_id, tenant_id), conn=conn,
            )
            await _audit(
                conn=conn, tenant_id=tenant_id, release_id=release_id,
                environment=release["environment"],
                event_type="ROLLBACK_INTENTED", actor=actor,
                payload={"deployment_id": values[3], "kind": "ROLLBACK"},
            )
            return {"id": release_id, "status": "ROLLING_BACK", "deployment_id": values[3]}


async def record_rollback_result(
    *, release_id: str, tenant_id: str, deployment_id: str,
    success: bool, detail: dict[str, Any], actor: str,
) -> dict[str, Any]:
    return await _finish_deployment(
        release_id=release_id, tenant_id=tenant_id, deployment_id=deployment_id,
        kind="ROLLBACK", active_status="ROLLING_BACK",
        done_status="ROLLED_BACK" if success else "FAILED",
        callback_reason="rollback callback", success=success, detail=detail,
        actor=actor, event_type="ROLLBACK_RESULT",
    )
