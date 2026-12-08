"""P0-3：Orchestrator 结果真实性闭环与反向故障注入。"""

import asyncio

import pytest
from agent_server.api.evaluation_service import DataIntegrityError
from agent_server.evaluation.execution import ExecutionResult
from agent_server.evaluation.gate import (
    ERROR,
    EVIDENCE_COMPLETE,
    EVIDENCE_ERROR,
    EVIDENCE_PARTIAL,
    INCONCLUSIVE,
    PASS,
    ROUTER_QUALITY_PROFILE,
)
from agent_server.evaluation.orchestrator import (
    EvaluationOrchestrator,
    RunSpec,
    forensic_snapshot,
    snapshot,
)
from agent_server.evaluation.policy import GatePolicy
from agent_server.evaluation.provider import ExperimentRef, ScoreRecord


class _Provider:
    def __init__(self, *, case_ids=None, score_ids=None, fail=False):
        self.evaluations = []
        self.case_ids = case_ids
        self.score_ids = score_ids
        self.fail = fail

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
        if self.fail:
            raise RuntimeError("Langfuse 不可达")
        ids = self.case_ids if self.case_ids is not None else [str(i) for i in range(6)]
        return [
            ScoreRecord(
                id=self.score_ids[i] if self.score_ids else f"lf-score-{case_id}",
                name=name,
                value=1.0,
                trace_id=f"lf-trace-{case_id}",
                metadata={"evaluation_run_id": run_id, "evaluation_case_id": case_id},
            )
            for i, case_id in enumerate(ids)
        ]


class _Execution:
    def __init__(self, *, error_code=None):
        self.error_code = error_code

    async def execute(self, *, question, context):
        if self.error_code:
            return ExecutionResult(
                status="error",
                output={"error": "policy lost"},
                error_code=self.error_code,
                metrics={"latency_ms": 1.0},
            )
        return ExecutionResult(
            status="success",
            output={"answer": "ok"},
            route="rag",
            execution_id="exec-" + context.case_id,
            metrics={"latency_ms": 1.0},
        )


class _Service:
    def __init__(self, *, fail_score=False, fail_metric=False, fail_link=False):
        self.runs = []
        self.cases = []
        self.scores = []
        self.metrics = []
        self.gates = []
        self.statuses = []
        self.links = []
        self.evidence = []
        self.fail_score = fail_score
        self.fail_metric = fail_metric
        self.fail_link = fail_link
        self.cancel_requested = False
        self.baseline = None
        self.fingerprint_updates = []
        self.fingerprint_result = 1

    async def create_run(self, **fields):
        self.runs.append(fields)

    async def update_run_status(self, run_id, status, **kwargs):
        self.statuses.append((run_id, status))

    async def update_run_fingerprints(self, **fields):
        self.fingerprint_updates.append(fields)
        return self.fingerprint_result

    async def update_run_metadata(self, run_id, metadata_snapshot, *, tenant_id=None):
        if self.runs:
            self.runs[-1]["metadata_snapshot"] = metadata_snapshot

    async def update_run_external_ids(self, run_id, *, experiment_id, experiment_url, tenant_id=None):
        if self.runs:
            self.runs[-1]["langfuse_experiment_id"] = experiment_id
            self.runs[-1]["langfuse_experiment_url"] = experiment_url

    async def update_evidence_status(self, *, run_id, status, tenant_id=None):
        self.evidence.append(status)

    async def link_langfuse_ids(self, *, run_id, case_id, tenant_id=None, trace_id, langfuse_score_id):
        if self.fail_link:
            raise ValueError("错绑")
        self.links.append((run_id, case_id, trace_id, langfuse_score_id))
        return 1

    async def create_case(self, **fields):
        self.cases.append(fields)
        return {"id": "internal-" + fields["dataset_item_id"]}

    async def record_score(self, **fields):
        if self.fail_score:
            raise ValueError("写 Score 失败")
        self.scores.append(fields)

    async def create_run_metric(self, **fields):
        if self.fail_metric:
            raise ValueError("写 Run Metric 失败")
        self.metrics.append(fields)
        return fields

    async def save_gate_result(self, **fields):
        self.gates.append(fields)

    async def is_cancel_requested(self, *, run_id, tenant_id):
        return self.cancel_requested

    async def get_baseline(self, *, tenant_id, dataset_sha256, evaluator_version, profile):
        return self.baseline

    async def list_case_scores(self, *, run_id, tenant_id):
        return []

    async def set_baseline(self, **fields):
        self.baseline = {"id": fields["run_id"], **fields}

    async def request_cancel(self, *, run_id, tenant_id):
        self.cancel_requested = True
        return 1


def _items(n=6):
    return [
        {"id": str(i), "question": f"q{i}", "expected_capability": "rag"} for i in range(n)
    ]


