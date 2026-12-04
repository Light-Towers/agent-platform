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

    def _query_scores_by_metadata(
        self, *, run_id: str, name: str, since: datetime
    ) -> list[ScoreRecord]:
        # Score 对象不暴露 trace_id（实测 5.3.0 / 4.57.0），只能先从 observations
        # 取真实外部 trace id，再按 trace 回查 score metadata，禁止用平台 id 冒充。
        observations = self._client.api.observations.get_many(
            fields="io,usage",
            limit=100,
            from_start_time=since,
        )
        trace_ids = {
            str(observation.trace_id)
            for observation in (observations.data or [])
            if getattr(observation, "trace_id", None)
        }
        records: list[ScoreRecord] = []
        for trace_id in trace_ids:
            response = self._client.api.scores.get_many(
                trace_id=trace_id,
                name=name,
                fields="details",
                limit=100,
            )
            for score in response.data or []:
                metadata = dict(getattr(score, "metadata", None) or {})
                if metadata.get("evaluation_run_id") != run_id:
                    continue
                records.append(
                    ScoreRecord(
                        id=str(score.id),
                        name=str(score.name),
                        value=float(score.value),
                        trace_id=trace_id,
                        metadata=metadata,
                    )
                )
        return records

    async def find_scores_by_metadata(
        self,
        *,
        run_id: str,
        name: str,
        since: datetime,
        expected_count: int = 0,
        timeout_seconds: float = 30.0,
    ) -> list[ScoreRecord]:
        """外部 score 异步摄入：有界轮询到期望数量或超时，取到多少算多少。"""
        deadline = asyncio.get_running_loop().time() + max(timeout_seconds, 0)
        records: list[ScoreRecord] = []
        while True:
            records = await asyncio.to_thread(
                self._query_scores_by_metadata,
                run_id=run_id,
                name=name,
                since=since,
            )
            if len(records) >= expected_count or asyncio.get_running_loop().time() >= deadline:
                return records
            await asyncio.sleep(2)

    def get_trace_url(self, *, trace_id: str) -> str | None:
        return self._client.get_trace_url(trace_id=trace_id)
