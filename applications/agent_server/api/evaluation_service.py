# -*- coding: utf-8 -*-
"""评测运行记录服务（migration 023 + 024 的独占读写层）。

只存平台侧归属与门禁判决；Experiment/Trace/Score 正文在 Langfuse。
连接池与 agent_server 其余模块共用 psycopg AsyncConnectionPool（**不是 asyncpg**），
无连接时显式报错，不静默返回空结果。

P0-2 完整性纪律：

* ``evaluation_scores`` 只写逐 Case Score；Run 汇总写 ``evaluation_run_metrics``。
* NaN / Infinity / 缺失值一律拒绝，不落 0。
* ``link_langfuse_ids`` 返回真实更新行数；错绑/重复/空关联按数据完整性错误处理。
* 详情类接口全部要求显式 tenant_id——跨租户访问返回空/404，不靠调用方"记得传"。
"""

from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

from agent_core.logging import get_logger
from agent_runtime.db import get_pool

logger = get_logger(__name__)

_RUN_FIELDS = (
    "id", "tenant_id", "git_commit", "config_fingerprint", "dataset_path", "dataset_sha256",
    "case_count", "case_order_hash", "schema_version", "parser_version", "config_version",
    "evaluator_config_version", "policy_version", "policy_hash", "langfuse_experiment_id",
    "langfuse_experiment_url", "run_status", "metadata_snapshot", "created_at", "completed_at",
    "evidence_status",  # 024：ADD COLUMN 追加在末尾，SELECT * 的列序必须同步
    # 025：同样按 ADD COLUMN 顺序追加，tuple 行映射才能对齐
    "dataset_version",
    "evaluator_version",
    "agent_version",
    "image_digest",
    "profile",
    "is_baseline",
    "cancel_requested",
    "timeout_minutes",
    "completed_score_at",
    # 032：Worker Lease 字段按 ADD COLUMN 顺序追加
    "worker_id",
    "lease_until",
    "heartbeat_at",
)
_CASE_FIELDS = (
    "id", "tenant_id", "run_id", "dataset_item_id", "execution_id", "trace_id", "case_status",
    "error_code", "latency_ms", "attempt", "output", "created_at",
    "forensic_snapshot",  # 024：同上，追加在末尾
)
_SCORE_FIELDS = (
    "id", "tenant_id", "run_id", "case_id", "name", "value", "metric_version",
    "evaluator_config_version", "langfuse_score_id", "score_id", "scored_at",
    "persist_status", "metadata",
)
_METRIC_FIELDS = (
    "id", "tenant_id", "run_id", "name", "aggregate_value", "sample_count",
    "metric_version", "evaluator_config_version", "statistics", "created_at",
)
_GATE_FIELDS = (
    "id", "tenant_id", "run_id", "policy_version", "decision", "result_detail", "created_at",
    "result_type",  # 026：ALTER TABLE 追加在末尾
)
RUN_GATE = "RUN_GATE"
COMPARE_GATE = "COMPARE"

EVIDENCE_PENDING = "PENDING"
EVIDENCE_COMPLETE = "COMPLETE"
EVIDENCE_PARTIAL = "PARTIAL"
EVIDENCE_ERROR = "ERROR"
_EVIDENCE_STATUSES = frozenset(
    {EVIDENCE_PENDING, EVIDENCE_COMPLETE, EVIDENCE_PARTIAL, EVIDENCE_ERROR}
)


class DataIntegrityError(ValueError):
    """外部 Score 关联/写入违反数据完整性（重复、错绑、空关联、非法数值）。"""


class RunPage(list):
    """保留 list 语义（len / 迭代）的同时携带真实 COUNT，避免 ``total=len(page)`` 假绿。"""

    def __init__(self, items: list[dict[str, Any]], total: int) -> None:
        super().__init__(items)
        self.total = total


def new_id() -> str:
    return uuid.uuid4().hex


def _pool():
    pool = get_pool()
    if pool is None:
        raise RuntimeError("Evaluation 存储未初始化：数据库连接池不可用")
    return pool


def _row(row: Any, fields: tuple[str, ...]) -> dict[str, Any] | None:
    if row is None:
        return None
    if isinstance(row, Mapping):
        return dict(row)
    if hasattr(row, "keys"):
        return dict(zip(row.keys(), row))
    return dict(zip(fields, row))


def _dump(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, sort_keys=True)


