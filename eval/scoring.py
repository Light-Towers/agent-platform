"""兼容壳：评分实现已迁到 agent_server.evaluation.scoring。

根 eval 与 knowledge-service/eval 存在同名包冲突，CLI 以脚本目录优先导入；
实现保持单一来源，避免 CI 与实验评分分叉。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_server.evaluation.scoring import (  # noqa: E402
    compute_route_accuracy,
    load_golden,
    score_route_case,
)

__all__ = ["load_golden", "score_route_case", "compute_route_accuracy"]
