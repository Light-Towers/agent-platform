#!/usr/bin/env python3
"""只读检查 pgvector 列维度是否符合当前 embedding 口径。

用法：
  DATABASE_URL=... EXPECTED_VECTOR_DIM=1024 \
    uv run python scripts/check_pgvector_dims.py

退出码：0 全部一致；1 有缺失/漂移；2 配置缺失。
"""

from __future__ import annotations

import asyncio
import os
import sys

from psycopg import AsyncConnection

TABLES = (
    "chunks",
    "memories",
    "semantic_cache",
    "sql_ddl",
    "sql_docs",
    "sql_examples",
)


async def main() -> int:
    dsn = os.environ.get("DATABASE_URL", "")
    if not dsn:
        print("DATABASE_URL 必填", file=sys.stderr)
        return 2
    try:
        expected = int(os.environ.get("EXPECTED_VECTOR_DIM", os.environ.get("VECTOR_DIM", "1024")))
    except ValueError:
        print("EXPECTED_VECTOR_DIM / VECTOR_DIM 必须是整数", file=sys.stderr)
        return 2

    problems: list[str] = []
    async with await AsyncConnection.connect(dsn) as conn:
        for table in TABLES:
            cur = await conn.execute(
                """
                SELECT a.atttypmod
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relname = %s
                  AND a.attname = 'embedding'
                  AND a.atttypid = to_regtype('vector')
                """,
                (table,),
            )
            row = await cur.fetchone()
            actual = int(row[0]) if row else -1
            print(f"{table}.embedding dim={actual} expected={expected}")
            if actual != expected:
                problems.append(f"{table}.embedding={actual}")

    if problems:
        print("FAIL: pgvector 维度漂移：" + ", ".join(problems), file=sys.stderr)
        return 1
    print(f"OK: {len(TABLES)} 张 pgvector 表均为 {expected} 维")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
