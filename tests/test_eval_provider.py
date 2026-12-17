import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

from agent_server.evaluation.langfuse_adapter import LangfuseProvider
from agent_server.evaluation.mock import MockProvider


def test_mock_provider_handles_experiment_scores_and_trace_url():
    provider = MockProvider()
    ref = asyncio.run(
        provider.run_experiment(
            name="eval",
            run_name="run-1",
            data=[{"input": {"question": "q"}}],
            task=lambda: None,
            evaluators=[],
            metadata={"evaluation_run_id": "run-1"},
        )
    )
    assert ref.experiment_id == "exp-1"

    ts = datetime(2026, 12, 4, tzinfo=timezone.utc)
    payload = {"evaluation_run_id": "run-1", "evaluation_case_id": "case-1"}
    for _ in range(2):
        provider.write_score(
            name="route_accuracy",
            value=1.0,
            trace_id="trace-1",
            score_id="score-1",
            timestamp=ts,
            metadata=payload,
        )

    scores = provider.get_scores(trace_id="trace-1", name="route_accuracy")
    assert len(scores) == 1
    assert scores[0].metadata == payload
    assert provider.get_trace_url(trace_id="trace-1") == "http://mock/traces/trace-1"
    found = asyncio.run(
        provider.find_scores_by_metadata(
            run_id="run-1", name="route_accuracy", since=ts, expected_count=1
        )
    )
    assert len(found) == 1
    assert found[0].metadata == payload


class _FakeScores:
    def __init__(self) -> None:
        self.kwargs: dict = {}

    def get_many(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(
            data=[
                SimpleNamespace(
                    id="s1",
                    name="route_accuracy",
                    value=0.9,
                    metadata={"evaluation_run_id": "run-1"},
                )
            ]
        )


class _FakeObservations:
    def get_many(self, **kwargs):
        return SimpleNamespace(data=[SimpleNamespace(trace_id="trace-1")])


class _FakeClient:
    def __init__(self) -> None:
        self.scores_api = _FakeScores()
        self.experiment_kwargs: dict = {}
        self.created: list[dict] = []
        self.flush_count = 0

    @property
    def api(self):
        return SimpleNamespace(scores=self.scores_api, observations=_FakeObservations())

    def run_experiment(self, **kwargs):
        self.experiment_kwargs = kwargs
        return SimpleNamespace(experiment_id="exp-9", experiment_url="http://lf/experiments/9")

    def create_score(self, **kwargs):
        self.created.append(kwargs)

    def flush(self):
        self.flush_count += 1

    def get_trace_url(self, *, trace_id: str):
        return f"http://lf/traces/{trace_id}"


def test_langfuse_adapter_delegates_with_required_fields():
    client = _FakeClient()
    provider = LangfuseProvider(public_key="pk", secret_key="sk", host="http://lf", client=client)

    ref = asyncio.run(
        provider.run_experiment(
            name="eval",
            run_name="run-1",
            data=[{"input": {"question": "q"}}],
            task=lambda: None,
            evaluators=[],
            metadata={"evaluation_run_id": "run-1"},
        )
    )
    assert ref.experiment_id == "exp-9"
    assert ref.experiment_url == "http://lf/experiments/9"
    assert client.experiment_kwargs["max_concurrency"] == 1

    ts = datetime(2026, 12, 4, tzinfo=timezone.utc)
    provider.write_score(
        name="route_accuracy",
        value=1.0,
        trace_id="trace-1",
        score_id="score-1",
        timestamp=ts,
        metadata={"evaluation_run_id": "run-1"},
    )
    assert client.created[0]["score_id"] == "score-1"
    assert client.created[0]["metadata"] == {"evaluation_run_id": "run-1"}
    assert client.flush_count == 1

    scores = provider.get_scores(trace_id="trace-1", name="route_accuracy")
    assert client.scores_api.kwargs["fields"] == "details"
    assert scores[0].metadata == {"evaluation_run_id": "run-1"}
    assert provider.get_trace_url(trace_id="trace-1") == "http://lf/traces/trace-1"

    found = asyncio.run(
        provider.find_scores_by_metadata(
            run_id="run-1", name="route_accuracy", since=ts, expected_count=1, timeout_seconds=0
        )
    )
    assert client.scores_api.kwargs["fields"] == "details"
    assert client.scores_api.kwargs["trace_id"] == "trace-1"
    assert len(found) == 1
    assert found[0].trace_id == "trace-1"
    assert found[0].metadata == {"evaluation_run_id": "run-1"}