def _finite(value: Any, label: str) -> float:
    """拒绝 NaN / Infinity / 缺失 / 非数值；绝不静默写 0。"""
    if value is None or isinstance(value, bool):
        raise DataIntegrityError(f"{label} 缺失或非数值")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise DataIntegrityError(f"{label} 非数值：{value!r}") from exc
    if not math.isfinite(number):
        raise DataIntegrityError(f"{label} 非有限值：{value!r}")
    return number


def _nonempty(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DataIntegrityError(f"{label} 不能为空")
    return value


async def _fetchone(sql: str, params: tuple[Any, ...]) -> Any:
    async with _pool().connection() as conn:
        cursor = await conn.execute(sql, params)
        return await cursor.fetchone()


async def _fetchall(sql: str, params: tuple[Any, ...]) -> list[Any]:
    async with _pool().connection() as conn:
        cursor = await conn.execute(sql, params)
        return list(await cursor.fetchall())


async def _execute(sql: str, params: tuple[Any, ...]) -> None:
    async with _pool().connection() as conn:
        await conn.execute(sql, params)


async def _execute_rowcount(sql: str, params: tuple[Any, ...]) -> int:
    async with _pool().connection() as conn:
        cursor = await conn.execute(sql, params)
        return int(cursor.rowcount or 0)


async def create_run(**fields: Any) -> dict[str, Any]:
    values = (
        fields.get("id") or new_id(),
        fields.get("tenant_id", ""),
        fields.get("git_commit", ""),
        fields.get("config_fingerprint", ""),
        fields.get("dataset_path", ""),
        fields.get("dataset_sha256", ""),
        int(fields.get("case_count", 0)),
        fields.get("case_order_hash", ""),
        fields.get("schema_version", ""),
        fields.get("parser_version", ""),
        fields.get("config_version", ""),
        fields.get("evaluator_config_version", ""),
        fields.get("policy_version", ""),
        fields.get("policy_hash", ""),
        fields.get("langfuse_experiment_id", ""),
        fields.get("langfuse_experiment_url", ""),
        fields.get("run_status", "CREATED"),
        _dump(fields.get("metadata_snapshot")),
        fields.get("created_at") or datetime.now(timezone.utc),
        fields.get("completed_at"),
        fields.get("evidence_status", EVIDENCE_PENDING),
        fields.get("dataset_version", "golden.v1"),
        fields.get("evaluator_version", ""),
        fields.get("agent_version", ""),
        fields.get("image_digest", ""),
        fields.get("profile", "router_quality_profile"),
        bool(fields.get("is_baseline", False)),
        bool(fields.get("cancel_requested", False)),
        int(fields.get("timeout_minutes", 30)),
        fields.get("completed_score_at"),
        fields.get("worker_id", ""),
        fields.get("lease_until"),
        fields.get("heartbeat_at"),
    )
    columns = ", ".join(_RUN_FIELDS)  # 列序与字段表必须逐项对齐（含 024 新增列）
    placeholders = ", ".join(["%s"] * len(values))
    row = await _fetchone(f"INSERT INTO evaluation_runs ({columns}) VALUES ({placeholders}) RETURNING *", values)
    return _row(row, _RUN_FIELDS) or {"id": values[0], "run_status": values[16]}


_TERMINAL_RUN_STATUSES = ("COMPLETED", "ERROR", "INCOMPLETE", "CANCELLED", "TIMEOUT")


async def update_run_status(
    run_id: str,
    status: str,
    *,
    tenant_id: str | None = None,
    completed_at: datetime | None = None,
) -> int:
    """统一状态写入；终态不可回退，返回实际更新行数。"""
    sql = (
        "UPDATE evaluation_runs SET run_status=%s, completed_at=COALESCE(%s, completed_at) "
        "WHERE id=%s AND NOT (run_status = ANY(%s))"
    )
    params: tuple[Any, ...] = (status, completed_at, run_id, list(_TERMINAL_RUN_STATUSES))
    if tenant_id is not None:
        sql += " AND tenant_id=%s"
        params += (tenant_id,)
    return await _execute_rowcount(sql, params)


async def update_run_fingerprints(
    *,
    run_id: str,
    tenant_id: str,
    config_fingerprint: str,
    policy_version: str,
    policy_hash: str,
    evaluator_config_version: str,
    evaluator_version: str = "",
    agent_version: str = "",
    image_digest: str = "",
) -> int:
    """异步路径回填服务端指纹；字段与同步 create_run 路径保持一致。"""
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(conn, run_id=run_id, tenant_id=tenant_id)
            cursor = await conn.execute(
                """
                UPDATE evaluation_runs
                SET config_fingerprint=%s, policy_version=%s, policy_hash=%s,
                    evaluator_config_version=%s, evaluator_version=%s,
                    agent_version=CASE WHEN %s='' THEN agent_version ELSE %s END,
                    image_digest=CASE WHEN %s='' THEN image_digest ELSE %s END
                WHERE id=%s AND tenant_id=%s
                """,
                (
                    config_fingerprint, policy_version, policy_hash, evaluator_config_version,
                    evaluator_version, agent_version, agent_version, image_digest, image_digest,
                    run_id, tenant_id,
                ),
            )
            return int(cursor.rowcount or 0)


async def request_cancel(*, run_id: str, tenant_id: str) -> int:
    sql = (
        "UPDATE evaluation_runs SET cancel_requested=true "
        "WHERE id=%s AND tenant_id=%s AND NOT (run_status = ANY(%s))"
    )
    return await _execute_rowcount(
        sql, (run_id, tenant_id, list(_TERMINAL_RUN_STATUSES))
    )


async def is_cancel_requested(*, run_id: str, tenant_id: str) -> bool:
    row = await _fetchone(
        "SELECT cancel_requested FROM evaluation_runs WHERE id=%s AND tenant_id=%s",
        (run_id, tenant_id),
    )
    return bool(row and row[0])


async def mark_orphan_runs(*, tenant_id: str) -> int:
    """只回收租约已过期的 Run，绝不误杀其他 Pod 正在执行的任务。"""
    return await _execute_rowcount(
        "UPDATE evaluation_runs SET run_status='ERROR', completed_at=now(), "
        "worker_id='', lease_until=NULL, heartbeat_at=NULL "
        "WHERE tenant_id=%s AND NOT (run_status = ANY(%s)) "
        "AND lease_until IS NOT NULL AND lease_until < now()",
        (tenant_id, list(_TERMINAL_RUN_STATUSES)),
    )


async def acquire_run_lease(
    *, run_id: str, tenant_id: str, worker_id: str, lease_seconds: int = 900
) -> bool:
    rowcount = await _execute_rowcount(
        "UPDATE evaluation_runs SET worker_id=%s, lease_until=now() + (%s * interval '1 second'), "
        "heartbeat_at=now() WHERE id=%s AND tenant_id=%s "
        "AND NOT (run_status = ANY(%s)) "
        "AND (worker_id='' OR worker_id=%s OR lease_until IS NULL OR lease_until < now())",
        (worker_id, lease_seconds, run_id, tenant_id, list(_TERMINAL_RUN_STATUSES), worker_id),
    )
    return rowcount == 1


async def renew_run_lease(
    *, run_id: str, tenant_id: str, worker_id: str, lease_seconds: int = 900
) -> bool:
    rowcount = await _execute_rowcount(
        "UPDATE evaluation_runs SET lease_until=now() + (%s * interval '1 second'), "
        "heartbeat_at=now() WHERE id=%s AND tenant_id=%s AND worker_id=%s "
        "AND NOT (run_status = ANY(%s))",
        (lease_seconds, run_id, tenant_id, worker_id, list(_TERMINAL_RUN_STATUSES)),
    )
    return rowcount == 1


async def assert_run_lease(
    *, run_id: str, tenant_id: str, worker_id: str
) -> bool:
    """确认当前 Worker 仍持有有效租约；用于长任务执行期的 ownership 检查。"""
    row = await _fetchone(
        "SELECT 1 FROM evaluation_runs "
        "WHERE id=%s AND tenant_id=%s AND worker_id=%s "
        "  AND lease_until IS NOT NULL AND lease_until > now() "
        "  AND NOT (run_status = ANY(%s)) LIMIT 1",
        (run_id, tenant_id, worker_id, list(_TERMINAL_RUN_STATUSES)),
    )
    return row is not None


async def release_run_lease(*, run_id: str, tenant_id: str, worker_id: str) -> None:
    await _execute(
        "UPDATE evaluation_runs SET worker_id='', lease_until=NULL, heartbeat_at=NULL "
        "WHERE id=%s AND tenant_id=%s AND worker_id=%s",
        (run_id, tenant_id, worker_id),
    )


async def set_baseline(
    *,
    run_id: str,
    tenant_id: str,
    dataset_sha256: str,
    evaluator_version: str,
    profile: str,
) -> None:
    """同一租户/口径只保留一个 active baseline；校验、清旧、设新在同一事务内完成。"""
    lock_key = f"{tenant_id}|{dataset_sha256}|{evaluator_version}|{profile}"
    async with _pool().connection() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))
            cursor = await conn.execute(
                """
                SELECT 1 FROM evaluation_runs r
                WHERE r.id=%s AND r.tenant_id=%s
                  AND r.run_status='COMPLETED'
                  AND r.evidence_status='COMPLETE'
                  AND (
                    SELECT g.decision FROM evaluation_gate_results g
                    WHERE g.run_id=r.id AND g.tenant_id=r.tenant_id
                      AND g.result_type=%s
                    ORDER BY g.created_at DESC LIMIT 1
                  )='PASS'
                """,
                (run_id, tenant_id, RUN_GATE),
            )
            if await cursor.fetchone() is None:
                raise DataIntegrityError("baseline 必须是已完成、证据完整且 Gate PASS 的 Run")

            await conn.execute(
                "UPDATE evaluation_runs SET is_baseline=false "
                "WHERE tenant_id=%s AND dataset_sha256=%s AND evaluator_version=%s "
                "AND profile=%s AND is_baseline=true",
                (tenant_id, dataset_sha256, evaluator_version, profile),
            )
            cursor = await conn.execute(
                "UPDATE evaluation_runs SET is_baseline=true "
                "WHERE id=%s AND tenant_id=%s RETURNING id",
                (run_id, tenant_id),
            )
            if await cursor.fetchone() is None:
                raise DataIntegrityError("baseline 写入失败")


