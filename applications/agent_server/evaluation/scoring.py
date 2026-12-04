"""黄金集评分纯函数（CI 与评测实验共用同一把尺）。

只做确定性、无外部依赖的判定与计分；CLI 参数、LLM 不可用时的
SKIP/WARN 与退出码语义留在 eval/run_eval.py。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_DEFAULT_GOLDEN = Path(__file__).resolve().parents[3] / "eval" / "golden.jsonl"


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
