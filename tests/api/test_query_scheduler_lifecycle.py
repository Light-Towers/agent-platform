"""Query Scheduler / Admission 生命周期状态机回归。"""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace

import httpx
import pytest
from agent_runtime.execution_scheduler import QueueFull
from agent_runtime.planner.protocol import StreamEvent
from agent_server.api import query_router
from PIL import Image


def _inline_png_uri() -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), color=(1, 2, 3)).save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


class _Decision:
    def __init__(self, status="admitted", decision_type=None, reason=None, queue_position=0):
        self.status = status
        self.decision_type = decision_type
        self.reason = reason
        self.queue_position = queue_position


class _Scheduler:
    def __init__(self, *, submit_exc=None, try_start=None, start_fails=False):
        self.submit_exc = submit_exc
        self.try_start_result = try_start
        self.start_fails = start_fails
        self.submitted = []
        self.cancelled = []
        self.completed = []
        self.started = []

    async def submit(self, req):
        if self.submit_exc is not None:
            raise self.submit_exc
        self.submitted.append(req)

    async def cancel(self, rid):
        self.cancelled.append(rid)
        return True

    async def complete(self, rid, status):
        self.completed.append((rid, status))

    async def finalize(self, rid, status):
        if self.start_fails or rid not in self.started:
            await self.cancel(rid)
            return
        await self.complete(rid, status)

    async def try_start(self, rid):
        self.started.append(rid)
        if self.start_fails:
            return None
        return self.try_start_result if self.try_start_result is not None else SimpleNamespace(execution_id=rid)


class _Admission:
    def __init__(self, *, enqueue_decision=None, wait_decision=None, wait_exc=None):
        self.enqueue_decision = enqueue_decision or _Decision()
        self.wait_decision = wait_decision
        self.wait_exc = wait_exc
        self.completed = []
        self.waited = []

    async def enqueue(self, *args, **kwargs):
        return self.enqueue_decision

    async def mark_completed(self, rid):
        self.completed.append(rid)

    async def wait_for_admit(self, rid):
        self.waited.append(rid)
        if self.wait_exc is not None:
            raise self.wait_exc
        return self.wait_decision or _Decision()


class _Coordinator:
    def __init__(self):
        self.released = []
        self.cancelled = []

    async def acquire(self, thread_id, rid):
        return _Decision(decision_type="admit")

    async def release(self, thread_id, rid):
        self.released.append(rid)

    async def cancel(self, thread_id, rid):
        self.cancelled.append(rid)


class _StatusStore:
    def __init__(self):
        self.saved = []

    async def save(self, record):
        self.saved.append(record.status)


class _Cost:
    async def check(self, *_args, **_kwargs):
        return None

    async def record(self, *_args, **_kwargs):
        return None


def _settings(monkeypatch):
    from agent_server.config import Settings

    s = Settings()
    s.coordination_enabled = True
    s.admission_enabled = True
    s.database_url = "postgresql://fake/fake"
    monkeypatch.setattr("agent_server.api.query_router.get_settings", lambda: s)
    monkeypatch.setattr(
        "agent_server.api.query_router.get_cache",
        lambda _scope: SimpleNamespace(enabled=False, get=None, set=None),
    )
    return s


def _install(app, *, scheduler=None, admission=None, coordinator=None, status_store=None):
    app.state.graph = None
    app.state.planner = None
    app.state.planner_runtime = None
    app.state.checkpointer = None
    app.state.otel_tracer = None
    app.state.scheduler = scheduler
    app.state.admission_controller = admission
    app.state.coordinator = coordinator if coordinator is not None else _Coordinator()
    app.state.status_store = status_store
    app.state.cost_governance = _Cost()


async def _post(app, *, query="hi", context=None):
    transport = httpx.ASGITransport(app=app)
    payload = {"query": query}
    if context is not None:
        payload["context"] = context
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream("POST", "/query", json=payload) as resp:
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk
            return resp, body


@pytest.mark.asyncio
async def test_queue_full_is_not_silently_bypassed(monkeypatch):
    from agent_server.main import app

    _settings(monkeypatch)
    scheduler = _Scheduler(submit_exc=QueueFull("full"))
    admission = _Admission()
    _install(app, scheduler=scheduler, admission=admission)

    resp, body = await _post(app)
    assert resp.status_code == 503
    assert b"SCHEDULER_QUEUE_FULL" in body
    assert admission.completed, "QueueFull 后 admission 容量必须释放"


@pytest.mark.asyncio
async def test_budget_rejection_never_enqueues_scheduler(monkeypatch):
    from agent_runtime.cost_governance import BudgetDimension, BudgetExceeded, BudgetUsage
    from agent_server.main import app

    _settings(monkeypatch)

    class _Budget(_Cost):
        async def check(self, *_args, **_kwargs):
            usage = BudgetUsage(
                tenant_id="t", dimension=BudgetDimension.REQUESTS,
                used=2, limit=1, window_seconds=3600,
            )
            raise BudgetExceeded(usage)

    scheduler = _Scheduler()
    _install(app, scheduler=scheduler, admission=_Admission())
    app.state.cost_governance = _Budget()

    resp, body = await _post(app)
    assert resp.status_code == 429
    assert b"BUDGET_EXCEEDED" in body
    assert scheduler.submitted == [], "预算拒绝不应留下 scheduler 队列记录"


