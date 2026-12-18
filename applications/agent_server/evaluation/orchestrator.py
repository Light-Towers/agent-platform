"""Evaluation Orchestrator：把黄金集 → 真实执行 → 评分 → 落库 → 门禁串成一次 Run。

不自建调度器：case 并发由 Langfuse SDK Runner 控制（max_concurrency=1）；
本模块只负责 Run 状态、快照固化、证据链与结果汇编。

P0-3 结果真实性纪律：

* 逐 Case 写 Score；Run 汇总写 Run Metric（不再把汇总分绑到第一条 Case）。
* 三层指纹由服务端生成，忽略请求中的 config_fingerprint；密钥不进 hash / metadata。
* 每条 Case 写固定 schema 的 forensic_snapshot（区分未采集 / 已采集）。
* Run 状态只反映 Agent 执行；外部 Score 超时只改变证据状态与 Gate。
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Mapping

from agent_server.api.evaluation_service import DataIntegrityError
from agent_server.evaluation.execution import AgentExecutionAdapter, EvaluationContext
from agent_server.evaluation.gate import (
    EVIDENCE_COMPLETE,
    EVIDENCE_ERROR,
    EVIDENCE_PARTIAL,
    ROUTER_QUALITY_PROFILE,
    SAFETY_NOT_RUN,
    decide,
)
from agent_server.evaluation.policy import GatePolicy, load_policy
from agent_server.evaluation.provider import EvaluationProvider
from agent_server.evaluation.scoring import expected_case_ids_hash

PolicyLoader = Callable[[str | Path], tuple[GatePolicy, str]]
OwnershipGuard = Callable[[], Awaitable[None]]


class WorkerLeaseLost(RuntimeError):
    """评测 Worker 失去执行权；后续 Case 与证据写入必须停止。"""

EVALUATOR_VERSION = "route-exact-match.v1"
EVALUATOR_CONFIG_VERSION = "gate-policy.v1"
METRIC_VERSION = "v1"
FORENSIC_SCHEMA_VERSION = "1"
# 这些能力有写/执行副作用，P0 EvaluationPolicy 明确排除；样本记录为 skipped，
# 不计入 Run 质量判决分母，也不伪造 Score。
UNSUPPORTED_EVALUATION_CAPABILITIES = frozenset({"code_execution", "mcp", "sandbox"})

# 指纹/元数据白名单：只纳入可复现的非密钥字段（P0-0 冻结决策）
_SETTINGS_WHITELIST = (
    "runtime_mode",
    "default_tenant_id",
    "memory_enabled",
    "memory_extraction_enabled",
    "image_qa_force_deterministic",
    "llm_fallback_model",
    "embedding_mode",
)
_SECRET_KEY_HINTS = (
    "key", "token", "secret", "password", "credential", "authorization", "apikey",
)
_POLICY_ERROR_CODES = frozenset({"EVALUATION_POLICY_ERROR"})


def _scrub(value: Any) -> Any:
    """递归剔除疑似密钥字段；指纹输入与 metadata_snapshot 共用同一套脱敏。"""
    if isinstance(value, Mapping):
        return {
            str(k): _scrub(v)
            for k, v in value.items()
            if not any(hint in str(k).lower().replace("_", "") for hint in _SECRET_KEY_HINTS)
        }
    if isinstance(value, (list, tuple)):
        return [_scrub(v) for v in value]
    return value


def _canonical(value: Any) -> str:
    return json.dumps(
        _scrub(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _runtime_version() -> str:
    try:
        return importlib.metadata.version("agent-runtime")
    except Exception:  # noqa: BLE001 —— 未安装 dist-info 时如实标记，不伪造版本
        return "unknown"


RUNTIME_VERSION = _runtime_version()


@dataclass(frozen=True)
class RunSpec:
    run_id: str
    tenant_id: str
    git_commit: str
    config_fingerprint: str  # 兼容旧调用方；服务端忽略，始终自行生成三层指纹
    dataset_path: str
    policy_path: str
    profile: str = ROUTER_QUALITY_PROFILE
    dataset_version: str = "golden.v1"
    evaluator_version: str = EVALUATOR_VERSION
    agent_version: str = ""
    image_digest: str = ""
    timeout_minutes: int = 30


def snapshot(items: list[Mapping[str, Any]]) -> dict[str, Any]:
    """固化样本清单与内容摘要；评估期间不再重读工作区文件。

    expected_case_ids 是 Coverage 复核的权威 expected set：规范化、排序后的
    完整 Case ID 列表；expected_case_ids_hash 为完整 SHA-256（不截断，
    case_order_hash 仅保留兼容用途）。二者随 Run 的 metadata_snapshot 固化。
    """
    canonical = _canonical(list(items))
    ids = [str(item["id"]) for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("golden dataset contains duplicate case ids")
    expected_ids = sorted(ids)
    return {
        "dataset_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "case_count": len(items),
        "case_order_hash": hashlib.sha256("|".join(ids).encode("utf-8")).hexdigest()[:16],
        "expected_case_ids": expected_ids,
        "expected_case_ids_hash": expected_case_ids_hash(expected_ids),
        "schema_version": "golden.v1",
        "parser_version": "orchestrator.v1",
    }


def _settings_subset() -> dict[str, Any]:
    """服务端指纹用的配置白名单——绝不带入 *_key / *_secret / dsn。"""
    try:
        from agent_server.config import get_settings

        settings = get_settings()
    except Exception:  # noqa: BLE001 —— 取不到配置时留空，不降级为客户端输入
        return {}
    return {name: getattr(settings, name) for name in _SETTINGS_WHITELIST if hasattr(settings, name)}


def _fingerprints(
    *, spec: RunSpec, snap: Mapping[str, Any], policy_hash: str
) -> dict[str, str]:
    run_fingerprint = _sha(
        {
            "git_rev": spec.git_commit,
            "settings": _settings_subset(),
            "dataset_sha256": snap["dataset_sha256"],
            "dataset_version": spec.dataset_version,
            "evaluator_version": spec.evaluator_version,
            "agent_version": spec.agent_version or spec.git_commit,
            "image_digest": spec.image_digest,
            "policy_hash": policy_hash,
            "parser_version": snap["parser_version"],
            "timeout_minutes": spec.timeout_minutes,
        }
    )
    evaluator_fingerprint = _sha(
        {
            "evaluator_version": EVALUATOR_VERSION,
            "evaluator_config_version": EVALUATOR_CONFIG_VERSION,
            "policy_hash": policy_hash,
            "metric": "route_accuracy",
            "metric_version": METRIC_VERSION,
        }
    )
    return {
        "run_fingerprint": run_fingerprint,
        "evaluator_fingerprint": evaluator_fingerprint,
    }


def forensic_snapshot(forensic: Mapping[str, Any] | None, *, config_hash: str) -> dict[str, Any]:
    """固定 schema 的逐 Case 版本指纹；区分未采集 / 明确未采到 / 完整采集。"""
    result: dict[str, Any] = {
        "schema_version": FORENSIC_SCHEMA_VERSION,
        "captured": False,
        "planner": {"name": "", "version": ""},
        "model": {"provider": "", "model_id": ""},
        "capabilities": [],
        "tools": [],
        "runtime_version": RUNTIME_VERSION,
        "config_hash": config_hash,
    }
    if not forensic:
        return result  # captured=False：本次明确未采到（历史行才是 '{}'）
    result["captured"] = True
    result["planner"] = {
        "name": str(forensic.get("planner_name") or "unknown"),
        "version": str(forensic.get("planner_version") or ""),
    }
    result["model"] = {
        "provider": str(forensic.get("provider") or ""),
        "model_id": str(forensic.get("model") or ""),
    }
    external = forensic.get("external_inputs") or {}
    raw_capabilities = external.get("capability_versions") if isinstance(external, Mapping) else None
    capabilities: list[dict[str, str]] = []
    if isinstance(raw_capabilities, str):
        try:
            parsed = json.loads(raw_capabilities)
        except (TypeError, ValueError):
            parsed = {}
    else:
        parsed = raw_capabilities or {}
    if isinstance(parsed, Mapping):
        capabilities = [
            {"name": str(name), "version": str(version)} for name, version in sorted(parsed.items())
        ]
    result["capabilities"] = capabilities
    return _scrub(result)


class EvaluationOrchestrator:
    def __init__(
        self,
        *,
        provider: EvaluationProvider,
        execution_adapter: AgentExecutionAdapter,
        policy_loader: PolicyLoader = load_policy,
        service: Any | None = None,
        safety_evaluator: Callable[[], str] | None = None,
        ownership_guard: OwnershipGuard | None = None,
    ) -> None:
        self._provider = provider
        self._execution = execution_adapter
        self._policy_loader = policy_loader
        self._service = service
        # P0 不建完整 Safety Evaluator；未注入即明确 NOT_RUN，绝不默认 PASS。
        self._safety_evaluator = safety_evaluator
        self._ownership_guard = ownership_guard

    def _svc(self):
        if self._service is not None:
            return self._service
        from agent_server.api import evaluation_service

        return evaluation_service

    async def _assert_owner(self) -> None:
        """每个 Case 与每次证据写入前确认执行权；失效即停止旧 Worker。"""
        if self._ownership_guard is not None:
            await self._ownership_guard()

    async def run(
        self,
        *,
        items: list[Mapping[str, Any]],
        spec: RunSpec,
        create_record: bool = True,
    ) -> dict[str, Any]:
        if not items:
            raise ValueError("黄金集为空，拒绝创建评估 Run")
        snap = snapshot(items)
        policy, policy_hash = self._policy_loader(spec.policy_path)
        fps = _fingerprints(spec=spec, snap=snap, policy_hash=policy_hash)
        svc = self._svc()
        run_started_at = datetime.now(timezone.utc)

        if create_record:
            await svc.create_run(
                id=spec.run_id,
                tenant_id=spec.tenant_id,
                git_commit=spec.git_commit,
                # 客户端传入的 config_fingerprint 被忽略（P0-0 冻结决策）
                config_fingerprint=fps["run_fingerprint"],
                dataset_path=spec.dataset_path,
                policy_version=policy.version,
                policy_hash=policy_hash,
                config_version=spec.evaluator_version,
                evaluator_config_version=EVALUATOR_CONFIG_VERSION,
                evaluator_version=spec.evaluator_version,
                agent_version=spec.agent_version or spec.git_commit,
                image_digest=spec.image_digest,
                dataset_version=spec.dataset_version,
                profile=spec.profile,
                timeout_minutes=spec.timeout_minutes,
                run_status="PREPARING",
                **snap,
            )
        else:
            updated = await svc.update_run_fingerprints(
                run_id=spec.run_id,
                tenant_id=spec.tenant_id,
                config_fingerprint=fps["run_fingerprint"],
                policy_version=policy.version,
                policy_hash=policy_hash,
                evaluator_config_version=EVALUATOR_CONFIG_VERSION,
                evaluator_version=spec.evaluator_version,
                agent_version=spec.agent_version or spec.git_commit,
                image_digest=spec.image_digest,
            )
            if updated != 1:
                raise DataIntegrityError("Run 指纹持久化失败，拒绝继续执行评测")
            await svc.update_run_status(
                spec.run_id, "PREPARING", tenant_id=spec.tenant_id
            )

        cases: list[dict[str, Any]] = []
        scorer_errors: list[str] = []
        deadline = time.monotonic() + max(spec.timeout_minutes, 1) * 60
        aborted_status: str | None = None

        async def task(*, item, **kwargs):
            nonlocal aborted_status
            await self._assert_owner()
            case_id = _case_id(item)
            expected_capability = str(item.get("expected_output", ""))
            if expected_capability in UNSUPPORTED_EVALUATION_CAPABILITIES:
                cases.append(
                    {
                        "case_id": case_id,
                        "case_status": "skipped",
                        "error_code": "TOOL_FORBIDDEN",
                        "execution_id": "",
                        "trace_id": "",
                        "latency_ms": 0.0,
                        "output": {
                            "answer": "",
                            "route": "",
                            "error": f"评测 Profile 不支持有副作用能力：{expected_capability}",
                        },
                        "forensic": {},
                    }
                )
                return {"skipped": True, "error_code": "TOOL_FORBIDDEN"}

            await self._assert_owner()
            if await svc.is_cancel_requested(run_id=spec.run_id, tenant_id=spec.tenant_id):
                aborted_status = "CANCELLED"
                cases.append(
                    {
                        "case_id": case_id, "case_status": "error", "error_code": "CANCELLED",
                        "execution_id": "", "trace_id": "", "latency_ms": 0.0,
                        "output": {"answer": "", "route": "", "error": "评测任务已取消"},
                        "forensic": {},
                    }
                )
                return {"aborted": True, "error_code": "CANCELLED"}
            if time.monotonic() >= deadline:
                aborted_status = "TIMEOUT"
                cases.append(
                    {
                        "case_id": case_id, "case_status": "error", "error_code": "TIMEOUT",
                        "execution_id": "", "trace_id": "", "latency_ms": 0.0,
                        "output": {"answer": "", "route": "", "error": "评测任务超时"},
                        "forensic": {},
                    }
                )
                return {"aborted": True, "error_code": "TIMEOUT"}

            context = EvaluationContext(
                run_id=spec.run_id, case_id=case_id, tenant_id=spec.tenant_id
            )
            result = await self._execution.execute(
                question=_question(item), context=context
            )
            cases.append(
                {
                    "case_id": case_id,
                    "case_status": "success" if result.status == "success" else "error",
                    "error_code": result.error_code or "",
                    "execution_id": result.execution_id or "",
                    "trace_id": result.trace_id or "",
                    "latency_ms": result.metrics.get("latency_ms", 0.0),
                    "output": {
                        "answer": result.output.get("answer", ""),
                        "route": result.route,
                        "error": result.output.get("error", ""),
                    },
                    "forensic": result.forensic,
                }
            )
            return {
                "answer": result.output.get("answer", ""),
                "route": result.route,
                "error_code": result.error_code,
            }

        def evaluator(*, input, output, expected_output, metadata, **kwargs):
            if output.get("skipped") or output.get("aborted"):
                return None
            try:
                matched = output.get("route") == expected_output
                return {
                    "name": "route_accuracy",
                    "value": 1.0 if matched else 0.0,
                    "metadata": {
                        "evaluation_run_id": spec.run_id,
                        "evaluation_case_id": str(input.get("id", "")),
                    },
                }
            except Exception as exc:  # noqa: BLE001 —— 本地评分异常 → 证据 ERROR
                scorer_errors.append(f"{type(exc).__name__}: {exc}")
                return {
                    "name": "route_accuracy",
                    "value": 0.0,
                    "metadata": {"evaluation_run_id": spec.run_id, "evaluation_error": "true"},
                }

        data = [
            {
                "input": {"id": str(item["id"]), "question": item["question"]},
                "expected_output": item["expected_capability"],
                "metadata": {"case_id": str(item["id"])},
            }
            for item in items
        ]
        await svc.update_run_status(
            spec.run_id, "RUNNING", tenant_id=spec.tenant_id
        )
        experiment = await self._provider.run_experiment(
            name=f"eval-{spec.run_id}",
            run_name=spec.run_id,
            data=data,
            task=task,
            evaluators=[evaluator],
            metadata=_scrub({"evaluation_run_id": spec.run_id, "tenant_id": spec.tenant_id}),
            max_concurrency=1,
        )
        await self._assert_owner()
        await svc.update_run_external_ids(
            spec.run_id,
            experiment_id=experiment.experiment_id,
            experiment_url=experiment.experiment_url or "",
            tenant_id=spec.tenant_id,
        )

        # Run 状态只反映 Agent 执行；Policy 丢失 → ERROR，部分 Case 失败 → INCOMPLETE
        policy_errors = [
            case for case in cases if case["error_code"] in _POLICY_ERROR_CODES
        ]
        failed_cases = [
            case for case in cases
            if case["case_status"] not in {"success", "skipped"}
        ]
        if aborted_status:
            execution_status = aborted_status
        elif policy_errors:
            execution_status = "ERROR"
        elif failed_cases:
            execution_status = "INCOMPLETE"
        else:
            execution_status = "COMPLETED"
        await svc.update_run_status(
            spec.run_id, "SCORING", tenant_id=spec.tenant_id
        )

        case_forensics = {
            case["case_id"]: forensic_snapshot(
                case["forensic"], config_hash=fps["evaluator_fingerprint"]
            )
            for case in cases
        }
        # metadata_snapshot 只放脱敏后的指纹；不再把最后一条 case 的 forensic 混入 Run
        await svc.update_run_metadata(
            spec.run_id,
            _scrub(
                {
                    "git_commit": spec.git_commit,
                    "fingerprints": fps,
                    "profile": spec.profile,
                    "forensic_schema_version": FORENSIC_SCHEMA_VERSION,
                    # Coverage 权威 expected set（Run 创建时固化，Coverage Validator 复核）
                    "expected_case_ids": snap["expected_case_ids"],
                    "expected_case_ids_hash": snap["expected_case_ids_hash"],
                }
            ),
            tenant_id=spec.tenant_id,
        )

        case_ids: dict[str, str] = {}
        for case in cases:
            await self._assert_owner()
            created = await svc.create_case(
                run_id=spec.run_id,
                tenant_id=spec.tenant_id,
                dataset_item_id=case["case_id"],
                execution_id=case["execution_id"],
                trace_id=case["trace_id"],
                case_status=case["case_status"],
                error_code=case["error_code"],
                latency_ms=case["latency_ms"],
                output=_scrub(case["output"]),
                forensic_snapshot=case_forensics[case["case_id"]],
            )
            if created:
                case_ids[case["case_id"]] = str(created["id"])

        # 逐 Case 写 Score（不再是"汇总分绑第一条 Case"）
        successful = [case for case in cases if case["case_status"] == "success"]
        actual_score_keys: list[tuple[str, str, str]] = []
        score_failures: list[str] = []
        for case in cases:
            if case["case_status"] == "skipped" or case["error_code"] in {"CANCELLED", "TIMEOUT"}:
                continue
            await self._assert_owner()
            expected = _expected(items, case["case_id"])
            value = (
                1.0
                if case["case_status"] == "success" and case["output"]["route"] == expected
                else 0.0
            )
            try:
                await svc.record_score(
                    run_id=spec.run_id,
                    case_id=case_ids.get(case["case_id"], case["case_id"]),
                    tenant_id=spec.tenant_id,
                    name="route_accuracy",
                    value=value,
                    metric_version=METRIC_VERSION,
                    evaluator_config_version=EVALUATOR_CONFIG_VERSION,
                    score_id=f"{spec.run_id}-{case['case_id']}-route_accuracy-{METRIC_VERSION}",
                    persist_status="PENDING",
                    metadata=_scrub(
                        {
                            "evaluation_run_id": spec.run_id,
                            "evaluation_case_id": case["case_id"],
                        }
                    ),
                )
                actual_score_keys.append(
                    (case_ids.get(case["case_id"], case["case_id"]), "route_accuracy", METRIC_VERSION)
                )
            except Exception as exc:  # noqa: BLE001 —— 写失败必须阻断 PASS
                score_failures.append(f"{type(exc).__name__}: {exc}")

        # Run 汇总写独立 Run Metric
        accuracy = (
            sum(
                1
                for case in successful
                if case["output"]["route"] == _expected(items, case["case_id"])
            )
            / len(successful)
            if successful
            else 0.0
        )
        await self._assert_owner()
        metric_failure: str | None = None
        try:
            await svc.create_run_metric(
                run_id=spec.run_id,
                tenant_id=spec.tenant_id,
                name="route_accuracy",
                aggregate_value=accuracy,
                sample_count=len(successful),
                metric_version=METRIC_VERSION,
                evaluator_config_version=EVALUATOR_CONFIG_VERSION,
                statistics=_scrub(
                    {
                        "matched": sum(
                            1
                            for case in successful
                            if case["output"]["route"] == _expected(items, case["case_id"])
                        ),
                        "total": len(cases),
                        "successful": len(successful),
                    }
                ),
            )
        except Exception as exc:  # noqa: BLE001
            metric_failure = f"{type(exc).__name__}: {exc}"

        # 外部 Score 关联：错绑不再静默兜底到 case 0
        linked_scores = 0
        linked_traces = 0
        binding_anomalies: list[str] = []
        # 回查异常必须闭环：Run 状态不动，证据转 ERROR，Gate 照常落库（ERROR）。
        # 不捕获会让证据停在 PENDING、Gate 不落库、API 只认 ValueError → 500。
        try:
            external_scores = await self._provider.find_scores_by_metadata(
                run_id=spec.run_id,
                name="route_accuracy",
                since=run_started_at,
                expected_count=len(successful),
                timeout_seconds=30.0,
            )
        except Exception as exc:  # noqa: BLE001 —— 外部系统异常一律转证据 ERROR
            binding_anomalies.append(f"外部 Score 回查异常：{type(exc).__name__}: {exc}")
            external_scores = []
        linked_case_ids: set[str] = set()
        for external_score in external_scores:
            await self._assert_owner()
            external_case_id = str(external_score.metadata.get("evaluation_case_id", ""))
            internal_case_id = case_ids.get(external_case_id)
            if internal_case_id is None:
                binding_anomalies.append(f"外部 Score 关联到未知 Case：{external_case_id}")
                continue
            if internal_case_id in linked_case_ids:
                binding_anomalies.append(f"同一 Case 被多条外部 Score 关联：{external_case_id}")
                continue
            try:
                updated = await svc.link_langfuse_ids(
                    run_id=spec.run_id,
                    case_id=internal_case_id,
                    tenant_id=spec.tenant_id,
                    trace_id=external_score.trace_id or "",
                    langfuse_score_id=external_score.id,
                )
            except Exception as exc:  # noqa: BLE001 —— 数据完整性错误 → 证据 ERROR
                binding_anomalies.append(f"{type(exc).__name__}: {exc}")
                continue
            if updated != 1:
                binding_anomalies.append(f"外部 Score 实际更新 {updated} 行")
                continue
            linked_case_ids.add(internal_case_id)
            linked_scores += 1
            if external_score.trace_id:
                linked_traces += 1

        # 证据状态：外部 Score 缺失/超时只改证据，不改 Run
        expected_score_keys = [
            (case_ids.get(case["case_id"], case["case_id"]), "route_accuracy", METRIC_VERSION)
            for case in successful
        ]
        if scorer_errors or score_failures or metric_failure or binding_anomalies:
            evidence_status = EVIDENCE_ERROR
        elif len(linked_case_ids) < len(expected_score_keys):
            evidence_status = EVIDENCE_PARTIAL
        else:
            evidence_status = EVIDENCE_COMPLETE
        await self._assert_owner()
        await svc.update_evidence_status(
            run_id=spec.run_id, status=evidence_status, tenant_id=spec.tenant_id
        )

        safety_status = SAFETY_NOT_RUN
        if self._safety_evaluator is not None:
            safety_status = self._safety_evaluator()

        baseline = await svc.get_baseline(
            tenant_id=spec.tenant_id,
            dataset_sha256=snap["dataset_sha256"],
            evaluator_version=spec.evaluator_version,
            profile=spec.profile,
        )
        comparable = True  # 无 baseline 时只是不比较，不代表不可比
        baseline_scores: dict[str, float] = {}
        paired_candidate: list[float] = []
        paired_baseline: list[float] = []
        if baseline is not None:
            comparable = (
                baseline.get("dataset_sha256") == snap["dataset_sha256"]
                and baseline.get("evaluator_version") == spec.evaluator_version
                and baseline.get("profile") == spec.profile
                and baseline.get("evidence_status") == EVIDENCE_COMPLETE
            )
            candidate_rows = await svc.list_case_scores(
                run_id=spec.run_id, tenant_id=spec.tenant_id
            )
            baseline_rows = await svc.list_case_scores(
                run_id=str(baseline["id"]), tenant_id=spec.tenant_id
            )
            candidate_by_case = {
                row["case_id"]: row["value"]
                for row in candidate_rows
                if row["name"] == "route_accuracy"
            }
            baseline_by_case = {
                row["case_id"]: row["value"]
                for row in baseline_rows
                if row["name"] == "route_accuracy"
            }
            for case_id in sorted(candidate_by_case.keys() & baseline_by_case.keys()):
                paired_candidate.append(candidate_by_case[case_id])
                paired_baseline.append(baseline_by_case[case_id])
            if paired_baseline:
                baseline_scores["route_accuracy"] = sum(paired_baseline) / len(paired_baseline)

        decision = decide(
            policy=policy,
            run_status=execution_status,
            cases=[
                {"case_status": case["case_status"]}
                for case in cases
                if case["case_status"] != "skipped"
            ],
            scores={"route_accuracy": accuracy},
            profile=spec.profile,
            safety_status=safety_status,
            expected_score_keys=expected_score_keys,
            actual_score_keys=actual_score_keys,
            evidence_status=evidence_status,
            comparable=comparable,
            baseline_scores=baseline_scores or None,
            paired_candidate=paired_candidate or None,
            paired_baseline=paired_baseline or None,
        )
        await self._assert_owner()
        await svc.save_gate_result(
            run_id=spec.run_id,
            tenant_id=spec.tenant_id,
            policy_version=policy.version,
            decision=decision.decision,
            result_detail={
                "reasons": decision.reasons,
                "details": decision.details,
                "profile": spec.profile,
                "safety_status": safety_status,
                "evidence_status": evidence_status,
                "fingerprints": fps,
                "score_failures": score_failures,
                "metric_failure": metric_failure,
                "binding_anomalies": binding_anomalies,
                "baseline_run_id": str(baseline["id"]) if baseline else None,
                "comparable": comparable,
                "paired_sample_count": len(paired_candidate),
            },
        )
        await self._assert_owner()
        await svc.update_run_status(
            spec.run_id,
            execution_status,
            tenant_id=spec.tenant_id,
            completed_at=datetime.now(timezone.utc),
        )
        return {
            "evaluation_run_id": spec.run_id,
            "experiment_id": experiment.experiment_id,
            "dataset_sha256": snap["dataset_sha256"],
            "scores": {"route_accuracy": accuracy},
            "linked_langfuse_scores": linked_scores,
            "linked_langfuse_traces": linked_traces,
            "run_status": execution_status,
            "evidence_status": evidence_status,
            "baseline_run_id": str(baseline["id"]) if baseline else None,
            "profile": spec.profile,
            "safety_status": safety_status,
            "fingerprints": fps,
            "skipped_cases": sum(1 for case in cases if case["case_status"] == "skipped"),
            "decision": decision.decision,
        }


def _case_id(item: Mapping[str, Any]) -> str:
    """Langfuse SDK 把整条 dataset item 传给 task，id 在 input 内。"""
    payload = item.get("input") if isinstance(item, Mapping) else None
    if isinstance(payload, Mapping) and "id" in payload:
        return str(payload["id"])
    if isinstance(item, Mapping):
        for key in ("id", "case_id"):
            if key in item:
                return str(item[key])
        metadata = item.get("metadata")
        if isinstance(metadata, Mapping) and "case_id" in metadata:
            return str(metadata["case_id"])
    return "unknown"


def _question(item: Mapping[str, Any]) -> str:
    payload = item.get("input") if isinstance(item, Mapping) else None
    if isinstance(payload, Mapping) and "question" in payload:
        return str(payload["question"])
    if isinstance(item, Mapping) and "question" in item:
        return str(item["question"])
    return ""


def _expected(items: list[Mapping[str, Any]], case_id: str) -> str:
    for item in items:
        if str(item["id"]) == case_id:
            return str(item["expected_capability"])
    return ""