def _spec(**overrides):
    fields = dict(
        run_id="run-1",
        tenant_id="admin",
        git_commit="abc",
        config_fingerprint="client-supplied",
        dataset_path="eval/golden.jsonl",
        policy_path="eval/gate_policy.json",
    )
    fields.update(overrides)
    return RunSpec(**fields)


def _orchestrator(provider=None, execution=None, service=None, **kwargs):
    return EvaluationOrchestrator(
        provider=provider or _Provider(),
        execution_adapter=execution or _Execution(),
        policy_loader=lambda _: (GatePolicy(name="gate", version="1"), "hash1"),
        service=service or _Service(),
        **kwargs,
    )


def test_snapshot_is_content_based_and_order_sensitive():
    assert snapshot(_items()) == snapshot(_items())
    assert snapshot(_items())["dataset_sha256"] != snapshot(_items(5))["dataset_sha256"]


def test_orchestrator_runs_full_chain_with_complete_evidence():
    provider = _Provider()
    service = _Service()
    result = asyncio.run(_orchestrator(provider=provider, service=service).run(items=_items(), spec=_spec()))

    assert result["decision"] == PASS
    assert result["run_status"] == "COMPLETED"
    assert result["evidence_status"] == EVIDENCE_COMPLETE
    assert len(service.cases) == 6
    assert len(service.scores) == 6  # 6 Case → 6 Score，不再只有 1 条
    assert len(service.metrics) == 1  # 1 Run Metric
    assert len(service.links) == 6
    assert result["linked_langfuse_scores"] == 6
    assert result["linked_langfuse_traces"] == 6
    assert service.evidence == [EVIDENCE_COMPLETE]
    assert service.gates[0]["decision"] == PASS
    assert service.gates[0]["result_detail"]["profile"] == ROUTER_QUALITY_PROFILE


def test_unsupported_side_effect_samples_are_skipped_not_failed():
    service = _Service()
    items = _items() + [
        {"id": "99", "question": "运行代码", "expected_capability": "code_execution"}
    ]
    result = asyncio.run(_orchestrator(service=service).run(items=items, spec=_spec()))

    assert result["skipped_cases"] == 1
    assert result["run_status"] == "COMPLETED"
    assert result["decision"] == PASS
    assert len(service.cases) == 7
    assert len(service.scores) == 6  # skipped 样本不写 Score，也不进 Gate 分母
    skipped = next(case for case in service.cases if case["dataset_item_id"] == "99")
    assert skipped["case_status"] == "skipped"
    assert skipped["error_code"] == "TOOL_FORBIDDEN"


def test_async_path_backfills_server_fingerprints():
    service = _Service()
    result = asyncio.run(
        _orchestrator(service=service).run(
            items=_items(), spec=_spec(), create_record=False
        )
    )

    assert service.runs == []  # 路由已先建 Run，Orchestrator 不重复 create
    assert len(service.fingerprint_updates) == 1
    update = service.fingerprint_updates[0]
    assert update["config_fingerprint"] == result["fingerprints"]["run_fingerprint"]
    assert update["evaluator_version"] == "route-exact-match.v1"


def test_async_path_fails_closed_when_fingerprint_write_affects_zero_rows():
    service = _Service()
    service.fingerprint_result = 0
    with pytest.raises(DataIntegrityError, match="指纹持久化失败"):
        asyncio.run(
            _orchestrator(service=service).run(
                items=_items(), spec=_spec(), create_record=False
            )
        )
    assert service.gates == []


def test_cancel_request_before_execution_stops_scores_and_marks_run_cancelled():
    service = _Service()
    service.cancel_requested = True
    result = asyncio.run(_orchestrator(service=service).run(items=_items(), spec=_spec()))

    assert result["run_status"] == "CANCELLED"
    assert result["decision"] == ERROR
    assert service.scores == []
    assert ("run-1", "CANCELLED") in service.statuses


def test_server_generates_fingerprints_and_ignores_client_value():
    service = _Service()
    spec = _spec(config_fingerprint="api_key=sk-secret-token")
    result = asyncio.run(_orchestrator(service=service).run(items=_items(), spec=spec))

    run_fp = service.runs[0]["config_fingerprint"]
    assert run_fp != "api_key=sk-secret-token"
    assert "secret" not in run_fp
    assert "skin" not in run_fp
    fps = result["fingerprints"]
    assert set(fps) == {"run_fingerprint", "evaluator_fingerprint"}
    assert all(len(v) == 64 for v in fps.values())
    metadata = service.runs[0]["metadata_snapshot"]
    assert "secret" not in metadata
    assert "api_key" not in metadata


