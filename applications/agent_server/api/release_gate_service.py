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

from agent_server.config import get_settings
from agent_server.evaluation.policy import load_policy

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
    "evidence_snapshot",  # 039：ADD COLUMN 追加末尾，SELECT * 列序同步
)
SCORECARD_FIELDS = (
    "id", "tenant_id", "scope_key", "environment", "profile", "deployment_id",
    "image_digest", "service_config_version", "metric_version", "window_start", "window_end",
    "snapshot", "source_run_ids", "computed_at",
)
APPROVAL_FIELDS = (
    "id", "tenant_id", "gate_id", "actor", "state", "reason", "evidence_hash", "created_at",
)

EVIDENCE_TABLES = frozenset(
    {"evaluation_runs", "evaluation_gate_results", "evaluation_scores", "evaluation_run_metrics"}
)
VIRTUAL_EVIDENCE_TABLES = frozenset({"policy", "deployment"})
ALLOWED_PROFILES = frozenset({"router_quality_profile", "full_agent_profile"})
# V1: ACCEPTED_WITH_RISK 仍保留在 DB CHECK 中供历史记录读取，但不得再新建。
APPROVAL_STATES = frozenset({"PENDING", "APPROVED", "REJECTED"})
LEGACY_APPROVAL_STATES = frozenset({"ACCEPTED_WITH_RISK"})
_DECISION_RANK = {"PASS": 3, "FAIL": 2, "INCONCLUSIVE": 1, "ERROR": 0, "PENDING": 4}


class DataIntegrityError(RuntimeError):
    """证据不完整、引用不存在或状态不合法。"""

    def __init__(self, message: str, *, code: str = "EVIDENCE_INVALID") -> None:
        super().__init__(message)
        self.code = code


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
            data[key] = _load(data[key], {} if key == "snapshot" else [])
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

    return hashlib.sha256(_dump(clean(payload)).encode("utf-8")).hexdigest()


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


def _candidate_fingerprint(fields: dict[str, Any]) -> str:
    return canonical_hash(
        {
            "candidate_git_rev": fields.get("candidate_git_rev", ""),
            "image_digest": fields.get("image_digest", ""),
            "dataset_sha256": fields.get("dataset_sha256", ""),
            "evaluator_version": fields.get("evaluator_version", ""),
            "candidate_run_id": fields.get("candidate_run_id", ""),
            "baseline_run_id": fields.get("baseline_run_id", ""),
            "compare_result_id": fields.get("compare_result_id", ""),
            "environment": fields.get("environment", ""),
            "deployment_id": fields.get("deployment_id", ""),
            "service_config_version": fields.get("service_config_version", ""),
            "policy_hash": fields.get("policy_hash", ""),
        }
    )


def _csv_values(value: str) -> frozenset[str]:
    return frozenset(part.strip() for part in value.split(",") if part.strip())


def deployment_provenance(*, fields: dict[str, Any]) -> tuple[str, list[str]]:
    """服务端可信来源校验；客户端字段本身不构成部署证据。"""
    settings = get_settings()
    deployment_id = str(fields.get("deployment_id") or "")
    config_version = str(fields.get("service_config_version") or "")
    image_digest = str(fields.get("image_digest") or "")

    environment = str(fields.get("environment") or "")
    reasons: list[str] = []
    try:
        registry = json.loads(settings.trusted_deployment_registry or "{}")
    except (TypeError, ValueError):
        registry = {}
        reasons.append("服务端部署注册表 JSON 无效")
    if not isinstance(registry, dict):
        registry = {}
        reasons.append("服务端部署注册表不是对象")

    record = registry.get(deployment_id) if deployment_id else None
    if not isinstance(record, dict):
        reasons.append("deployment_id 不在服务端部署注册表")
    else:
        expected_image = str(record.get("image_digest") or "")
        expected_config = str(record.get("service_config_version") or "")
        expected_env = str(record.get("environment") or "")
        if not image_digest or image_digest != expected_image:
            reasons.append("image_digest 缺失或与部署注册表不一致")
        if not config_version or config_version != expected_config:
            reasons.append("service_config_version 与部署注册表不一致")
        if not environment or environment != expected_env:
            reasons.append("environment 与部署注册表不一致")
    return ("VERIFIED" if not reasons else "UNVERIFIED"), reasons


def required_evidence_types(*, profile: str, has_compare: bool) -> frozenset[str]:
    required = {"RUN", "RUN_GATE", "METRIC", "SCORE", "POLICY", "DEPLOYMENT"}
    if profile == "full_agent_profile":
        required.add("SAFETY")
    if has_compare:
        required.add("COMPARE")
    return frozenset(required)


