# -*- coding: utf-8 -*-
"""评测运行记录服务（migration 023 的独占读写层）。

只存平台侧归属与门禁判决；Experiment/Trace/Score 正文在 Langfuse。
连接池与 agent_server 其余模块共用 psycopg AsyncConnectionPool（**不是 asyncpg**），
无连接时显式报错，不静默返回空结果。
"""

from __future__ import annotations

import json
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
)
_CASE_FIELDS = (
    "id", "tenant_id", "run_id", "dataset_item_id", "execution_id", "trace_id", "case_status",
    "error_code", "latency_ms", "attempt", "output", "created_at",
)
_SCORE_FIELDS = (
    "id", "tenant_id", "run_id", "case_id", "name", "value", "metric_version",
    "evaluator_config_version", "langfuse_score_id", "score_id", "scored_at",
    "persist_status", "metadata",
)
_GATE_FIELDS = ("id", "tenant_id", "run_id", "policy_version", "decision", "result_detail", "created_at")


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
    )
    columns = ", ".join(_RUN_FIELDS)  # created_at 由服务端显式给值，不依赖 DB 默认
    placeholders = ", ".join(["%s"] * len(values))
    row = await _fetchone(f"INSERT INTO evaluation_runs ({columns}) VALUES ({placeholders}) RETURNING *", values)
    return _row(row, _RUN_FIELDS) or {"id": values[0], "run_status": values[16]}


async def update_run_status(run_id: str, status: str, *, completed_at: datetime | None = None) -> None:
    await _execute(
        "UPDATE evaluation_runs SET run_status=%s, completed_at=COALESCE(%s, completed_at) WHERE id=%s",
        (status, completed_at, run_id),
    )


async def update_run_metadata(run_id: str, metadata_snapshot: dict[str, Any]) -> None:
    await _execute(
        "UPDATE evaluation_runs SET metadata_snapshot=%s WHERE id=%s",
        (_dump(metadata_snapshot), run_id),
    )


async def update_run_external_ids(
    run_id: str,
    *,
    experiment_id: str,
    experiment_url: str,
) -> None:
    await _execute(
        "UPDATE evaluation_runs SET langfuse_experiment_id=%s, langfuse_experiment_url=%s WHERE id=%s",
        (experiment_id, experiment_url, run_id),
    )


async def link_langfuse_ids(
    *,
    run_id: str,
    case_id: str,
    trace_id: str,
    langfuse_score_id: str,
) -> None:
    """外部系统的 trace/score id 只由回查到的真实记录写入，不用平台 id 冒充。"""
    if trace_id:
        await _execute(
            "UPDATE evaluation_cases SET trace_id=%s WHERE id=%s",
            (trace_id, case_id),
        )
    await _execute(
        """
        UPDATE evaluation_scores
        SET langfuse_score_id=%s, persist_status='PERSISTED'
        WHERE run_id=%s AND case_id=%s
        """,
        (langfuse_score_id, run_id, case_id),
    )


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
    )
    columns = ", ".join(_CASE_FIELDS)
    placeholders = ", ".join(["%s"] * len(values))
    row = await _fetchone(f"INSERT INTO evaluation_cases ({columns}) VALUES ({placeholders}) RETURNING *", values)
    return _row(row, _CASE_FIELDS) or {"id": values[0]}


async def record_score(**fields: Any) -> None:
    values = (
        fields.get("id") or new_id(),
        fields["run_id"],
        fields["case_id"],
        fields.get("tenant_id", ""),
        fields["name"],
        float(fields["value"]),
        fields.get("metric_version", ""),
        fields.get("evaluator_config_version", ""),
        fields.get("langfuse_score_id", ""),
        fields.get("score_id") or new_id(),
        fields.get("scored_at"),
        fields.get("persist_status", "PENDING"),
        _dump(fields.get("metadata")),
    )
    await _execute(
        """
        INSERT INTO evaluation_scores
            (id, run_id, case_id, tenant_id, name, value, metric_version, evaluator_config_version,
             langfuse_score_id, score_id, scored_at, persist_status, metadata)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,COALESCE(%s, now()),%s,%s)
        ON CONFLICT (run_id, case_id, name, score_id) DO UPDATE SET
            value=EXCLUDED.value, persist_status=EXCLUDED.persist_status,
            metadata=EXCLUDED.metadata, langfuse_score_id=EXCLUDED.langfuse_score_id
        """,
        values,
    )


async def save_gate_result(**fields: Any) -> dict[str, Any]:
    values = (
        fields.get("id") or new_id(),
        fields.get("tenant_id", ""),
        fields["run_id"],
        fields.get("policy_version", ""),
        fields["decision"],
        _dump(fields.get("result_detail")),
        fields.get("created_at") or datetime.now(timezone.utc),
    )
    row = await _fetchone(
        """
        INSERT INTO evaluation_gate_results (id, tenant_id, run_id, policy_version, decision, result_detail, created_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *
        """,
        values,
    )
    return _row(row, _GATE_FIELDS) or {"id": values[0], "decision": values[4]}


async def get_run(run_id: str) -> dict[str, Any] | None:
    return _row(await _fetchone("SELECT * FROM evaluation_runs WHERE id=%s", (run_id,)), _RUN_FIELDS)


async def list_runs(
    *,
    tenant_id: str,
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    keyword: str | None = None,
) -> list[dict[str, Any]]:
    rows = await _fetchall(
        """
        SELECT r.*, (
            SELECT g.decision FROM evaluation_gate_results g
            WHERE g.run_id = r.id ORDER BY g.created_at DESC LIMIT 1
        ) AS gate_decision
        FROM evaluation_runs r
        WHERE r.tenant_id=%s AND (%s::text IS NULL OR r.run_status=%s)
          AND (%s::text IS NULL OR r.id ILIKE '%%' || %s || '%%' OR r.dataset_path ILIKE '%%' || %s || '%%')
        ORDER BY r.created_at DESC LIMIT %s OFFSET %s
        """,
        (tenant_id, status, status, keyword, keyword, keyword, min(max(limit, 1), 200), max(offset, 0)),
    )
    # psycopg 在此部署返回 tuple：新加的 gate_decision 是第 21 列，必须显式纳入字段表。
    fields = _RUN_FIELDS + ("gate_decision",)
    return [_row(row, fields) or {} for row in rows]


async def get_cases(run_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall("SELECT * FROM evaluation_cases WHERE run_id=%s ORDER BY created_at", (run_id,))
    return [_row(row, _CASE_FIELDS) or {} for row in rows]


async def get_scores(run_id: str) -> list[dict[str, Any]]:
    rows = await _fetchall("SELECT * FROM evaluation_scores WHERE run_id=%s ORDER BY name", (run_id,))
    return [_row(row, _SCORE_FIELDS) or {} for row in rows]


async def get_gate(run_id: str) -> dict[str, Any] | None:
    return _row(
        await _fetchone(
            "SELECT * FROM evaluation_gate_results WHERE run_id=%s ORDER BY created_at DESC LIMIT 1",
            (run_id,),
        ),
        _GATE_FIELDS,
    )
