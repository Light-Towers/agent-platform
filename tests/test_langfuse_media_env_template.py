"""Langfuse v4 media bucket 模板必须避开已废弃的非 S3 变量名。"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ROOT / "deploy/observability/docker-compose.langfuse.yml"
ENV_EXAMPLE = ROOT / "deploy/observability/langfuse.env.example"


def test_langfuse_media_env_uses_s3_prefixed_names():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "LANGFUSE_MEDIA_UPLOAD_" not in text
    for suffix in (
        "BUCKET",
        "REGION",
        "ACCESS_KEY_ID",
        "SECRET_ACCESS_KEY",
        "ENDPOINT",
        "FORCE_PATH_STYLE",
        "PREFIX",
    ):
        assert f"LANGFUSE_S3_MEDIA_UPLOAD_{suffix}=" in text


def test_langfuse_media_endpoint_is_externally_reachable_placeholder():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "19000:9000" in text
    assert "${LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT:?" in text
    assert "LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT=http://lf-minio:9000" not in text

    example = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "LANGFUSE_S3_MEDIA_UPLOAD_ENDPOINT=http://<实例 IP>:19000" in example
