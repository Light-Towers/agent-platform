#!/usr/bin/env python3
"""CI/CD Release Gate 准入调用脚本。

只调用 /quality/release-gates/evaluate；不执行部署。
环境变量：
  RELEASE_GATE_URL, RELEASE_GATE_TOKEN, RELEASE_ID, CANDIDATE_RUN_ID,
  COMPARE_RESULT_ID, RELEASE_ENVIRONMENT, DEPLOYMENT_ID, SERVICE_CONFIG_VERSION
"""

import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    url = os.environ.get("RELEASE_GATE_URL", "http://localhost:8000/quality/release-gates/evaluate")
    token = os.environ.get("RELEASE_GATE_TOKEN", "")
    release_id = os.environ.get("RELEASE_ID", "")
    candidate_run_id = os.environ.get("CANDIDATE_RUN_ID", "")
    if not token or not release_id or not candidate_run_id:
        print("FAIL: RELEASE_GATE_TOKEN / RELEASE_ID / CANDIDATE_RUN_ID 必填")
        return 2

    payload = {
        "release_id": release_id,
        "candidate_run_id": candidate_run_id,
        "compare_result_id": os.environ.get("COMPARE_RESULT_ID", ""),
        "profile": os.environ.get("RELEASE_PROFILE", "router_quality_profile"),
        "environment": os.environ.get("RELEASE_ENVIRONMENT", "staging"),
        "deployment_id": os.environ.get("DEPLOYMENT_ID", ""),
        "service_config_version": os.environ.get("SERVICE_CONFIG_VERSION", ""),
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"FAIL: release gate HTTP {exc.code}: {body}")
        return 1
    except Exception as exc:  # noqa: BLE001 - CI 脚本只输出固定失败信息
        print(f"FAIL: release gate unavailable: {type(exc).__name__}")
        return 1

    decision = str(result.get("decision", "ERROR"))
    print(f"RELEASE_GATE_ID {result.get('id', '')}")
    print(f"RELEASE_GATE_DECISION {decision}")
    return 0 if decision == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