async def get_baseline(
    *,
    tenant_id: str,
    dataset_sha256: str,
    evaluator_version: str,
    profile: str,
) -> dict[str, Any] | None:
    row = await _fetchone(
        "SELECT * FROM evaluation_runs "
        "WHERE tenant_id=%s AND dataset_sha256=%s AND evaluator_version=%s "
        "AND profile=%s AND is_baseline=true AND evidence_status='COMPLETE' "
        "AND run_status='COMPLETED' "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, dataset_sha256, evaluator_version, profile),
    )
    return _row(row, _RUN_FIELDS)


async def list_case_scores(*, run_id: str, tenant_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT c.dataset_item_id, s.name, s.value, s.metric_version, "
        "s.id AS row_id, s.score_id, s.langfuse_score_id, s.persist_status "
        "FROM evaluation_scores s JOIN evaluation_cases c ON c.id=s.case_id "
        "WHERE s.run_id=%s AND s.tenant_id=%s AND c.tenant_id=%s "
        "ORDER BY c.dataset_item_id, s.name",
        (run_id, tenant_id, tenant_id),
    )
    return [
        {
            "case_id": str(row[0]),
            "name": str(row[1]),
            "value": float(row[2]),
            "metric_version": str(row[3] or ""),
            "row_id": str(row[4] or ""),
            "score_id": str(row[5] or ""),
            "langfuse_score_id": str(row[6] or ""),
            "persist_status": str(row[7] or ""),
        }
        for row in rows
    ]


