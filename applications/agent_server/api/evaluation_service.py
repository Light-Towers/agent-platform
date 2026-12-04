# -*- coding: utf-8 -*-
"""评测运行记录服务（migration 023 的独占读写层）。

只存平台侧归属与门禁判决；Experiment/Trace/Score 正文在 Langfuse。
无 DB 连接时显式报错，不静默返回空结果。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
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
    return dict(zip(fields, row))


def _dump(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False, sort_keys=True)


async def create_run(**fields: Any) -> dict[str, Any]:
    values = {
        "id": fields.get("id") or new_id(),
        "tenant_id": fields.get("tenant_id", ""),
        "git_commit": fields.get("git_commit", ""),
        "config_fingerprint": fields.get("config_fingerprint", ""),
        "dataset_path": fields.get("dataset_path", ""),
        "dataset_sha256": fields.get("dataset_sha256", ""),
        "case_count": int(fields.get("case_count", 0)),
        "case_order_hash": fields.get("case_order_hash", ""),
        "schema_version": fields.get("schema_version", ""),
        "parser_version": fields.get("parser_version", ""),
        "config_version": fields.get("config_version", ""),
        "evaluator_config_version": fields.get("evaluator_config_version", ""),
        "policy_version": fields.get("policy_version", ""),
        "policy_hash": fields.get("policy_hash", ""),
        "langfuse_experiment_id": fields.get("langfuse_experiment_id", ""),
        "langfuse_experiment_url": fields.get("langfuse_experiment_url", ""),
        "run_status": fields.get("run_status", "CREATED"),
        "metadata_snapshot": _dump(fields.get("metadata_snapshot")),
        "completed_at": fields.get("completed_at"),
    }
    columns = ", ".join(values)
    placeholders = ", ".join(f"${i}" for i in range(1, len(values) + 1))
    sql = f"INSERT INTO evaluation_runs ({columns}) VALUES ({placeholders}) RETURNING *"
    row = await _pool().fetchrow(sql, *values.values())
    return _row(row, _RUN_FIELDS) or values


async def update_run_status(run_id: str, status: str, *, completed_at: datetime | None = None) -> None:
    await _pool().execute(
        "UPDATE evaluation_runs SET run_status=$2, completed_at=COALESCE($3, completed_at) WHERE id=$1",
        run_id,
        status,
        completed_at,
    )


async def update_run_metadata(run_id: str, metadata_snapshot: dict[str, Any]) -> None:
    await _pool().execute(
        "UPDATE evaluation_runs SET metadata_snapshot=$2 WHERE id=$1",
        run_id,
        _dump(metadata_snapshot),
    )


async def create_case(**fields: Any) -> dict[str, Any]:
    values = {
        "id": fields.get("id") or new_id(),
        "tenant_id": fields.get("tenant_id", ""),
        "run_id": fields["run_id"],
        "dataset_item_id": fields.get("dataset_item_id", ""),
        "execution_id": fields.get("execution_id", ""),
        "trace_id": fields.get("trace_id", ""),
        "case_status": fields.get("case_status", "CREATED"),
        "error_code": fields.get("error_code", ""),
        "latency_ms": float(fields.get("latency_ms", 0)),
        "attempt": int(fields.get("attempt", 1)),
        "output": _dump(fields.get("output")),
    }
    columns = ", ".join(values)
    placeholders = ", ".join(f"${i}" for i in range(1, len(values) + 1))
    sql = f"INSERT INTO evaluation_cases ({columns}) VALUES ({placeholders}) RETURNING *"
    row = await _pool().fetchrow(sql, *values.values())
    return _row(row, _CASE_FIELDS) or values


async def record_score(**fields: Any) -> None:
    score_id = fields.get("score_id") or new_id()
    await _pool().execute(
        """
        INSERT INTO evaluation_scores
            (id, run_id, case_id, name, value, metric_version, evaluator_config_version,
             langfuse_score_id, score_id, scored_at, persist_status, metadata, tenant_id)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,COALESCE($10, now()),$11,$12,$13)
        ON CONFLICT (run_id, case_id, name, score_id) DO UPDATE SET
            value=EXCLUDED.value, persist_status=EXCLUDED.persist_status,
            metadata=EXCLUDED.metadata, langfuse_score_id=EXCLUDED.langfuse_score_id
        """,
        fields.get("id") or new_id(),
        fields["run_id"],
        fields["case_id"],
        fields["name"],
        float(fields["value"]),
        fields.get("metric_version", ""),
        fields.get("evaluator_config_version", ""),
        fields.get("langfuse_score_id", ""),
        score_id,
        fields.get("scored_at"),
        fields.get("persist_status", "PENDING"),
        _dump(fields.get("metadata")),
        fields.get("tenant_id", ""),
    )


async def save_gate_result(**fields: Any) -> dict[str, Any]:
    values = (
        fields.get("id") or new_id(),
        fields.get("tenant_id", ""),
        fields["run_id"],
        fields.get("policy_version", ""),
        fields["decision"],
        _dump(fields.get("result_detail")),
    )
    row = await _pool().fetchrow(
        """
        INSERT INTO evaluation_gate_results (id, tenant_id, run_id, policy_version, decision, result_detail)
        VALUES ($1,$2,$3,$4,$5,$6) RETURNING *
        """,
        *values,
    )
    return _row(row, _GATE_FIELDS) or {"id": values[0], "decision": values[4]}


async def get_run(run_id: str) -> dict[str, Any] | None:
    row = await _pool().fetchrow("SELECT * FROM evaluation_runs WHERE id=$1", run_id)
    return _row(row, _RUN_FIELDS)


async def list_runs(
    *,
    tenant_id: str,
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    keyword: str | None = None,
) -> list[dict[str, Any]]:
    rows = await _pool().fetch(
        """
        SELECT * FROM evaluation_runs
        WHERE tenant_id=$1 AND ($2::text IS NULL OR run_status=$2)
          AND ($3::text IS NULL OR id ILIKE '%' || $3 || '%' OR dataset_path ILIKE '%' || $3 || '%')
        ORDER BY created_at DESC LIMIT $4 OFFSET $5
        """,
        tenant_id,
        status,
        keyword,
        min(max(limit, 1), 200),
        max(offset, 0),
    )
    return [_row(row, _RUN_FIELDS) or {} for row in rows]


async def get_cases(run_id: str) -> list[dict[str, Any]]:
    rows = await _pool().fetch("SELECT * FROM evaluation_cases WHERE run_id=$1 ORDER BY created_at", run_id)
    return [_row(row, _CASE_FIELDS) or {} for row in rows]


async def get_scores(run_id: str) -> list[dict[str, Any]]:
    rows = await _pool().fetch("SELECT * FROM evaluation_scores WHERE run_id=$1 ORDER BY name", run_id)
    return [_row(row, _SCORE_FIELDS) or {} for row in rows]


async def get_gate(run_id: str) -> dict[str, Any] | None:
    row = await _pool().fetchrow(
        "SELECT * FROM evaluation_gate_results WHERE run_id=$1 ORDER BY created_at DESC LIMIT 1", run_id
    )
    return _row(row, _GATE_FIELDS)
