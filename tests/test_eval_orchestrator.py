import asyncio

from agent_server.evaluation.execution import ExecutionResult
from agent_server.evaluation.gate import PASS
from agent_server.evaluation.orchestrator import EvaluationOrchestrator, RunSpec, snapshot
from agent_server.evaluation.policy import GatePolicy
from agent_server.evaluation.provider import ExperimentRef, ScoreRecord


class _Provider:
    def __init__(self):
        self.evaluations = []

    async def run_experiment(self, *, data, task, evaluators, **kwargs):
        for entry in data:
            output = await task(item=entry)  # 与 Langfuse SDK 一致：传整条 dataset item
            for evaluator in evaluators:
                self.evaluations.append(
                    evaluator(
                        input=entry["input"],
                        output=output,
                        expected_output=entry["expected_output"],
                        metadata=entry["metadata"],
                    )
                )
        return ExperimentRef(experiment_id="exp-1", experiment_url="http://lf/exp/1")

    async def find_scores_by_metadata(self, *, run_id, name, since, expected_count=0, timeout_seconds=30):
        return [
            ScoreRecord(
                id="lf-score-1",
                name=name,
                value=1.0,
                trace_id="lf-trace-1",
                metadata={"evaluation_run_id": run_id, "evaluation_case_id": "0"},
            )
        ]


class _Execution:
    async def execute(self, *, question, context):
        return ExecutionResult(
            status="success",
            output={"answer": "ok"},
            route="rag",
            execution_id="exec-" + context.case_id,
            metrics={"latency_ms": 1.0},
        )


class _Service:
    def __init__(self):
        self.runs = []
        self.cases = []
        self.scores = []
        self.gates = []
        self.statuses = []
        self.links = []

    async def create_run(self, **fields):
        self.runs.append(fields)

    async def update_run_status(self, run_id, status, **kwargs):
        self.statuses.append((run_id, status))

    async def update_run_metadata(self, run_id, metadata_snapshot):
        self.runs[-1]["metadata_snapshot"] = metadata_snapshot

    async def update_run_external_ids(self, run_id, *, experiment_id, experiment_url):
        self.runs[-1]["langfuse_experiment_id"] = experiment_id
        self.runs[-1]["langfuse_experiment_url"] = experiment_url

    async def link_langfuse_ids(self, *, run_id, case_id, trace_id, langfuse_score_id):
        self.links.append((run_id, case_id, trace_id, langfuse_score_id))

    async def create_case(self, **fields):
        self.cases.append(fields)
        return {"id": "internal-" + fields["dataset_item_id"]}

    async def record_score(self, **fields):
        self.scores.append(fields)

    async def save_gate_result(self, **fields):
        self.gates.append(fields)


def _items(n=6):
    return [
        {"id": str(i), "question": f"q{i}", "expected_capability": "rag"} for i in range(n)
    ]


def test_snapshot_is_content_based_and_order_sensitive():
    assert snapshot(_items()) == snapshot(_items())
    assert snapshot(_items())["dataset_sha256"] != snapshot(_items(5))["dataset_sha256"]


def test_orchestrator_runs_full_chain():
    provider = _Provider()
    service = _Service()
    orchestrator = EvaluationOrchestrator(
        provider=provider,
        execution_adapter=_Execution(),
        policy_loader=lambda _: (GatePolicy(name="gate", version="1"), "hash1"),
        service=service,
    )
    result = asyncio.run(
        orchestrator.run(
            items=_items(),
            spec=RunSpec(
                run_id="run-1",
                tenant_id="admin",
                git_commit="abc",
                config_fingerprint="cfg",
                dataset_path="eval/golden.jsonl",
                policy_path="eval/gate_policy.json",
            ),
        )
    )

    assert result["experiment_id"] == "exp-1"
    assert result["scores"]["route_accuracy"] == 1.0
    assert result["decision"] == PASS
    assert len(service.cases) == 6
    assert len(service.scores) == 1
    assert service.scores[0]["score_id"] == "run-1-route_accuracy"
    assert service.scores[0]["case_id"] == "internal-0"
    assert service.gates[0]["decision"] == PASS
    assert len(provider.evaluations) == 6
    assert service.runs[0]["dataset_sha256"] == result["dataset_sha256"]
    assert service.runs[0]["langfuse_experiment_id"] == "exp-1"
    assert service.links == [("run-1", "internal-0", "lf-trace-1", "lf-score-1")]
    assert result["linked_langfuse_scores"] == 1
    assert result["linked_langfuse_traces"] == 1