async def update_run_metadata(
    run_id: str, metadata_snapshot: dict[str, Any], *, tenant_id: str | None = None
) -> int:
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(
                conn, run_id=run_id, tenant_id=str(tenant_id or "")
            )
            sql = "UPDATE evaluation_runs SET metadata_snapshot=%s WHERE id=%s"
            params: tuple[Any, ...] = (_dump(metadata_snapshot), run_id)
            if tenant_id is not None:
                sql += " AND tenant_id=%s"
                params += (tenant_id,)
            cursor = await conn.execute(sql, params)
            return int(cursor.rowcount or 0)


async def update_run_external_ids(
    run_id: str,
    *,
    experiment_id: str,
    experiment_url: str,
    tenant_id: str | None = None,
) -> None:
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(
                conn, run_id=run_id, tenant_id=str(tenant_id or "")
            )
            sql = (
                "UPDATE evaluation_runs SET langfuse_experiment_id=%s, "
                "langfuse_experiment_url=%s WHERE id=%s"
            )
            params: tuple[Any, ...] = (experiment_id, experiment_url, run_id)
            if tenant_id is not None:
                sql += " AND tenant_id=%s"
                params += (tenant_id,)
            await conn.execute(sql, params)


async def update_evidence_status(
    *, run_id: str, status: str, tenant_id: str | None = None
) -> int:
    """独立更新证据完整性状态；返回实际更新行数（0 = run_id/tenant 不匹配）。"""
    if status not in _EVIDENCE_STATUSES:
        raise DataIntegrityError(f"未知 evidence_status：{status!r}")
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(
                conn, run_id=run_id, tenant_id=str(tenant_id or "")
            )
            sql = "UPDATE evaluation_runs SET evidence_status=%s WHERE id=%s"
            params: tuple[Any, ...] = (status, run_id)
            if tenant_id is not None:
                sql += " AND tenant_id=%s"
                params += (tenant_id,)
            cursor = await conn.execute(sql, params)
            return int(cursor.rowcount or 0)


