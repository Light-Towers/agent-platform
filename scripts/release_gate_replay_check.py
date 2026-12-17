#!/usr/bin/env python3
"""只读校验所有 stored PASS Release Gate 是否能从证据链复算得到 PASS。

用法：
  AGENT_API_BASE=http://localhost:8000 AGENT_API_KEY=<JWT> \
    uv run python scripts/release_gate_replay_check.py

`AGENT_API_KEY` 环境变量名保持兼容；值必须是当前唯一有效的登录 JWT，
脚本按 `Authorization: Bearer <JWT>` 发送。

退出码：0 全部一致；1 存在不一致 / 请求失败。
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections import Counter

import httpx


async def _main() -> int:
    base = os.environ.get("AGENT_API_BASE", "").rstrip("/")
    api_key = os.environ.get("AGENT_API_KEY", "")
    if not base or not api_key:
        print("AGENT_API_BASE 和 AGENT_API_KEY 必填", file=sys.stderr)
        return 2

    # 静态 X-API-Key 入口已退役；本脚本用 Bearer JWT（AGENT_API_KEY 变量名仅为兼容保留）。
    headers = {"Authorization": f"Bearer {api_key}"}
    failures: list[str] = []
    verdicts: Counter[str] = Counter()
    checked = 0
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=30.0) as client:
        offset = 0
        while True:
            response = await client.get(
                "/quality/release-gates", params={"limit": 100, "offset": offset}
            )
            if response.status_code != 200:
                print(f"列表请求失败：HTTP {response.status_code}", file=sys.stderr)
                return 1
            payload = response.json()
            items = list(payload.get("items") or [])
            if not items:
                break
            for gate in items:
                if str(gate.get("decision") or "") != "PASS":
                    continue
                gate_id = str(gate.get("id") or "")
                checked += 1
                replay = await client.get(f"/quality/release-gates/{gate_id}/replay")
                if replay.status_code != 200:
                    verdict = "REPLAY_ERROR"
                    verdicts[verdict] += 1
                    failures.append(f"{gate_id}: verdict={verdict} replay HTTP {replay.status_code}")
                    continue
                result = replay.json()
                verdict = str(result.get("verdict") or "REPLAY_ERROR")
                verdicts[verdict] += 1
                if not result.get("matches"):
                    failures.append(
                        f"{gate_id}: verdict={verdict} "
                        f"stored={result.get('stored_decision')} "
                        f"replay={result.get('replay_decision')}"
                    )
            offset += len(items)
            if offset >= int(payload.get("total") or 0):
                break

    print(f"replay checked PASS gates={checked}, failures={len(failures)}")
    print("verdicts=" + ", ".join(f"{key}={value}" for key, value in sorted(verdicts.items())))
    for failure in failures:
        print("  " + failure)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
