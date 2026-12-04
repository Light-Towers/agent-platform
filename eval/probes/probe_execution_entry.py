"""只读探针：确认应用内 LLM 构造与调用路径可用。

用法：
    uv run python eval/probes/probe_execution_entry.py [--skip-invoke]

默认会发一次最小 "ping" 请求（约 5 token），用于区分 key/模型/网络问题。
不回显 key。
"""

from __future__ import annotations

import argparse
import sys

from agent_server.config import get_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-invoke", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    print(
        "LLM_CONFIG",
        {
            "base_url": settings.llm_base_url,
            "model": settings.llm_model,
            "fallback": settings.llm_fallback_model,
            "key_len": len(settings.llm_api_key or ""),
            "enabled": settings.llm_enabled,
        },
    )

    try:
        from agent_server.agent.llm import build_chat_model
    except Exception as exc:  # noqa: BLE001 —— 探针需把装配异常原样报出
        print("FAIL: build_chat_model 导入失败", type(exc).__name__, str(exc)[:300])
        return 1

    model = build_chat_model()
    if model is None or not settings.llm_enabled:
        print("FAIL: LLM 未启用或 build_chat_model() 返回 None")
        return 1
    primary = getattr(model, "primary", None)
    print("BUILT", type(model).__name__)
    if primary is not None:
        print("PRIMARY_MODEL", getattr(primary, "model_name", None))
        print("PRIMARY_BASE", getattr(primary, "openai_api_base", None))

    if args.skip_invoke:
        print("INVOKE_SKIPPED")
        return 0

    try:
        response = model.invoke("ping")
    except Exception as exc:  # noqa: BLE001 —— 探针需把外部异常原样报出
        print("FAIL: LLM 调用失败", type(exc).__name__, str(exc)[:400])
        return 1
    print("INVOKE_OK", str(response)[:120])
    return 0


if __name__ == "__main__":
    sys.exit(main())