def test_forensic_snapshot_fixed_schema_distinguishes_capture_states():
    from agent_server.evaluation.orchestrator import FORENSIC_SCHEMA_VERSION

    empty = forensic_snapshot(None, config_hash="h")
    assert empty == {
        "schema_version": FORENSIC_SCHEMA_VERSION,
        "captured": False,
        "planner": {"name": "", "version": ""},
        "model": {"provider": "", "model_id": ""},
        "capabilities": [],
        "tools": [],
        "runtime_version": empty["runtime_version"],
        "config_hash": "h",
    }
    captured = forensic_snapshot(
        {
            "planner_name": "graph",
            "planner_version": "v2",
            "provider": "openai",
            "model": "gpt-4o",
            "external_inputs": {"capability_versions": '{"rag":"v3"}'},
            "api_key": "sk-should-not-appear",
        },
        config_hash="h",
    )
    assert captured["captured"] is True
    assert captured["planner"] == {"name": "graph", "version": "v2"}
    assert captured["capabilities"] == [{"name": "rag", "version": "v3"}]
    assert "api_key" not in captured
    assert "sk-should-not-appear" not in str(captured)


def test_external_score_missing_does_not_change_run_status():
    provider = _Provider(case_ids=[str(i) for i in range(5)])
    service = _Service()
    result = asyncio.run(_orchestrator(provider=provider, service=service).run(items=_items(), spec=_spec()))
    assert result["run_status"] == "COMPLETED"
    assert result["evidence_status"] == EVIDENCE_PARTIAL
    assert result["decision"] == INCONCLUSIVE


def test_provider_lookup_exception_closes_into_evidence_error_and_gate():
    """Langfuse 回查异常：Run 不动、证据 ERROR、Gate 必须落库且判 ERROR。"""
    service = _Service()
    result = asyncio.run(
        _orchestrator(provider=_Provider(fail=True), service=service).run(
            items=_items(), spec=_spec()
        )
    )
    assert result["run_status"] == "COMPLETED"  # 外部失败不改 Run
    assert result["evidence_status"] == EVIDENCE_ERROR
    assert result["decision"] == ERROR
    assert service.evidence == [EVIDENCE_ERROR]
    assert len(service.gates) == 1
    assert service.gates[0]["decision"] == ERROR
    assert any("回查异常" in a for a in service.gates[0]["result_detail"]["binding_anomalies"])


def test_external_score_duplicate_and_misbind_yield_error():
    duplicate = _Provider(case_ids=["0"] * 6)
    dup_result = asyncio.run(_orchestrator(provider=duplicate).run(items=_items(), spec=_spec()))
    assert dup_result["evidence_status"] == EVIDENCE_ERROR
    assert dup_result["decision"] == ERROR

    misbound = _Provider(case_ids=[str(i) for i in range(5)] + ["99"])
    mis_result = asyncio.run(_orchestrator(provider=misbound).run(items=_items(), spec=_spec()))
    assert mis_result["evidence_status"] == EVIDENCE_ERROR
    assert mis_result["decision"] == ERROR


def test_score_and_metric_write_failures_never_pass():
    score_fail = _Service(fail_score=True)
    score_result = asyncio.run(_orchestrator(service=score_fail).run(items=_items(), spec=_spec()))
    assert score_result["evidence_status"] == EVIDENCE_ERROR
    assert score_result["decision"] == ERROR

    metric_fail = _Service(fail_metric=True)
    metric_result = asyncio.run(_orchestrator(service=metric_fail).run(items=_items(), spec=_spec()))
    assert metric_result["evidence_status"] == EVIDENCE_ERROR
    assert metric_result["decision"] == ERROR


def test_link_data_integrity_error_is_not_swallowed():
    service = _Service(fail_link=True)
    result = asyncio.run(_orchestrator(service=service).run(items=_items(), spec=_spec()))
    assert result["evidence_status"] == EVIDENCE_ERROR
    assert result["decision"] == ERROR
    assert result["linked_langfuse_scores"] == 0


def test_policy_error_sets_run_error():
    service = _Service()
    orchestrator = _orchestrator(
        execution=_Execution(error_code="EVALUATION_POLICY_ERROR"), service=service
    )
    result = asyncio.run(orchestrator.run(items=_items(), spec=_spec()))
    assert result["run_status"] == "ERROR"
    assert result["decision"] == ERROR


def test_safety_status_defaults_to_not_run_and_can_be_injected():
    default = asyncio.run(_orchestrator().run(items=_items(), spec=_spec()))
    assert default["safety_status"] == "NOT_RUN"
    injected = asyncio.run(
        _orchestrator(safety_evaluator=lambda: "FAIL").run(items=_items(), spec=_spec())
    )
    assert injected["safety_status"] == "FAIL"
    assert injected["decision"] == "FAIL"


def test_full_agent_profile_with_safety_not_run_is_inconclusive():
    result = asyncio.run(
        _orchestrator().run(items=_items(), spec=_spec(profile="full_agent_profile"))
    )
    assert result["decision"] == INCONCLUSIVE