async def create_release_gate(*, conn: Any = None, **fields: Any) -> dict[str, Any]:
    tenant = fields.get("tenant_id", "")
    release_id = fields["release_id"]
    profile = fields.get("profile", "router_quality_profile")
    if profile not in ALLOWED_PROFILES:
        raise DataIntegrityError(f"未知 Profile：{profile}")
    fingerprint = fields.get("candidate_fingerprint") or _candidate_fingerprint(fields)

    conflict = await _fetchone(
        "SELECT id FROM release_gates "
        "WHERE tenant_id=%s AND release_id=%s AND profile=%s AND candidate_fingerprint<>%s LIMIT 1",
        (tenant, release_id, profile, fingerprint), conn=conn,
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
    updates = ", ".join(
        f"{name}=EXCLUDED.{name}" for name in GATE_FIELDS if name not in {"id", "tenant_id", "created_at"}
    )
    row = await _fetchone(
        f"INSERT INTO release_gates ({columns}) VALUES ({placeholders}) "
        f"ON CONFLICT (tenant_id, release_id, profile, candidate_fingerprint) DO UPDATE SET {updates} "
        "WHERE release_gates.decision = 'PENDING' "
        "RETURNING *",
        values, conn=conn,
    )
    if row is None:
        # 冲突且已终态：DO UPDATE 的 WHERE 阻止覆盖，回读既有终态 Gate（幂等复用）
        prior = await _fetchone(
            "SELECT * FROM release_gates "
            "WHERE tenant_id=%s AND release_id=%s AND profile=%s AND candidate_fingerprint=%s LIMIT 1",
            (tenant, release_id, profile, fingerprint), conn=conn,
        )
        return _row(prior, GATE_FIELDS) or {"id": values[0], "decision": "PENDING"}
    return _row(row, GATE_FIELDS) or {"id": values[0], "decision": "PENDING"}


async def get_release_gate(*, gate_id: str, tenant_id: str, conn: Any = None) -> dict[str, Any] | None:
    row = await _fetchone(
        "SELECT * FROM release_gates WHERE id=%s AND tenant_id=%s",
        (gate_id, tenant_id), conn=conn,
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


async def list_evidence(*, gate_id: str, tenant_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT * FROM release_gate_evidence WHERE gate_id=%s AND tenant_id=%s "
        "ORDER BY evidence_type, evidence_id",
        (gate_id, tenant_id),
    )
    return [_row(row, EVIDENCE_FIELDS) or {} for row in rows]


async def list_approvals(*, gate_id: str, tenant_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT * FROM quality_approvals WHERE gate_id=%s AND tenant_id=%s ORDER BY created_at DESC",
        (gate_id, tenant_id),
    )
    return [_row(row, APPROVAL_FIELDS) or {} for row in rows]


async def get_gate_result_id(*, run_id: str, tenant_id: str, result_type: str, conn: Any = None) -> str:
    row = await _fetchone(
        "SELECT id FROM evaluation_gate_results "
        "WHERE run_id=%s AND tenant_id=%s AND result_type=%s ORDER BY created_at DESC LIMIT 1",
        (run_id, tenant_id, result_type), conn=conn,
    )
    return str(row[0]) if row else ""


async def load_evidence_payload(
    *, evidence_table: str, evidence_id: str, tenant_id: str, payload: Any = None, conn: Any = None
) -> Any:
    if evidence_table in VIRTUAL_EVIDENCE_TABLES:
        if payload is None:
            raise DataIntegrityError(f"虚拟证据缺少 payload：{evidence_table}")
        return payload
    if evidence_table not in EVIDENCE_TABLES:
        raise DataIntegrityError(f"evidence_table 不在白名单：{evidence_table}")
    row = await _fetchone(
        f"SELECT * FROM {evidence_table} WHERE id=%s AND tenant_id=%s",
        (evidence_id, tenant_id), conn=conn,
    )
    if row is None:
        raise DataIntegrityError(f"证据不存在或租户不匹配：{evidence_table}/{evidence_id}")
    return list(row)


async def verify_gate_evidence_sources(
    *, gate_id: str, tenant_id: str, conn: Any = None
) -> bool:
    """重新读取证据源并校验 hash；任一源变化即返回 False。"""
    rows = await _fetchall(
        "SELECT * FROM release_gate_evidence WHERE gate_id=%s AND tenant_id=%s",
        (gate_id, tenant_id), conn=conn,
    )
    for row in rows:
        evidence = _row(row, EVIDENCE_FIELDS) or {}
        table = str(evidence.get("evidence_table") or "")
        if table in VIRTUAL_EVIDENCE_TABLES:
            # V1：虚拟证据用持久化快照重算 hash，不再无条件跳过
            snapshot = _load(evidence.get("evidence_snapshot"), None)
            if snapshot is None or canonical_hash(snapshot) != evidence.get("evidence_hash"):
                return False
            continue
        payload = await load_evidence_payload(
            evidence_table=table,
            evidence_id=str(evidence.get("evidence_id") or ""),
            tenant_id=tenant_id,
            conn=conn,
        )
        if canonical_hash(payload) != evidence.get("evidence_hash"):
            return False
    return True


async def add_evidence(
    *, gate_id: str, tenant_id: str, evidence_type: str, evidence_table: str,
    evidence_id: str | None = None, evidence_payload: Any = None, conn: Any = None,
) -> dict[str, Any]:
    snapshot_json = None
    if evidence_table in VIRTUAL_EVIDENCE_TABLES:
        digest = canonical_hash(evidence_payload)
        evidence_id = digest
        snapshot_json = _dump(evidence_payload)  # 规范化快照，供 replay 复核
    else:
        payload = await load_evidence_payload(
            evidence_table=evidence_table, evidence_id=str(evidence_id or ""),
            tenant_id=tenant_id, conn=conn,
        )
        digest = canonical_hash(payload)
    values = (
        _new_id(), tenant_id, gate_id, evidence_type, evidence_table, str(evidence_id or ""),
        digest, datetime.now(timezone.utc), snapshot_json,
    )
    columns = ", ".join(EVIDENCE_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    # V1 Evidence 不可变：冲突时只比对 hash，一致则幂等返回，不一致拒绝覆盖。
    row = await _fetchone(
        f"INSERT INTO release_gate_evidence ({columns}) VALUES ({placeholders}) "
        "ON CONFLICT (gate_id, evidence_type, evidence_table, evidence_id) DO NOTHING RETURNING *",
        values, conn=conn,
    )
    if row is None:
        prior = await _fetchone(
            "SELECT * FROM release_gate_evidence "
            "WHERE gate_id=%s AND tenant_id=%s AND evidence_type=%s AND evidence_table=%s AND evidence_id=%s LIMIT 1",
            (gate_id, tenant_id, evidence_type, evidence_table, str(evidence_id or "")), conn=conn,
        )
        prior_row = _row(prior, EVIDENCE_FIELDS) or {}
        if str(prior_row.get("evidence_hash") or "") != digest:
            raise DataIntegrityError("证据 hash 与既有记录不一致，拒绝覆盖")
        return prior_row
    return _row(row, EVIDENCE_FIELDS) or {"id": values[0], "evidence_hash": digest}


async def _validate_compare_binding(
    *, gate: dict[str, Any], tenant_id: str, conn: Any,
    compare_id: str | None = None,
) -> None:
    # 判决阶段必须传入 evidence-bound ID；缺省仅兼容旧调用，不用于 Gate 决策。
    compare_id = str(compare_id if compare_id is not None else gate.get("compare_result_id") or "")
    if not compare_id:
        return
    compare_row = await _fetchone(
        "SELECT id, run_id, result_detail FROM evaluation_gate_results "
        "WHERE id=%s AND tenant_id=%s AND result_type='COMPARE'",
        (compare_id, tenant_id), conn=conn,
    )
    if compare_row is None:
        raise DataIntegrityError("compare_result_id 不存在或不是 COMPARE 结果")
    detail = _load(compare_row[2], {}) or {}
    if str(compare_row[1] or "") != str(gate.get("candidate_run_id") or ""):
        raise DataIntegrityError("Compare 记录 run_id 与 Candidate Run 不一致")
    if str(detail.get("candidate_run_id") or "") != str(gate.get("candidate_run_id") or ""):
        raise DataIntegrityError("Compare 与 Candidate Run 不一致")
    if str(detail.get("baseline_run_id") or "") != str(gate.get("baseline_run_id") or ""):
        raise DataIntegrityError("Compare 与 Baseline Run 不一致")
    if detail.get("comparable") is not True:
        raise DataIntegrityError("Compare 结果不可比，不能作为发布证据")

    candidate = await _fetchone(
        "SELECT dataset_sha256, evaluator_version, profile FROM evaluation_runs WHERE id=%s AND tenant_id=%s",
        (gate["candidate_run_id"], tenant_id), conn=conn,
    )
    baseline = await _fetchone(
        "SELECT dataset_sha256, evaluator_version, profile FROM evaluation_runs WHERE id=%s AND tenant_id=%s",
        (gate["baseline_run_id"], tenant_id), conn=conn,
    ) if gate.get("baseline_run_id") else None
    if candidate is None or baseline is None:
        raise DataIntegrityError("Compare 的 Candidate/Baseline Run 不存在")
    if tuple(candidate) != tuple(baseline):
        raise DataIntegrityError("Candidate 与 Baseline 的数据集/评分器/Profile 不一致")


async def replay_release_gate_decision(
    *, gate_id: str, tenant_id: str, conn: Any = None
) -> dict[str, Any]:
    """纯只读复算：从证据链重算判决，不写 gate，不调用外部部署。"""
    try:
        computed = await _compute_release_gate_decision(
            gate_id=gate_id, tenant_id=tenant_id, conn=conn, strict_virtual=True, replay=True
        )
    except DataIntegrityError as exc:
        return {
            "gate_id": gate_id,
            "tenant_id": tenant_id,
            "stored_decision": "",
            "replay_decision": "",
            "replay_reasons": [],
            "matches": False,
            "verdict": str(getattr(exc, "code", "EVIDENCE_INVALID")),
        }
    except Exception:  # noqa: BLE001 — replay 必须将未知异常收敛为结构化分类
        return {
            "gate_id": gate_id,
            "tenant_id": tenant_id,
            "stored_decision": "",
            "replay_decision": "",
            "replay_reasons": [],
            "matches": False,
            "verdict": "REPLAY_ERROR",
        }

    stored = str(computed["gate"].get("decision") or "")
    matches = stored == computed["decision"]
    if matches:
        verdict = "MATCH"
    elif computed["decision"] == "INCONCLUSIVE":
        verdict = "EVIDENCE_INVALID"
    else:
        verdict = "DECISION_MISMATCH"
    return {
        "gate_id": gate_id,
        "tenant_id": tenant_id,
        "stored_decision": stored,
        "replay_decision": computed["decision"],
        "replay_reasons": computed["reasons"],
        "matches": matches,
        "verdict": verdict,
    }


async def _compute_release_gate_decision(
    *, gate_id: str, tenant_id: str, conn: Any = None,
    strict_virtual: bool = False, replay: bool = False,
) -> dict[str, Any]:
    """replay=True 时只用历史证据快照复算，禁止读取当前 Policy/Registry。"""
    gate = await get_release_gate(gate_id=gate_id, tenant_id=tenant_id, conn=conn)
    if gate is None:
        raise DataIntegrityError("release gate 不存在")

    evidence_rows = await _fetchall(
        "SELECT * FROM release_gate_evidence WHERE gate_id=%s AND tenant_id=%s",
        (gate_id, tenant_id), conn=conn,
    )
    if not evidence_rows:
        raise DataIntegrityError("release gate 缺少证据引用")
    typed_rows = [_row(row, EVIDENCE_FIELDS) or {} for row in evidence_rows]
    for evidence in typed_rows:
        evidence_table = str(evidence.get("evidence_table") or "")
        if evidence_table in VIRTUAL_EVIDENCE_TABLES:
            # V1：replay 必须与 verify/Deploy 一致 fail-closed（无快照不得返回 MATCH）。
            # decide 时 policy/deployment 由当场加载并单独校验，故仅 replay 严格模式检查快照。
            snapshot = _load(evidence.get("evidence_snapshot"), None)
            if strict_virtual and snapshot is None:
                raise DataIntegrityError(
                    "虚拟证据缺少快照（LEGACY_UNVERIFIABLE），无法 replay 验证"
                )
            if snapshot is not None and canonical_hash(snapshot) != evidence.get("evidence_hash"):
                raise DataIntegrityError("虚拟证据快照 hash 与记录不一致")
            continue
        payload = await load_evidence_payload(
            evidence_table=evidence_table,
            evidence_id=str(evidence.get("evidence_id") or ""),
            tenant_id=tenant_id, payload=None, conn=conn,
        )
        if canonical_hash(payload) != evidence.get("evidence_hash"):
            raise DataIntegrityError("证据 hash 与源记录不一致")

    required = required_evidence_types(
        profile=str(gate["profile"]), has_compare=bool(gate.get("compare_result_id"))
    )
    present = {str(row.get("evidence_type") or "") for row in typed_rows}
    missing = required - present
    if missing:
        raise DataIntegrityError("缺少必需证据：" + ",".join(sorted(missing)))

    candidate_run = await _fetchone(
        "SELECT run_status, evidence_status, profile FROM evaluation_runs "
        "WHERE id=%s AND tenant_id=%s",
        (gate["candidate_run_id"], tenant_id), conn=conn,
    )
    if candidate_run is None:
        raise DataIntegrityError("候选 Run 不存在或租户不匹配")
    if candidate_run[0] != "COMPLETED" or candidate_run[1] != "COMPLETE":
        raise DataIntegrityError("候选 Run 未完成或证据不完整")
    if str(candidate_run[2] or "") != str(gate["profile"] or ""):
        raise DataIntegrityError("候选 Run Profile 与 Release Gate 不一致")

    run_gate_evidence = [
        row for row in typed_rows if str(row.get("evidence_type") or "") == "RUN_GATE"
    ]
    if len(run_gate_evidence) != 1:
        raise DataIntegrityError("Release Gate 必须绑定唯一 RUN_GATE 证据")
    bound = run_gate_evidence[0]
    if str(bound.get("evidence_table") or "") != "evaluation_gate_results":
        raise DataIntegrityError("RUN_GATE 证据表不合法")
    bound_id = str(bound.get("evidence_id") or "")
    if not bound_id:
        raise DataIntegrityError("RUN_GATE 证据缺少 evidence_id")

    # 决策只消费 Gate 创建时绑定的那条记录，不再按 run_id 取最新；
    # 该记录的 hash 已在上方按 evidence_id 复核，新增/变更 RUN_GATE 都不会被偷偷消费。
    run_gate = await _fetchone(
        "SELECT decision, result_detail FROM evaluation_gate_results "
        "WHERE id=%s AND run_id=%s AND tenant_id=%s AND result_type='RUN_GATE'",
        (bound_id, gate["candidate_run_id"], tenant_id), conn=conn,
    )
    if run_gate is None:
        raise DataIntegrityError("绑定的 RUN_GATE 证据不存在或与 Candidate Run 不一致")
    if gate["profile"] == "full_agent_profile":
        detail = _load(run_gate[1], {}) or {}
        if detail.get("safety_status") != "PASS":
            raise DataIntegrityError("full_agent_profile 要求 Safety PASS")

    compare_evidence = [
        row for row in typed_rows if str(row.get("evidence_type") or "") == "COMPARE"
    ]
    bound_compare_id = ""
    if gate.get("compare_result_id"):
        if len(compare_evidence) != 1:
            raise DataIntegrityError("Release Gate 必须绑定唯一 COMPARE 证据")
        compare_bound = compare_evidence[0]
        if str(compare_bound.get("evidence_table") or "") != "evaluation_gate_results":
            raise DataIntegrityError("COMPARE 证据表不合法")
        bound_compare_id = str(compare_bound.get("evidence_id") or "")
        if not bound_compare_id:
            raise DataIntegrityError("COMPARE 证据缺少 evidence_id")
        if bound_compare_id != str(gate.get("compare_result_id") or ""):
            raise DataIntegrityError("COMPARE 证据与 Gate 字段不一致")

    await _validate_compare_binding(
        gate=gate, tenant_id=tenant_id, conn=conn, compare_id=bound_compare_id
    )

    policy_evidence = next(
        (row for row in typed_rows if row.get("evidence_type") == "POLICY"), None
    )
    if policy_evidence is None:
        raise DataIntegrityError("Release Gate 缺少 POLICY 证据")

    if replay:
        # 历史重放：只用持久化的 Policy 快照，绝不读当前策略文件。
        policy_snapshot = _load(policy_evidence.get("evidence_snapshot"), None) or {}
        if (
            not policy_snapshot.get("policy_hash")
            or "regression_enabled" not in policy_snapshot
            or "baseline_required" not in policy_snapshot
        ):
            raise DataIntegrityError(
                "POLICY 快照缺少 policy_hash/regression_enabled/baseline_required（LEGACY_UNVERIFIABLE），无法 replay 验证",
                code="EVIDENCE_INVALID",
            )
        # 与 DECIDE 使用完全相同的公式：enabled AND baseline_required。
        # 两个字段独立，缺一不可（enabled=false + baseline_required=true 时不得误判）。
        baseline_required = bool(
            policy_snapshot["regression_enabled"] and policy_snapshot["baseline_required"]
        )
        # hash 一致性已由上方虚拟证据快照校验（505-506）保证
    else:
        policy, policy_hash = load_policy("eval/gate_policy.json")
        current_snapshot = _load(policy_evidence.get("evidence_snapshot"), None) or {}
        bound_policy_hash = str(current_snapshot.get("policy_hash") or "")
        if not bound_policy_hash:
            raise DataIntegrityError("POLICY 证据缺少 policy_hash，无法校验", code="EVIDENCE_INVALID")
        if bound_policy_hash != policy_hash:
            raise DataIntegrityError(
                "Release Gate 的 Policy Hash 与当前策略不一致",
                code="POLICY_VERSION_MISMATCH",
            )
        baseline_required = bool(policy.regression.enabled and policy.regression.baseline_required)

    decision = str(run_gate[0])
    reasons = ["candidate RUN_GATE=" + decision]
    if replay:
        # 历史重放：只用持久化的 Deployment 快照，不读当前可信注册表。
        deployment_evidence = next(
            (row for row in typed_rows if row.get("evidence_type") == "DEPLOYMENT"), None
        )
        deployment_snapshot = _load(
            (deployment_evidence or {}).get("evidence_snapshot"), None
        ) or {}
        provenance = str(deployment_snapshot.get("provenance") or "")
        if not provenance:
            raise DataIntegrityError("DEPLOYMENT 快照缺少 provenance，无法 replay 验证", code="EVIDENCE_INVALID")
        provenance_reasons = ["replayed from historical deployment snapshot"]
    else:
        provenance, provenance_reasons = deployment_provenance(fields=gate)
    reasons.append(f"deployment_provenance={provenance}")
    reasons.extend(provenance_reasons)
    if provenance == "UNVERIFIED" and _DECISION_RANK["INCONCLUSIVE"] < _DECISION_RANK.get(decision, 0):
        decision = "INCONCLUSIVE"
    if bound_compare_id:
        compare_row = await _fetchone(
            "SELECT decision FROM evaluation_gate_results WHERE id=%s AND tenant_id=%s AND result_type='COMPARE'",
            (bound_compare_id, tenant_id), conn=conn,
        )
        compare_decision = str(compare_row[0]) if compare_row else "ERROR"
        reasons.append("compare=" + compare_decision)
        if _DECISION_RANK.get(compare_decision, 0) < _DECISION_RANK.get(decision, 0):
            decision = compare_decision
    else:
        reasons.append("regression_status=NOT_RUN（未配置 compare_result_id）")
        if baseline_required:
            reasons.append("baseline_required=true 但缺少 Compare 证据")
            decision = "INCONCLUSIVE"

    return {"gate": gate, "decision": decision, "reasons": reasons}


async def decide_release_gate(*, gate_id: str, tenant_id: str, conn: Any = None) -> dict[str, Any]:
    """计算并写回判决；只读复算请使用 replay_release_gate_decision()。"""
    computed = await _compute_release_gate_decision(
        gate_id=gate_id, tenant_id=tenant_id, conn=conn
    )
    decision = computed["decision"]
    reasons = computed["reasons"]
    # V1 Gate 终态不可变：只有 PENDING 可写判决；终态 Gate 底层写入一律拒绝。
    changed = await _execute(
        "UPDATE release_gates SET decision=%s, reasons=%s, decided_at=%s "
        "WHERE id=%s AND tenant_id=%s AND decision='PENDING'",
        (decision, _dump(reasons), datetime.now(timezone.utc), gate_id, tenant_id), conn=conn,
    )
    if changed == 0:
        raise DataIntegrityError("Gate 已有终态判决，不得重新判决；请新建 release_id")
    updated = await get_release_gate(gate_id=gate_id, tenant_id=tenant_id, conn=conn)
    return updated or {"id": gate_id, "decision": decision, "reasons": reasons}


async def evaluate_release_gate(*, fields: dict[str, Any]) -> dict[str, Any]:
    """创建/获取 Gate、写证据、判决在同一事务内完成。

    V1 Gate 终态不可变：同幂等键已产生终态判决时幂等返回既有 Gate，
    不写证据、不重判；需新判决必须新建 release_id（新 Gate 身份）。
    """
    tenant = fields["tenant_id"]
    fingerprint = fields.get("candidate_fingerprint") or _candidate_fingerprint(fields)
    profile = fields.get("profile", "router_quality_profile")
    async with _pool().connection() as conn:
        async with conn.transaction():
            prior = await _fetchone(
                "SELECT * FROM release_gates "
                "WHERE tenant_id=%s AND release_id=%s AND profile=%s AND candidate_fingerprint=%s LIMIT 1",
                (tenant, fields["release_id"], profile, fingerprint), conn=conn,
            )
            prior_gate = _row(prior, GATE_FIELDS) or {}
            if str(prior_gate.get("decision") or "PENDING") != "PENDING":
                return prior_gate
            gate = await create_release_gate(conn=conn, **fields)
            existing_rows = await _fetchall(
                "SELECT * FROM release_gate_evidence WHERE gate_id=%s AND tenant_id=%s",
                (gate["id"], tenant), conn=conn,
            )
            present_types = {
                str((_row(row, EVIDENCE_FIELDS) or {}).get("evidence_type") or "")
                for row in existing_rows
            }
            if "RUN_GATE" not in present_types:
                await add_evidence(
                    gate_id=gate["id"], tenant_id=tenant, evidence_type="RUN",
                    evidence_table="evaluation_runs", evidence_id=fields["candidate_run_id"], conn=conn,
                )
                run_gate_id = await get_gate_result_id(
                    run_id=fields["candidate_run_id"], tenant_id=tenant,
                    result_type="RUN_GATE", conn=conn,
                )
                await add_evidence(
                    gate_id=gate["id"], tenant_id=tenant, evidence_type="RUN_GATE",
                    evidence_table="evaluation_gate_results", evidence_id=run_gate_id, conn=conn,
                )
                if fields.get("profile") == "full_agent_profile":
                    await add_evidence(
                        gate_id=gate["id"], tenant_id=tenant, evidence_type="SAFETY",
                        evidence_table="evaluation_gate_results", evidence_id=run_gate_id, conn=conn,
                    )
                provenance, _ = deployment_provenance(fields=fields)
                deployment_values = (
                    str(fields.get("deployment_id") or ""),
                    str(fields.get("environment") or ""),
                    str(fields.get("image_digest") or ""),
                    str(fields.get("service_config_version") or ""),
                    provenance,
                )
                inserted = await _fetchone(
                    """
                    INSERT INTO evaluation_run_deployments
                        (id, tenant_id, run_id, deployment_id, environment, image_digest,
                         service_config_version, provenance)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (tenant_id, run_id) DO NOTHING
                    RETURNING id
                    """,
                    (_new_id(), tenant, fields["candidate_run_id"]) + deployment_values,
                    conn=conn,
                )
                if inserted is None:
                    existing = await _fetchone(
                        "SELECT deployment_id, environment, image_digest, service_config_version, provenance "
                        "FROM evaluation_run_deployments WHERE tenant_id=%s AND run_id=%s",
                        (tenant, fields["candidate_run_id"]), conn=conn,
                    )
                    if existing is None or tuple(str(value or "") for value in existing) != deployment_values:
                        raise DataIntegrityError("同一 Run 的部署归属已存在且不一致，拒绝覆盖")
                for metric_id in fields.get("metric_ids", []):
                    await add_evidence(
                        gate_id=gate["id"], tenant_id=tenant, evidence_type="METRIC",
                        evidence_table="evaluation_run_metrics", evidence_id=metric_id, conn=conn,
                    )
                for score_id in fields.get("score_ids", []):
                    await add_evidence(
                        gate_id=gate["id"], tenant_id=tenant, evidence_type="SCORE",
                        evidence_table="evaluation_scores", evidence_id=score_id, conn=conn,
                    )
                # V1 replay 需要历史判决真正使用的 Policy 配置，不只 hash。
                # 只存影响 P2 判决的最小字段集，不复制整个系统配置。
                _policy, _policy_hash = load_policy("eval/gate_policy.json")
                await add_evidence(
                    gate_id=gate["id"], tenant_id=tenant, evidence_type="POLICY",
                    evidence_table="policy",
                    evidence_payload={
                        "policy_hash": _policy_hash,
                        "regression_enabled": _policy.regression.enabled,
                        "baseline_required": _policy.regression.baseline_required,
                    },
                    conn=conn,
                )
                await add_evidence(
                    gate_id=gate["id"], tenant_id=tenant, evidence_type="DEPLOYMENT",
                    evidence_table="deployment",
                    evidence_payload={
                        "deployment_id": fields.get("deployment_id", ""),
                        "image_digest": fields.get("image_digest", ""),
                        "environment": fields.get("environment", ""),
                        "service_config_version": fields.get("service_config_version", ""),
                        "provenance": provenance,
                    },
                    conn=conn,
                )
                if fields.get("compare_result_id"):
                    await add_evidence(
                        gate_id=gate["id"], tenant_id=tenant, evidence_type="COMPARE",
                        evidence_table="evaluation_gate_results",
                        evidence_id=fields["compare_result_id"], conn=conn,
                    )
            return await decide_release_gate(gate_id=gate["id"], tenant_id=tenant, conn=conn)


async def record_approval(
    *, gate_id: str, tenant_id: str, actor: str, state: str, reason: str = ""
) -> dict[str, Any]:
    if state not in APPROVAL_STATES:
        if state in LEGACY_APPROVAL_STATES:
            raise DataIntegrityError("V1 不再接受风险接受；历史记录仅供审计读取")
        raise DataIntegrityError(f"未知审批状态：{state}")
    async with _pool().connection() as conn:
        async with conn.transaction():
            gate_row = await _fetchone(
                "SELECT * FROM release_gates WHERE id=%s AND tenant_id=%s FOR UPDATE",
                (gate_id, tenant_id), conn=conn,
            )
            gate = _row(gate_row, GATE_FIELDS)
            if gate is None:
                raise DataIntegrityError("release gate 不存在")
            if state == "APPROVED" and gate["decision"] != "PASS":
                raise DataIntegrityError("Gate 非 PASS，不得 APPROVED")

            evidence_rows = await _fetchall(
                "SELECT evidence_type, evidence_id, evidence_hash FROM release_gate_evidence "
                "WHERE gate_id=%s AND tenant_id=%s ORDER BY evidence_type, evidence_id",
                (gate_id, tenant_id), conn=conn,
            )
            created_at = datetime.now(timezone.utc)
            audit_payload = {
                "gate_id": gate_id, "decision": gate["decision"], "state": state,
                "actor": actor, "reason": reason, "created_at": created_at,
                "evidence": [list(row) for row in evidence_rows],
            }
            values = (
                _new_id(), tenant_id, gate_id, actor, state, reason,
                canonical_hash(audit_payload), created_at,
            )
            columns = ", ".join(APPROVAL_FIELDS)
            placeholders = ", ".join(["%s"] * len(values))
            row = await _fetchone(
                f"INSERT INTO quality_approvals ({columns}) VALUES ({placeholders}) RETURNING *",
                values, conn=conn,
            )
            return _row(row, APPROVAL_FIELDS) or {"id": values[0], "state": state}


async def build_scorecard(
    *, tenant_id: str, scope_key: str, environment: str, profile: str,
    window_start: datetime, window_end: datetime,
    deployment_id: str = "", image_digest: str = "", service_config_version: str = "",
    metric_version: str = "v1",
) -> dict[str, Any]:
    rows = await _fetchall(
        """
        WITH valid_runs AS (
            SELECT r.id, m.aggregate_value AS metric_value, g.decision
            FROM evaluation_runs r
            LEFT JOIN evaluation_run_metrics m
              ON m.run_id=r.id AND m.tenant_id=r.tenant_id
              AND m.name='route_accuracy' AND m.metric_version=%s
            LEFT JOIN (
                SELECT DISTINCT ON (run_id, tenant_id) run_id, tenant_id, decision
                FROM evaluation_gate_results
                WHERE result_type='RUN_GATE'
                ORDER BY run_id, tenant_id, created_at DESC
            ) g ON g.run_id=r.id AND g.tenant_id=r.tenant_id
            LEFT JOIN evaluation_run_deployments d
              ON d.run_id=r.id AND d.tenant_id=r.tenant_id
            WHERE r.tenant_id=%s AND r.created_at>=%s AND r.created_at<=%s
              AND r.profile=%s AND r.run_status='COMPLETED' AND r.evidence_status='COMPLETE'
              AND d.provenance='VERIFIED'
              AND (%s::text IS NULL OR d.environment=%s)
              AND (%s::text IS NULL OR d.deployment_id=%s)
              AND (%s::text IS NULL OR d.service_config_version=%s)
              AND (%s::text IS NULL OR COALESCE(d.image_digest, r.image_digest)=%s)
        )
        SELECT id, metric_value, decision FROM valid_runs
        """,
        (
            metric_version, tenant_id, window_start, window_end, profile,
            environment or None, environment or None,
            deployment_id or None, deployment_id or None,
            service_config_version or None, service_config_version or None,
            image_digest or None, image_digest or None,
        ),
    )
    values = [float(row[1]) for row in rows if row[1] is not None]
    snapshot = {
        "environment_scope": environment,
        "run_count": len(rows),
        "pass_count": sum(1 for row in rows if row[2] == "PASS"),
        "route_accuracy_mean": sum(values) / len(values) if values else None,
        "metric_sample_count": len(values),
    }
    values_row = (
        _new_id(), tenant_id, scope_key, environment, profile, deployment_id, image_digest,
        service_config_version, metric_version, window_start, window_end, _dump(snapshot),
        _dump([str(row[0]) for row in rows]), datetime.now(timezone.utc),
    )
    columns = ", ".join(SCORECARD_FIELDS)
    placeholders = ", ".join(["%s"] * len(values_row))
    row = await _fetchone(
        f"""
        INSERT INTO quality_scorecards ({columns}) VALUES ({placeholders})
        ON CONFLICT (
            tenant_id, scope_key, environment, profile,
            window_start, window_end, deployment_id, image_digest, service_config_version,
            metric_version
        ) DO UPDATE SET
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


def compare_environment_scorecards(cards: list[dict[str, Any]]) -> dict[str, Any]:
    """按可比身份分组；每组必须至少两个不同环境且每个环境仅一份快照。"""
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for card in cards:
        key = (
            card.get("scope_key"), card.get("profile"),
            card.get("window_start"), card.get("window_end"),
            card.get("image_digest"), card.get("service_config_version"),
            card.get("metric_version"),
        )
        groups.setdefault(key, []).append(card)

    result_groups = []
    for key, group in groups.items():
        environments = [str(card.get("environment") or "") for card in group]
        distinct = set(environments)
        comparable = (
            len(distinct) >= 2
            and all(environments.count(env) == 1 for env in distinct)
        )
        if not comparable:
            reason = "组内环境不足或同一环境存在多份快照"
        elif len(distinct) != len(group):
            reason = "同一环境重复"
        else:
            reason = ""
        result_groups.append(
            {
                "key": list(key), "comparable": comparable and not reason,
                "reason": reason, "items": group,
            }
        )

    overall = any(group["comparable"] for group in result_groups)
    reason = "" if overall else "没有可比的环境分组"
    return {"comparable": overall, "reason": reason, "groups": result_groups, "items": cards}
