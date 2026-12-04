"""Langfuse 适配器：只在此处出现 Langfuse SDK 调用。

实测基线：SDK 5.3.0 / Server 4.57.0；score 需 fields="details" 才能读回 metadata；
trace 归属只能靠 score metadata + 平台 PG 映射，trace/observation 上写不进 run 属性。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from agent_server.evaluation.provider import ExperimentRef, ScoreRecord

try:
    from langfuse import Langfuse  # type: ignore[import-not-found]
except ImportError:
    Langfuse = None  # type: ignore[assignment]


def _wrap_evaluator(evaluator: Any) -> Any:
    """把平台侧 dict 评分结果转成 SDK Evaluation；已是 SDK 对象则原样返回。"""
    def wrapped(**kwargs: Any) -> Any:
        result = evaluator(**kwargs)
        if isinstance(result, dict):
            from langfuse.experiment import Evaluation

            return Evaluation(**result)
        return result

    return wrapped


class LangfuseProvider:
    def __init__(
        self,
        *,
        public_key: str,
        secret_key: str,
        host: str,
        client: Any | None = None,
    ) -> None:
        if client is None:
            if Langfuse is None:
                raise RuntimeError("Langfuse SDK 未安装，Evaluation Provider 不可用")
            client = Langfuse(public_key=public_key, secret_key=secret_key, host=host)
        self._client = client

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
        result = await asyncio.to_thread(
            self._client.run_experiment,
            name=name,
            run_name=run_name,
            data=data,
            task=task,
            evaluators=[_wrap_evaluator(evaluator) for evaluator in evaluators],
            metadata=metadata,
            max_concurrency=max_concurrency,
        )
        return ExperimentRef(
            experiment_id=str(result.experiment_id),
            experiment_url=getattr(result, "experiment_url", None),
        )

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
        self._client.create_score(
            name=name,
            value=value,
            trace_id=trace_id,
            score_id=score_id,
            timestamp=timestamp,
            metadata=metadata,
        )
        self._client.flush()

    def get_scores(self, *, trace_id: str, name: str | None = None) -> list[ScoreRecord]:
        response = self._client.api.scores.get_many(
            trace_id=trace_id,
            name=name,
            fields="details",
            limit=100,
        )
        return [
            ScoreRecord(
                id=str(score.id),
                name=str(score.name),
                value=float(score.value),
                trace_id=trace_id,
                metadata=dict(getattr(score, "metadata", None) or {}),
            )
            for score in (response.data or [])
        ]

    def find_scores_by_metadata(
        self,
        *,
        run_id: str,
        name: str,
        since: datetime,
    ) -> list[ScoreRecord]:
        response = self._client.api.scores.get_many(
            name=name,
            from_timestamp=since,
            fields="details",
            limit=100,
        )
        records: list[ScoreRecord] = []
        for score in response.data or []:
            metadata = dict(getattr(score, "metadata", None) or {})
            if metadata.get("evaluation_run_id") != run_id:
                continue
            dump = score.model_dump() if hasattr(score, "model_dump") else {}
            external_trace_id = getattr(score, "trace_id", None) or dump.get("trace_id")
            records.append(
                ScoreRecord(
                    id=str(score.id),
                    name=str(score.name),
                    value=float(score.value),
                    trace_id=str(external_trace_id) if external_trace_id else None,
                    metadata=metadata,
                )
            )
        return records

    def get_trace_url(self, *, trace_id: str) -> str | None:
        return self._client.get_trace_url(trace_id=trace_id)