async def link_langfuse_ids(
    *,
    run_id: str,
    case_id: str,
    tenant_id: str | None = None,
    trace_id: str,
    langfuse_score_id: str,
) -> int:
    """外部 trace/score id 只由真实回查结果写入；返回实际更新的 Score 行数。

    重复/错绑/空关联一律按数据完整性错误抛出，不返回"假绿"的 0。
    """
    _nonempty(run_id, "run_id")
    _nonempty(case_id, "case_id")
    _nonempty(langfuse_score_id, "langfuse_score_id")

    def _value(row: Any, key: str, index: int) -> Any:
        return row.get(key) if isinstance(row, Mapping) else row[index]

    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(
                conn, run_id=run_id, tenant_id=str(tenant_id or "")
            )

            owner_sql = (
                "SELECT case_id FROM evaluation_scores "
                "WHERE run_id=%s AND langfuse_score_id=%s"
            )
            owner_params: tuple[Any, ...] = (run_id, langfuse_score_id)
            if tenant_id is not None:
                owner_sql += " AND tenant_id=%s"
                owner_params += (tenant_id,)
            cursor = await conn.execute(owner_sql, owner_params)
            owner_row = await cursor.fetchone()
            if owner_row is not None:
                owner = _value(owner_row, "case_id", 0)
                if str(owner) != str(case_id):
                    raise DataIntegrityError("langfuse_score_id 已关联到其他 Case（错绑）")

            rows_sql = """
                SELECT case_id, langfuse_score_id FROM evaluation_scores
                WHERE run_id=%s AND case_id=%s
            """
            rows_params: tuple[Any, ...] = (run_id, case_id)
            if tenant_id is not None:
                rows_sql += " AND tenant_id=%s"
                rows_params += (tenant_id,)
            cursor = await conn.execute(rows_sql, rows_params)
            rows = await cursor.fetchall()
            if len(rows) != 1:
                raise DataIntegrityError(
                    f"预期的 Case×Metric Score 必须恰好 1 条，实际 {len(rows)} 条"
                )
            current = _value(rows[0], "langfuse_score_id", 1)
            if current and str(current) != langfuse_score_id:
                raise DataIntegrityError("该 Score 已关联其他 langfuse_score_id（重复关联）")

            if trace_id:
                case_sql = "UPDATE evaluation_cases SET trace_id=%s WHERE id=%s AND run_id=%s"
                case_params: tuple[Any, ...] = (trace_id, case_id, run_id)
                if tenant_id is not None:
                    case_sql += " AND tenant_id=%s"
                    case_params += (tenant_id,)
                case_cursor = await conn.execute(case_sql, case_params)
                if int(case_cursor.rowcount or 0) != 1:
                    raise DataIntegrityError("Case trace_id 关联实际更新行数不为 1")

            score_sql = """
                UPDATE evaluation_scores
                SET langfuse_score_id=%s, persist_status='PERSISTED'
                WHERE run_id=%s AND case_id=%s
            """
            score_params: tuple[Any, ...] = (langfuse_score_id, run_id, case_id)
            if tenant_id is not None:
                score_sql += " AND tenant_id=%s"
                score_params += (tenant_id,)
            score_cursor = await conn.execute(score_sql, score_params)
            updated = int(score_cursor.rowcount or 0)
            if updated != 1:
                raise DataIntegrityError(f"外部 Score 关联实际更新 {updated} 行（预期 1）")
            return updated