@pytest.mark.asyncio
async def test_try_start_failure_releases_admission_and_coordinator(monkeypatch):
    from agent_server.main import app

    _settings(monkeypatch)
    scheduler = _Scheduler(start_fails=True)
    admission = _Admission()
    coordinator = _Coordinator()
    status = _StatusStore()
    _install(app, scheduler=scheduler, admission=admission, coordinator=coordinator, status_store=status)

    resp, body = await _post(app)
    assert resp.status_code == 200
    assert b"SCHEDULER_SLOTS_EXHAUSTED" in body
    assert admission.completed
    assert coordinator.released or coordinator.cancelled
    assert scheduler.cancelled
    assert status.saved[-1].value == "failed"


@pytest.mark.asyncio
async def test_admission_wait_rejection_releases_scheduler(monkeypatch):
    from agent_server.main import app

    _settings(monkeypatch)
    scheduler = _Scheduler()
    admission = _Admission(
        enqueue_decision=_Decision(status="queued", queue_position=1),
        wait_decision=_Decision(status="rejected", reason="RATE_LIMITED"),
    )
    coordinator = _Coordinator()
    status = _StatusStore()
    _install(app, scheduler=scheduler, admission=admission, coordinator=coordinator, status_store=status)

    resp, body = await _post(app)
    assert resp.status_code == 200
    assert b"RATE_LIMITED" in body
    assert scheduler.cancelled
    assert scheduler.started == [], "admission 未通过时不得认领 scheduler 执行槽位"
    assert status.saved[-1].value == "cancelled"


def test_scheduler_slot_claimed_after_admission_wait_in_source():
    root = query_router.__file__
    with open(root, encoding="utf-8") as fh:
        source = fh.read()
    wait_at = source.index("decision = await admission_controller.wait_for_admit")
    start_at = source.index("await scheduler.try_start(request_id)")
    assert start_at > wait_at, "scheduler 认领必须在 admission 等待之后"


@pytest.mark.asyncio
async def test_inline_image_reaches_planner_context(monkeypatch):
    from agent_server.main import app

    settings = _settings(monkeypatch)
    settings.intent_enabled = False
    settings.rewrite_enabled = False
    settings.image_qa_force_deterministic = False

    captured: dict = {}

    class _Planner:
        async def plan(self, ctx):
            captured["images"] = list(ctx.images)
            return SimpleNamespace()

        async def execute(self, _plan, _runtime):
            yield StreamEvent(type="answer", payload={"text": "看到了"})
            yield StreamEvent(type="done", payload={"tokens_used": 1})

    _install(app)
    app.state.planner = _Planner()
    app.state.planner_runtime = SimpleNamespace(llm=object())

    resp, body = await _post(app, context={"images": [_inline_png_uri()]})
    assert resp.status_code == 200
    assert len(captured.get("images") or []) == 1
    assert (captured["images"][0] or "").startswith("data:image/png;base64,")
    assert b"IMAGE_DECODE_FAILED" not in body

    app.state.planner = None
    app.state.planner_runtime = None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "intent_enabled,rewrite_enabled,intent_calls,rewrite_calls",
    [
        (True, True, 1, 1),
        (True, False, 1, 0),
        (False, True, 0, 1),
        (False, False, 0, 0),
    ],
)
async def test_intent_rewrite_independent_switches(
    monkeypatch, intent_enabled, rewrite_enabled, intent_calls, rewrite_calls
):
    calls = {"intent": 0, "rewrite": 0}

    class _Primary:
        value = "qa"

    class _Intent:
        embedding_real = True
        primary = _Primary()

    class _Rewrite:
        rewritten_query = "rewritten"

    async def _classify(_query, *, model=None):
        assert model is not None
        calls["intent"] += 1
        return _Intent()

    async def _rewrite(_query, _messages, model):
        assert model is not None
        calls["rewrite"] += 1
        return _Rewrite()

    settings = SimpleNamespace(
        intent_enabled=intent_enabled,
        rewrite_enabled=rewrite_enabled,
    )
    intent, rewritten, _ = await query_router.compute_intent_rewrite(
        raw_query="q",
        settings=settings,
        planner_runtime=SimpleNamespace(llm=object()),
        request_usage={"pre": 0, "main": 0},
        checkpointer=None,
        thread_id="t",
        classify_intent_fn=_classify,
        rewrite_fn=_rewrite,
    )
    assert calls["intent"] == intent_calls
    assert calls["rewrite"] == rewrite_calls
    assert bool(intent) is bool(intent_calls)
    assert bool(rewritten) is bool(rewrite_calls)
