"""只读探针：确认 psycopg 行形状与 evaluation 四表/列映射可用。

用法：
    uv run python eval/probes/probe_db_row_factory.py

重点守 2026-12-04 的坑：现网 psycopg 可能返回 tuple，新增列若不在字段表里会被 zip 截断。
"""

from __future__ import annotations

import asyncio
import sys

from agent_runtime.db import get_pool, init_pool
from agent_server.api import evaluation_service as service
from agent_server.config import get_settings

_TABLES = (
    "evaluation_runs",
    "evaluation_cases",
    "evaluation_scores",
    "evaluation_gate_results",
    "evaluation_run_metrics",  # 024
)
_EXPECTED_COLUMNS = {
    ("evaluation_runs", "evidence_status"),
    ("evaluation_cases", "forensic_snapshot"),
}


async def _probe() -> int:
    settings = get_settings()
    await init_pool(
        database_url=settings.database_url,
        db_pool_max_size=settings.db_pool_max_size,
    )
    pool = get_pool()
    if pool is None:
        print("FAIL: DB 连接池不可用")
        return 1

    async with pool.connection() as conn:
        cursor = await conn.execute("SELECT 1 AS ok, now() AS at")
        row = await cursor.fetchone()
        print("ROW_TYPE", type(row).__name__)
        print("HAS_KEYS", hasattr(row, "keys"))
        if hasattr(row, "keys"):
            print("ROW_KEYS", list(row.keys()))
        else:
            print("ROW_LEN", len(row) if row is not None else 0)

        cursor = await conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name = ANY(%s) ORDER BY table_name",
            (list(_TABLES),),
        )
        found = [item[0] for item in await cursor.fetchall()]
        print("TABLES", found)
        if len(found) != len(_TABLES):
            print("FAIL: 023/024 迁移表不完整")
            return 1

        cursor = await conn.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema='public' ORDER BY table_name, column_name"
        )
        columns = {(item[0], item[1]) for item in await cursor.fetchall()}
        missing_columns = sorted(_EXPECTED_COLUMNS - columns)
        print("COLUMNS_024", sorted(_EXPECTED_COLUMNS))
        if missing_columns:
            print(f"FAIL: 024 新增列缺失 {missing_columns}")
            return 1

    rows = await service.list_runs(tenant_id=settings.default_tenant_id, limit=1)
    print("LIST_RUN_COUNT", len(rows))
    if rows:
        print("LIST_RUN_KEYS", sorted(rows[0].keys()))
        if "gate_decision" not in rows[0]:
            print("FAIL: gate_decision 列被截断")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_probe()))