async def create_case(**fields: Any) -> dict[str, Any]:
    values = (
        fields.get("id") or new_id(),
        fields.get("tenant_id", ""),
        fields["run_id"],
        fields.get("dataset_item_id", ""),
        fields.get("execution_id", ""),
        fields.get("trace_id", ""),
        fields.get("case_status", "CREATED"),
        fields.get("error_code", ""),
        float(fields.get("latency_ms", 0)),
        int(fields.get("attempt", 1)),
        _dump(fields.get("output")),
        fields.get("created_at") or datetime.now(timezone.utc),
        _dump(fields.get("forensic_snapshot")),
    )
    columns = ", ".join(_CASE_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(
                conn,
                run_id=str(fields.get("run_id") or ""),
                tenant_id=str(fields.get("tenant_id", "") or ""),
            )
            cursor = await conn.execute(
                f"INSERT INTO evaluation_cases ({columns}) VALUES ({placeholders}) RETURNING *",
                values,
            )
            row = await cursor.fetchone()
    return _row(row, _CASE_FIELDS) or {"id": values[0]}


async def _assert_run_writable_conn(conn: Any, *, run_id: str, tenant_id: str) -> None:
    sql = "SELECT run_status FROM evaluation_runs WHERE id=%s"
    params: tuple[Any, ...] = (run_id,)
    if tenant_id:
        sql += " AND tenant_id=%s"
        params += (tenant_id,)
    cursor = await conn.execute(sql + " FOR UPDATE", params)
    row = await cursor.fetchone()
    if row is not None and str(row[0] or "") in _TERMINAL_RUN_STATUSES:
        raise DataIntegrityError("终态 Run 不允许写入或修改证据")


async def _assert_score_writable(*, run_id: str, tenant_id: str) -> None:
    async with _pool().connection() as owned:
        async with owned.transaction():
            await _assert_run_writable_conn(
                owned, run_id=run_id, tenant_id=tenant_id
            )


async def record_score(**fields: Any) -> None:
    """只写逐 Case Score；case_id 必填，缺失/NaN/Infinity 一律拒绝。"""
    case_id = _nonempty(fields.get("case_id"), "case_id")
    name = _nonempty(fields.get("name"), "name")
    metric_version = fields.get("metric_version") or "v1"
    _nonempty(metric_version, "metric_version")
    values = (
        fields.get("id") or new_id(),
        _nonempty(fields.get("run_id"), "run_id"),
        case_id,
        fields.get("tenant_id", ""),
        name,
        _finite(fields.get("value"), "value"),
        metric_version,
        fields.get("evaluator_config_version", ""),
        fields.get("langfuse_score_id", ""),
        fields.get("score_id") or new_id(),
        fields.get("scored_at"),
        fields.get("persist_status", "PENDING"),
        _dump(fields.get("metadata")),
    )
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(
                conn,
                run_id=str(fields.get("run_id") or ""),
                tenant_id=str(fields.get("tenant_id", "") or ""),
            )
            await conn.execute(
                """
                INSERT INTO evaluation_scores
                    (id, run_id, case_id, tenant_id, name, value, metric_version, evaluator_config_version,
                     langfuse_score_id, score_id, scored_at, persist_status, metadata)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,COALESCE(%s, now()),%s,%s)
                ON CONFLICT (run_id, case_id, name, metric_version) DO UPDATE SET
                    value=EXCLUDED.value, persist_status=EXCLUDED.persist_status,
                    metadata=EXCLUDED.metadata, langfuse_score_id=EXCLUDED.langfuse_score_id,
                    evaluator_config_version=EXCLUDED.evaluator_config_version
                """,
                values,
            )


async def create_run_metric(**fields: Any) -> dict[str, Any]:
    """写 Run 级汇总指标（无 case_id）；非法数值/负样本数/空名称一律拒绝。"""
    name = _nonempty(fields.get("name"), "name")
    metric_version = _nonempty(fields.get("metric_version") or "v1", "metric_version")
    sample_count = fields.get("sample_count", 0)
    if isinstance(sample_count, bool) or not isinstance(sample_count, int) or sample_count < 0:
        raise DataIntegrityError(f"sample_count 必须为非负整数：{sample_count!r}")
    values = (
        fields.get("id") or new_id(),
        fields.get("tenant_id", ""),
        _nonempty(fields.get("run_id"), "run_id"),
        name,
        _finite(fields.get("aggregate_value"), "aggregate_value"),
        sample_count,
        metric_version,
        fields.get("evaluator_config_version", ""),
        _dump(fields.get("statistics")),
        fields.get("created_at") or datetime.now(timezone.utc),
    )
    columns = ", ".join(_METRIC_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    async with _pool().connection() as conn:
        async with conn.transaction():
            await _assert_run_writable_conn(
                conn,
                run_id=str(fields.get("run_id") or ""),
                tenant_id=str(fields.get("tenant_id", "") or ""),
            )
            cursor = await conn.execute(
                f"""
                INSERT INTO evaluation_run_metrics ({columns}) VALUES ({placeholders})
                ON CONFLICT (run_id, name, metric_version) DO UPDATE SET
                    aggregate_value=EXCLUDED.aggregate_value, sample_count=EXCLUDED.sample_count,
                    evaluator_config_version=EXCLUDED.evaluator_config_version,
                    statistics=EXCLUDED.statistics
                RETURNING *
                """,
                values,
            )
            row = await cursor.fetchone()
    return _row(row, _METRIC_FIELDS) or {"id": values[0], "name": name}


async def list_run_metrics(*, run_id: str, tenant_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT * FROM evaluation_run_metrics WHERE run_id=%s AND tenant_id=%s ORDER BY name, metric_version",
        (run_id, tenant_id),
    )
    return [_row(row, _METRIC_FIELDS) or {} for row in rows]


async def record_worker_error_result(
    *,
    run_id: str,
    tenant_id: str,
    worker_id: str,
    result_detail: dict[str, Any],
) -> bool:
    """旧 owner 失权后禁止写 ERROR / Gate；两个写入在同一事务内完成。"""
    async with _pool().connection() as conn:
        async with conn.transaction():
            cursor = await conn.execute(
                "UPDATE evaluation_runs SET run_status='ERROR', "
                "completed_at=COALESCE(now(), completed_at) "
                "WHERE id=%s AND tenant_id=%s AND worker_id=%s "
                "  AND lease_until IS NOT NULL AND lease_until > now() "
                "  AND NOT (run_status = ANY(%s))",
                (run_id, tenant_id, worker_id, list(_TERMINAL_RUN_STATUSES)),
            )
            if int(cursor.rowcount or 0) != 1:
                return False
            await conn.execute(
                "INSERT INTO evaluation_gate_results "
                "(id, tenant_id, run_id, policy_version, decision, result_detail, result_type, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    new_id(), tenant_id, run_id, "", "ERROR", _dump(result_detail),
                    RUN_GATE, datetime.now(timezone.utc),
                ),
            )
            return True


async def save_gate_result(**fields: Any) -> dict[str, Any]:
    values = (
        fields.get("id") or new_id(),
        fields.get("tenant_id", ""),
        fields["run_id"],
        fields.get("policy_version", ""),
        fields["decision"],
        _dump(fields.get("result_detail")),
        fields.get("result_type", RUN_GATE),
        fields.get("created_at") or datetime.now(timezone.utc),
    )
    row = await _fetchone(
        """
        INSERT INTO evaluation_gate_results
            (id, tenant_id, run_id, policy_version, decision, result_detail, result_type, created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        values,
    )
    return _row(row, _GATE_FIELDS) or {"id": values[0], "decision": values[4]}


async def get_run(*, run_id: str, tenant_id: str) -> dict[str, Any] | None:
    return _row(
        await _fetchone(
            "SELECT * FROM evaluation_runs WHERE id=%s AND tenant_id=%s", (run_id, tenant_id)
        ),
        _RUN_FIELDS,
    )


def _run_filters(
    *, tenant_id: str, status: str | None, keyword: str | None
) -> tuple[str, tuple[Any, ...]]:
    where = """
        WHERE r.tenant_id=%s AND (%s::text IS NULL OR r.run_status=%s)
          AND (%s::text IS NULL OR r.id ILIKE '%%' || %s || '%%' OR r.dataset_path ILIKE '%%' || %s || '%%')
    """
    params: tuple[Any, ...] = (tenant_id, status, status, keyword, keyword, keyword)
    return where, params


async def list_runs(
    *,
    tenant_id: str,
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    keyword: str | None = None,
) -> RunPage:
    where, params = _run_filters(tenant_id=tenant_id, status=status, keyword=keyword)
    rows = await _fetchall(
        f"""
        SELECT r.*, (
            SELECT g.decision FROM evaluation_gate_results g
            WHERE g.run_id = r.id AND g.result_type=%s
            ORDER BY g.created_at DESC LIMIT 1
        ) AS gate_decision
        FROM evaluation_runs r
        {where}
        ORDER BY r.created_at DESC LIMIT %s OFFSET %s
        """,
        params + (RUN_GATE, min(max(limit, 1), 200), max(offset, 0)),
    )
    # psycopg 在此部署返回 tuple：新加的 gate_decision 是第 21 列，必须显式纳入字段表。
    fields = _RUN_FIELDS + ("gate_decision",)
    total_row = await _fetchone(
        f"SELECT COUNT(*) FROM evaluation_runs r {where}", params
    )
    total = int(total_row[0] if total_row is not None else 0)
    return RunPage([_row(row, fields) or {} for row in rows], total)


async def get_cases(*, run_id: str, tenant_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT * FROM evaluation_cases WHERE run_id=%s AND tenant_id=%s ORDER BY created_at",
        (run_id, tenant_id),
    )
    return [_row(row, _CASE_FIELDS) or {} for row in rows]


async def get_scores(*, run_id: str, tenant_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall(
        "SELECT * FROM evaluation_scores WHERE run_id=%s AND tenant_id=%s ORDER BY name",
        (run_id, tenant_id),
    )
    return [_row(row, _SCORE_FIELDS) or {} for row in rows]


async def get_gate(*, run_id: str, tenant_id: str) -> dict[str, Any] | None:
    return _row(
        await _fetchone(
            "SELECT * FROM evaluation_gate_results "
            "WHERE run_id=%s AND tenant_id=%s AND result_type=%s "
            "ORDER BY created_at DESC LIMIT 1",
            (run_id, tenant_id, RUN_GATE),
        ),
        _GATE_FIELDS,
    )


def validate_run_coverage(
    run: Mapping[str, Any] | None, cases: list[Mapping[str, Any]]
) -> dict[str, Any]:
    """V1 Coverage 复核：从 Run 固化的 expected Case ID 集合与实际 Case 记录独立校验。

    纯函数，不读 DB；调用方（P3 Eligibility）负责取 run 与 cases 后传入。
    expected 来自 Run 的 metadata_snapshot（orchestrator.snapshot 写入的
    expected_case_ids / expected_case_ids_hash），不信任前端传入的布尔值。
    """
    result: dict[str, Any] = {
        "valid": False,
        "reason": "",
        "expected_count": 0,
        "executed_count": 0,
        "missing_case_ids": [],
        "unexpected_case_ids": [],
        "duplicate_case_ids": [],
        "error_case_ids": [],
        "non_success_case_ids": [],
    }
    if run is None:
        result["reason"] = "run not found"
        return result

    meta_raw = run.get("metadata_snapshot")
    meta: dict[str, Any] = {}
    if isinstance(meta_raw, Mapping):
        meta = dict(meta_raw)
    elif isinstance(meta_raw, str):
        try:
            loaded = json.loads(meta_raw)
            if isinstance(loaded, dict):
                meta = loaded
        except (TypeError, ValueError):
            pass

    expected = meta.get("expected_case_ids")
    if not isinstance(expected, list) or not expected:
        result["reason"] = "run has no expected_case_ids snapshot"
        return result
    expected_strings = [str(item) for item in expected]
    if len(expected_strings) != len(set(expected_strings)):
        result["reason"] = "expected_case_ids contains duplicates"
        return result
    expected_set = set(expected_strings)
    result["expected_count"] = len(expected_set)

    seen: dict[str, int] = {}
    executed: set[str] = set()
    error_ids: list[str] = []
    non_success_ids: list[str] = []
    for case in cases:
        cid = str(case.get("dataset_item_id") or "")
        if not cid:
            continue
        seen[cid] = seen.get(cid, 0) + 1
        status = str(case.get("case_status") or "")
        # V1 fail-closed：只有明确 success 才算有效执行；skipped/error/未知
        # 一律不得计入 executed，否则 skipped 会把 Coverage 从 Invalid 抬成 Valid。
        if status == "success":
            executed.add(cid)
        else:
            non_success_ids.append(cid)
            if status == "error":
                error_ids.append(cid)

    result["duplicate_case_ids"] = sorted(cid for cid, n in seen.items() if n > 1)
    result["executed_count"] = len(executed)
    result["missing_case_ids"] = sorted(expected_set - executed)
    result["unexpected_case_ids"] = sorted(executed - expected_set)
    result["error_case_ids"] = sorted(set(error_ids))
    result["non_success_case_ids"] = sorted(set(non_success_ids))

    # V1：expected hash 必填且必须 64 位十六进制；缺失即 Invalid（不允许无 hash 通过）
    expected_hash = meta.get("expected_case_ids_hash")
    if (
        not isinstance(expected_hash, str)
        or len(expected_hash) != 64
        or any(ch not in "0123456789abcdef" for ch in expected_hash.lower())
    ):
        result["reason"] = "expected_case_ids_hash missing or invalid"
        return result
    from agent_server.evaluation.scoring import expected_case_ids_hash
    computed = expected_case_ids_hash(expected_set)
    if computed != expected_hash:
        result["reason"] = "expected_case_ids_hash mismatch"
        return result

    if result["missing_case_ids"] or result["unexpected_case_ids"] or result["duplicate_case_ids"]:
        result["reason"] = "case set mismatch"
        return result
    if non_success_ids:
        result["reason"] = "non-success case statuses (skipped/error/unknown)"
        return result
    if str(run.get("run_status") or "") != "COMPLETED":
        result["reason"] = "run not completed"
        return result

    result["valid"] = True
    result["reason"] = "coverage valid"
    return result
