"""只读探针：确认 Langfuse SDK/后端可达、score metadata 可读回。

用法：
    uv run python eval/probes/probe_langfuse.py [--run-id <evaluation_run_id>]

不写任何 score/trace；只打印配置形状与读数，不回显密钥。
"""

from __future__ import annotations

import argparse
import sys

from agent_server.config import get_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", help="可选：按 metadata 回读某个 Run 的 score")
    args = parser.parse_args()

    settings = get_settings()
    print("LANGFUSE_ENABLED", settings.langfuse_enabled)
    print("LANGFUSE_HOST", settings.langfuse_host)
    print("PUBLIC_KEY_LEN", len(settings.langfuse_public_key or ""))
    print("SECRET_KEY_LEN", len(settings.langfuse_secret_key or ""))
    if not settings.langfuse_enabled:
        print("FAIL: LANGFUSE_ENABLED=false")
        return 1

    try:
        import langfuse
    except ImportError:
        print("FAIL: langfuse SDK 未安装（本机需 uv sync 或在 241 镜像内运行）")
        return 1

    print("SDK_VERSION", getattr(langfuse, "__version__", "unknown"))
    client = langfuse.Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        host=settings.langfuse_host,
    )
    try:
        response = client.api.scores.get_many(fields="details", limit=1)
        print("SCORE_READABLE", len(response.data or []))
        print("TRACE_URL_SAMPLE", client.get_trace_url(trace_id="probe-trace"))
    except Exception as exc:  # noqa: BLE001 —— 探针需要把外部异常原样报出
        print("FAIL: score/trace 读取失败", type(exc).__name__, str(exc)[:300])
        return 1

    if args.run_id:
        from datetime import datetime, timedelta, timezone

        since = datetime.now(timezone.utc) - timedelta(days=7)
        response = client.api.scores.get_many(
            name="route_accuracy",
            from_timestamp=since,
            fields="details",
            limit=100,
        )
        matched = [
            score
            for score in (response.data or [])
            if (getattr(score, "metadata", None) or {}).get("evaluation_run_id") == args.run_id
        ]
        print("RUN_SCORE_COUNT", len(matched))
        print("RUN_SCORE_METADATA_KEYS", sorted(matched[0].metadata.keys()) if matched else [])
    return 0


if __name__ == "__main__":
    sys.exit(main())
