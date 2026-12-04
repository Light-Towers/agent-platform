"""Evaluation Provider 契约：上层只依赖此接口，不直接依赖 Langfuse SDK。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


@dataclass(frozen=True)
class ExperimentRef:
    experiment_id: str
    experiment_url: str | None = None


@dataclass(frozen=True)
class ScoreRecord:
    id: str
    name: str
    value: float
    trace_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class EvaluationProvider(Protocol):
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
    ) -> ExperimentRef: ...

    def write_score(
        self,
        *,
        name: str,
        value: float,
        trace_id: str,
        score_id: str,
        timestamp: datetime,
        metadata: dict[str, Any],
    ) -> None: ...

    def get_scores(self, *, trace_id: str, name: str | None = None) -> list[ScoreRecord]: ...

    def find_scores_by_metadata(
        self,
        *,
        run_id: str,
        name: str,
        since: datetime,
    ) -> list[ScoreRecord]:
        """按 score metadata 回查外部系统记录；trace_id/metadata 只有在拿到真实记录后才有意义。"""
        ...

    def get_trace_url(self, *, trace_id: str) -> str | None: ...
