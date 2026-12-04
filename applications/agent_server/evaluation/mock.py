"""内存 Mock Provider：单测用，不依赖 SDK 或网络。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from agent_server.evaluation.provider import ExperimentRef, ScoreRecord


class MockProvider:
    def __init__(self) -> None:
        self.experiments: list[dict[str, Any]] = []
        self.scores: list[ScoreRecord] = []

    async def run_experiment(
        self,
        *,
        name: str,
        run_name: str,
        data: list[dict[str, Any]],
        task: Any,
        evaluators: list[Any],
        metadata: dict[str, str],
        max_concurrency: int = 1,
    ) -> ExperimentRef:
        self.experiments.append({"name": name, "run_name": run_name, "data": data, "metadata": metadata})
        index = len(self.experiments)
        return ExperimentRef(experiment_id=f"exp-{index}", experiment_url=f"http://mock/experiments/{index}")

    def write_score(
        self,
        *,
        name: str,
        value: float,
        trace_id: str,
        score_id: str,
        timestamp: datetime,
        metadata: dict[str, Any],
    ) -> None:
        existing = next((s for s in self.scores if s.id == score_id and s.name == name), None)
        if existing is not None:
            self.scores.remove(existing)
        self.scores.append(
            ScoreRecord(id=score_id, name=name, value=value, trace_id=trace_id, metadata=dict(metadata))
        )

    def get_scores(self, *, trace_id: str, name: str | None = None) -> list[ScoreRecord]:
        return [
            s
            for s in self.scores
            if s.trace_id == trace_id and (name is None or s.name == name)
        ]

    async def find_scores_by_metadata(
        self,
        *,
        run_id: str,
        name: str,
        since: datetime,
        expected_count: int = 0,
        timeout_seconds: float = 30.0,
    ) -> list[ScoreRecord]:
        return [
            score
            for score in self.scores
            if score.name == name and score.metadata.get("evaluation_run_id") == run_id
        ]

    def get_trace_url(self, *, trace_id: str) -> str | None:
        return f"http://mock/traces/{trace_id}"
