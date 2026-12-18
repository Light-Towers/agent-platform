"""黄金集评分纯函数（CI 与评测实验共用同一把尺）。

只做确定性、无外部依赖的判定与计分；CLI 参数、LLM 不可用时的
SKIP/WARN 与退出码语义留在 eval/run_eval.py。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any


def expected_case_ids_hash(case_ids: list[str] | set[str]) -> str:
    """V1 Coverage 权威 expected Case ID 集合的规范化 SHA-256。

    单一算法源：orchestrator.snapshot 写入、evaluation_service.validate_run_coverage
    复核必须共用本函数，禁止各自用 '|' 拼接（存在 a|b/c 与 a/b|c 编码歧义）。
    """
    canonical = json.dumps(sorted(set(str(item) for item in case_ids)), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _default_golden() -> Path:
    """镜像里从 WORKDIR 读；本地开发从 CWD 读。不用 parents[（镜像里会数到解释器目录）。"""
    configured = os.environ.get("EVAL_GOLDEN_PATH")
    if configured:
        return Path(configured)
    candidates = (
        Path("/srv/agent-platform/eval/golden.jsonl"),
        Path.cwd() / "eval" / "golden.jsonl",
    )
    return next((path for path in candidates if path.exists()), candidates[0])


_DEFAULT_GOLDEN = _default_golden()


def load_golden(path: Path | None = None) -> list[dict]:
    """读取 JSONL 黄金集；空行跳过。"""
    target = path or _DEFAULT_GOLDEN
    with target.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def score_route_case(item: dict, decision: Any) -> dict:
    """把一条样本与一次路由决策转换为统一结果行。"""
    return {
        "id": item["id"],
        "question": item["question"],
        "expected": item["expected_capability"],
        "predicted": decision.capability,
        "capability_ok": decision.capability == item["expected_capability"],
        "reason": decision.reason,
    }


def compute_route_accuracy(results: list[dict]) -> tuple[int, int, float]:
    """返回 (correct, total, accuracy)；空集准确率按 0.0 处理。"""
    correct = sum(bool(r["capability_ok"]) for r in results)
    total = len(results)
    return correct, total, (correct / total if total else 0.0)
