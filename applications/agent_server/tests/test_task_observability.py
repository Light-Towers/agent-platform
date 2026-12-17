"""任务级可观测性（migration 034）测试：持久化形状、幂等、归属过滤、权限闸门。

覆盖四层：
  1. SQL 形状（FakePool 记录 (sql, params)）：upsert 归属保护、(request_id, seq) 幂等
     冲突子句、evidence 进表门（count>0 且 preview 非空）、读路径 WHERE 三元组。
  2. 内存模式 no-op：pool=None 时写入/读取全部安全跳过（零依赖冒烟不依赖 PG）。
  3. 端点行为：直接调端点函数（同 tests/api/test_eval_router.py 模式），404 不泄露
     存在性、payload 字符串兜底解析。
  4. 权限：observability.view 只进 admin 集；require_feature 守卫对 viewer 403。
  5. /query 集成（cache-hit 旁路，真 app + ASGITransport）：流响应带 X-Trace-Id 头，
     begin/persist/finish 按帧序调用。
"""

import asyncio
import json

import pytest
from agent_core.guardrails.errors import AppError
from agent_runtime.workspace_registry import bind_role_context, reset_role_context
from agent_server.api import task_router as router_module
from agent_server.api.task_observability import (
    begin_task,
    finish_task,
    get_task,
    get_task_events,
    get_task_evidence,
    list_session_tasks,
    persist_frame,
)

# ── FakePool：记录 (sql, params) 的形状断言替身（无 PG）─────────────────────────
# fetchone/fetchall 必须是 **async**——真环境 psycopg3 AsyncCursor 的这两个方法是
# 协程，漏 await 在本地 FakePool 上不会红、在真环境直接 503（2026-12-11 实锤：
# coroutine never awaited → dict() TypeError → 读侧 503）。替身形状必须对齐真相源。


class _Cursor:
    def __init__(self, pool):
        self._pool = pool
        self.rowcount = getattr(pool, "rowcount", 1)

    async def execute(self, sql, params=None):
        self._pool.history.append((" ".join(sql.split()), params))
        return self

    async def fetchone(self):
        return self._pool.fetchone_result

    async def fetchall(self):
        return self._pool.fetchall_result


class _Conn:
    def __init__(self, pool):
        self._cursor = _Cursor(pool)

    async def __aenter__(self):
        return self._cursor

    async def __aexit__(self, *exc):
        return False


class _Pool:
    def __init__(self, *, fetchone_result=(1,), fetchall_result=()):
        self.history = []
        self.fetchone_result = fetchone_result
        self.fetchall_result = fetchall_result

    def connection(self):
        return _Conn(self)


def _sqls(pool):
    return [sql for sql, _params in pool.history]


# ── 1. SQL 形状 ────────────────────────────────────────────────────────────────


async def test_begin_task_upsert_scopes_ownership():
    """task_runs 幂等 upsert：冲突更新必须被归属谓词（tenant+user）约束。"""
    pool = _Pool()
    await begin_task(
        pool, request_id="r1", tenant_id="t1", thread_id="th1",
        session_id="s1", user_id="u1", question="你好世界",
    )
    assert len(pool.history) == 1
    sql, params = pool.history[0]
    assert "INSERT INTO task_runs" in sql
    assert "ON CONFLICT (request_id) DO UPDATE" in sql
    # 归属保护在 UPDATE 的 WHERE 里：跨租户/跨用户的冲突行不得被改写
    assert "WHERE task_runs.tenant_id = EXCLUDED.tenant_id" in sql
    assert "task_runs.user_id = EXCLUDED.user_id" in sql
    assert "RETURNING 1" in sql
    assert params == ("r1", "t1", "th1", "s1", "u1", "你好世界")


async def test_begin_task_truncates_question_preview():
    pool = _Pool()
    await begin_task(
        pool, request_id="r", tenant_id="t", thread_id="th",
        session_id="", user_id="", question="q" * 500,
    )
    assert len(pool.history[0][1][-1]) == 200


async def test_persist_frame_writes_event_with_idempotent_conflict():
    """同一 (request_id, seq) 的重复写入由 ON CONFLICT DO NOTHING 吸收——不产生重复行。"""
    pool = _Pool()
    payload = {"type": "status", "text": "思考中…", "tokens_used": 3}
    await persist_frame(
        pool, request_id="r1", tenant_id="t1", thread_id="th1", seq=0, payload=payload,
    )
    sql, params = pool.history[0]
    assert "INSERT INTO task_events" in sql
    assert "ON CONFLICT (request_id, seq) DO NOTHING" in sql
    assert params == ("r1", "t1", "th1", 0, "status", json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    assert len(_sqls(pool)) == 1  # 非 evidence 帧不写依据表


async def test_persist_frame_evidence_gate_zero_count_or_blank_preview():
    """进表门：count>0 且 preview 非空才入依据表；count=0 / 无 preview 只进事件表。"""
    pool = _Pool()
    await persist_frame(
        pool, request_id="r", tenant_id="t", thread_id="th", seq=0,
        payload={"type": "evidence", "node": "rag", "count": 0, "preview": ""},
    )
    assert len(_sqls(pool)) == 1  # 只有 task_events

    pool2 = _Pool()
    await persist_frame(
        pool2, request_id="r", tenant_id="t", thread_id="th", seq=0,
        payload={"type": "evidence", "node": "rag", "count": 3, "preview": ""},
    )
    assert len(_sqls(pool2)) == 1  # count>0 但无片段：不塞依据列表

    pool3 = _Pool()
    await persist_frame(
        pool3, request_id="r", tenant_id="t", thread_id="th", seq=7,
        payload={"type": "evidence", "node": "rag", "count": 3, "preview": "片段"},
    )
    assert len(_sqls(pool3)) == 2
    ev_sql, ev_params = pool3.history[1]
    assert "INSERT INTO task_evidence" in ev_sql
    assert "ON CONFLICT (request_id, seq) DO NOTHING" in ev_sql
    assert ev_params == ("r", "t", "th", 7, "rag", 3, "片段")


async def test_finish_task_validates_status_and_scopes_ownership():
    pool = _Pool()
    with pytest.raises(ValueError):
        await finish_task(pool, request_id="r", tenant_id="t", user_id="u", status="running")
    await finish_task(
        pool, request_id="r1", tenant_id="t1", user_id="u1",
        status="failed", answer_preview="partial", error="模型超时",
    )
    sql, params = pool.history[0]
    assert sql.startswith("UPDATE task_runs SET status")
    assert "WHERE request_id = %s AND tenant_id = %s AND user_id = %s" in sql
    assert params == ("failed", "partial", "模型超时", "r1", "t1", "u1")


async def test_finish_task_reports_persistence_result():
    assert await finish_task(
        _Pool(), request_id="r", tenant_id="t", user_id="u", status="completed"
    ) is True

    no_row = _Pool()
    no_row.rowcount = 0
    assert await finish_task(
        no_row, request_id="r", tenant_id="t", user_id="u", status="completed"
    ) is False

    class _BrokenPool(_Pool):
        def connection(self):
            raise RuntimeError("db down")

    assert await finish_task(
        _BrokenPool(), request_id="r", tenant_id="t", user_id="u", status="completed"
    ) is False


async def test_finish_task_truncates_error_text():
    pool = _Pool()
    await finish_task(
        pool, request_id="r", tenant_id="t", user_id="u",
        status="rejected", error="e" * 500,
    )
    assert len(pool.history[0][1][2]) == 200


# ── 2. 读路径归属过滤 ──────────────────────────────────────────────────────────


async def test_get_task_filters_by_tenant_and_user():
    # 注入行是 **tuple**（psycopg3 Row 形状）：_row_to_dict 靠 keys zip 转换，
    # 替身形状必须与真相源一致——注入 dict 会掩盖 dict(row) 类 bug（真环境两次实锤）。
    row = (
        "r1", "t1", "th", "s", "u1", "completed", "q", "a", "", None, None, None,
    )
    pool = _Pool(fetchone_result=row)
    got = await get_task(pool, tenant_id="t1", user_id="u1", request_id="r1")
    assert got is not None and got["request_id"] == "r1"
    sql, params = pool.history[0]
    assert "WHERE request_id = %s AND tenant_id = %s AND user_id = %s" in sql
    assert params == ("r1", "t1", "u1")


async def test_get_task_missing_returns_none():
    assert await get_task(_Pool(fetchone_result=None), tenant_id="t", user_id="u",
                          request_id="nope") is None


async def test_get_task_events_parses_string_payload():
    """payload 兜底：落库行若为 JSON 文本（非 psycopg 自动反序列化形状）也能读回。"""
    payload = {"type": "answer", "text": "答案"}
    pool = _Pool(fetchall_result=[(0, "answer", json.dumps(payload), None)])
    events = await get_task_events(pool, tenant_id="t", request_id="r")
    assert events == [{"seq": 0, "event": "answer", "payload": payload, "created_at": None}]


async def test_get_task_evidence_orders_by_seq():
    pool = _Pool(fetchall_result=[
        (2, "rag", 1, "p", None),
        (1, "sql", 2, "q", None),
    ])
    rows = await get_task_evidence(pool, tenant_id="t", request_id="r")
    assert [r["node"] for r in rows] == ["rag", "sql"]
    sql = _sqls(pool)[0]
    assert "ORDER BY seq" in sql


async def test_list_session_tasks_requires_session_anchor():
    pool = _Pool()
    assert await list_session_tasks(pool, tenant_id="t", user_id="u", session_id="") == []
    assert pool.history == []  # 空锚点不下发 SQL


async def test_list_session_tasks_scopes_tenant_session_user():
    pool = _Pool(fetchall_result=[])
    await list_session_tasks(pool, tenant_id="t1", user_id="u1", session_id="s1")
    sql, params = pool.history[0]
    assert "WHERE tenant_id = %s AND session_id = %s AND user_id = %s" in sql
    assert params == ("t1", "s1", "u1", 200)


# ── 3. 内存模式 no-op（零依赖冒烟不依赖 PG）────────────────────────────────────


async def test_memory_mode_pool_none_is_noop():
    results = await asyncio.gather(
        begin_task(None, request_id="r", tenant_id="t", thread_id="th",
                   session_id="", user_id="", question="q"),
        persist_frame(None, request_id="r", tenant_id="t", thread_id="th",
                      seq=0, payload={"type": "status"}),
        finish_task(None, request_id="r", tenant_id="t", user_id="u", status="completed"),
        list_session_tasks(None, tenant_id="t", user_id="u", session_id="s"),
        get_task(None, tenant_id="t", user_id="u", request_id="r"),
        get_task_events(None, tenant_id="t", request_id="r"),
        get_task_evidence(None, tenant_id="t", request_id="r"),
    )
    # None（写侧/单读）或 []（列表读）——不抛即达标
    assert results[0] is None
    assert results[1] is None
    assert results[2] is True  # pool=None 无持久化目标，视为终态完成
    assert results[3] == []
    assert results[4] is None
    assert results[5] == []
    assert results[6] == []


# ── 4. 端点行为（直接调函数，同 test_eval_router.py 模式）───────────────────────


def test_task_routes_are_registered():
    routes = {
        (route.path, tuple(sorted(route.methods or [])))
        for route in router_module.router.routes
    }
    for path, method in (
        ("/tasks", ("GET",)),
        ("/tasks/{task_id}/events", ("GET",)),
        ("/tasks/{task_id}/evidence", ("GET",)),
        ("/tasks/{task_id}/observability", ("GET",)),
    ):
        assert (path, method) in routes, (path, method)


def test_read_routes_keep_auth_and_feature_dependency():
    for route in router_module.router.routes:
        names = {
            getattr(dep.call, "__name__", "")
            for dep in route.dependant.dependencies
            if dep.call is not None
        }
        assert "verify_api_key" in names, route.path
        assert "require_observability_view" in names, route.path


def test_list_tasks_endpoint_empty(monkeypatch):
    monkeypatch.setattr(router_module, "get_pool", lambda: _Pool(fetchall_result=[]))
    result = asyncio.run(router_module.list_tasks(
        session_id="s1", _auth=None, _feature=None,
    ))
    assert result.count == 0 and result.tasks == [] and result.session_id == "s1"


def test_observability_404_when_task_missing(monkeypatch):
    """不存在/跨租户/跨用户统一 404（TASK_NOT_FOUND），不泄露存在性。"""
    monkeypatch.setattr(router_module, "get_pool", lambda: _Pool(fetchone_result=None))
    with pytest.raises(AppError) as exc:
        asyncio.run(router_module.get_task_observability(
            task_id="nope", _auth=None, _feature=None,
        ))
    assert exc.value.status_code == 404
    assert exc.value.code == "TASK_NOT_FOUND"


def test_observability_endpoint_assembles_all_parts(monkeypatch):
    task_row = ("r1", "t1", "th", "s", "u1", "failed", "q", "", "超时", None, None, None)
    events = [(0, "error", {"type": "error", "msg": "超时"}, None)]
    evidence = [(1, "rag", 2, "p", None)]

    pools = iter([
        _Pool(fetchone_result=task_row),
        _Pool(fetchall_result=events),
        _Pool(fetchall_result=evidence),
    ])
    monkeypatch.setattr(router_module, "get_pool", lambda: next(pools))
    result = asyncio.run(router_module.get_task_observability(
        task_id="r1", _auth=None, _feature=None,
    ))
    assert result.task.status == "failed" and result.task.error == "超时"
    assert [e.event for e in result.events] == ["error"]
    assert [ev.node for ev in result.evidence] == ["rag"]


class _BrokenPool:
    """connection() 直接抛的坏池：模拟 DB 不可达。"""

    def connection(self):
        raise ConnectionError("db down")


def test_read_error_propagates_from_service():
    """读侧纪律（fail-closed）：service 层不吞异常伪装成空数据，故障必须冒泡。"""
    with pytest.raises(ConnectionError):
        asyncio.run(get_task(
            _BrokenPool(), tenant_id="t", user_id="u", request_id="r",
        ))
    with pytest.raises(ConnectionError):
        asyncio.run(list_session_tasks(
            _BrokenPool(), tenant_id="t", user_id="u", session_id="s",
        ))
    with pytest.raises(ConnectionError):
        asyncio.run(get_task_events(_BrokenPool(), tenant_id="t", request_id="r"))


def test_read_error_maps_to_503_not_404(monkeypatch):
    """端点层把读故障映射为 503 TASK_OBSERVABILITY_UNAVAILABLE，不伪装成 404/空列表。"""
    monkeypatch.setattr(router_module, "get_pool", lambda: _BrokenPool())
    with pytest.raises(AppError) as exc:
        asyncio.run(router_module.get_task_observability(
            task_id="r1", _auth=None, _feature=None,
        ))
    assert exc.value.status_code == 503
    assert exc.value.code == "TASK_OBSERVABILITY_UNAVAILABLE"

    with pytest.raises(AppError) as exc2:
        asyncio.run(router_module.list_tasks(session_id="s1", _auth=None, _feature=None))
    assert exc2.value.status_code == 503


async def test_persist_frame_strips_done_answer():
    """答案正文不进观测表：done 帧 answer 剔除后才落库（重复存储 + 无 retention 的膨胀点）。

    回放重建不受影响：回放视图只渲染过程面板（EvidenceList/Timeline），回答正文由
    消息流 /history 展示；task_runs.answer_preview 已截断留档。
    """
    pool = _Pool()
    await persist_frame(
        pool, request_id="r", tenant_id="t", thread_id="th", seq=5,
        payload={"type": "done", "thread_id": "th", "answer": "完整答案全文…", "tokens_used": 9},
    )
    sql, params = pool.history[0]
    assert "INSERT INTO task_events" in sql
    stored = json.loads(params[5])
    assert "answer" not in stored
    assert stored["thread_id"] == "th" and stored["tokens_used"] == 9


# ── 5. 权限闸门（服务端硬闸，不依赖前端显隐）────────────────────────────────────


def test_observability_feature_is_admin_only():
    from agent_runtime.authorization import has_feature

    assert has_feature("admin", "observability.view") is True
    assert has_feature("editor", "observability.view") is False
    assert has_feature("viewer", "observability.view") is False
    assert has_feature(None, "observability.view") is False  # 无断言 → 最小权限


def test_require_feature_guard_403_for_non_admin():
    from agent_server.api.auth import require_feature

    guard = require_feature("observability.view")
    token = bind_role_context("viewer")
    try:
        with pytest.raises(AppError) as exc:
            guard()
        assert exc.value.status_code == 403
        assert exc.value.details == {"feature": "observability.view"}
    finally:
        reset_role_context(token)

    token = bind_role_context("admin")
    try:
        guard()  # admin 放行：不抛
    finally:
        reset_role_context(token)


# ── 6. /query 集成（cache-hit 旁路：X-Trace-Id 头 + 帧序持久化）──────────────────


class _Decision:
    def __init__(self, status="admitted", decision_type=None, reason=None):
        self.status = status
        self.decision_type = decision_type
        self.reason = reason
        self.queue_position = 0


class _MockCoordinator:
    async def acquire(self, thread_id, request_id):
        return _Decision(decision_type="admit")

    async def release(self, thread_id, request_id):
        return None


class _MockAdmission:
    async def enqueue(self, *args, **kwargs):
        return _Decision(status="admitted")

    async def mark_completed(self, request_id):
        return None


class _FakeCache:
    enabled = True

    async def get(self, **_kwargs):
        from agent_core.cache import CacheHit

        return CacheHit(value={"answer": "cached-text"}, layer="l1")

    async def set(self, **_kwargs):
        return None


def _make_settings():
    from agent_server.config import Settings

    s = Settings()
    s.coordination_enabled = True
    s.admission_enabled = True
    s.database_url = "postgresql://fake/fake"
    return s


async def test_query_cache_hit_persists_frames_and_sets_trace_header(monkeypatch):
    """cache-hit 旁路也是一次任务：X-Trace-Id 头在场；begin/persist/finish 按帧序调用。"""
    from agent_server.main import app as _app

    settings = _make_settings()
    monkeypatch.setattr("agent_server.api.query_router.get_settings", lambda: settings)
    monkeypatch.setattr("agent_server.api.query_router.get_cache", lambda _name: _FakeCache())
    monkeypatch.setattr("agent_server.api.query_router.get_pool", lambda: None)

    app = _app
    app.state.coordinator = _MockCoordinator()
    app.state.admission_controller = _MockAdmission()
    # 共享 _app 的 state 会被先跑的测试装配（真 graph/planner 会把本用例引向真实回答
    # 路径）——本件只测 cache-hit 早退，四件全部显式置 None 与 test_query_lifecycle
    # 的"手动注入 mock state"前提对齐，测试间状态污染在装配处消除而非碰运气。
    app.state.graph = None
    app.state.planner = None
    app.state.planner_runtime = None
    app.state.otel_tracer = None

    calls: dict[str, list] = {"begin": [], "frames": [], "finish": []}

    async def spy_begin(pool=None, **kwargs):
        calls["begin"].append(kwargs)

    async def spy_persist(pool=None, **kwargs):
        calls["frames"].append((kwargs["seq"], kwargs["payload"].get("type")))

    async def spy_finish(pool=None, **kwargs):
        calls["finish"].append(kwargs)
        return True

    from agent_server.api import query_router as qr

    monkeypatch.setattr(qr._task_obs, "begin_task", spy_begin)
    monkeypatch.setattr(qr._task_obs, "persist_frame", spy_persist)
    monkeypatch.setattr(qr._task_obs, "finish_task", spy_finish)

    import httpx

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream("POST", "/query", json={"query": "hi"}) as resp:
            assert resp.status_code == 200
            # 任务标识经响应头下发（前端 F14 已具备读取能力；此前 200 流恒无此头）
            trace_id = resp.headers.get("x-trace-id")
            assert isinstance(trace_id, str) and trace_id != ""
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk

    assert b"cache_hit" in body and b"cached-text" in body
    assert len(calls["begin"]) == 1
    # 帧序持久化：seq 单调递增，cache_hit → done
    assert calls["frames"] == [(0, "cache_hit"), (1, "done")]
    assert len(calls["finish"]) == 1
    assert calls["finish"][0]["status"] == "completed"
    assert calls["finish"][0]["answer_preview"] == "cached-text"

    for attr in ("coordinator", "admission_controller", "graph", "planner", "planner_runtime", "otel_tracer"):
        if hasattr(app.state, attr):
            delattr(app.state, attr)


async def test_query_cache_hit_survives_attachment_metadata_failure(monkeypatch):
    """附件元数据查询故障不得把缓存答案变成失败流。"""
    from agent_server.main import app as _app

    settings = _make_settings()
    monkeypatch.setattr("agent_server.api.query_router.get_settings", lambda: settings)
    monkeypatch.setattr("agent_server.api.query_router.get_cache", lambda _name: _FakeCache())
    monkeypatch.setattr("agent_server.api.query_router.get_pool", lambda: None)

    app = _app
    app.state.coordinator = _MockCoordinator()
    app.state.admission_controller = _MockAdmission()
    app.state.graph = None
    app.state.planner = None
    app.state.planner_runtime = None
    app.state.otel_tracer = None

    finishes: list[dict] = []

    async def spy_begin(pool=None, **kwargs):
        return None

    async def spy_persist(pool=None, **kwargs):
        return None

    async def spy_finish(pool=None, **kwargs):
        finishes.append(kwargs)
        return True

    from agent_server.api import query_router as qr

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("metadata db down")

    monkeypatch.setattr(qr, "_validated_attachment_metadata", _boom)
    monkeypatch.setattr(qr._task_obs, "begin_task", spy_begin)
    monkeypatch.setattr(qr._task_obs, "persist_frame", spy_persist)
    monkeypatch.setattr(qr._task_obs, "finish_task", spy_finish)

    import httpx

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream(
            "POST",
            "/query",
            json={"query": "hi", "context": {"files": ["chat-files/t/s/a.txt"]}},
        ) as resp:
            assert resp.status_code == 200
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk

    assert b"cache_hit" in body and b"cached-text" in body
    assert b'"type": "done"' in body or b'"type":"done"' in body
    assert finishes[-1]["status"] == "completed"

    for attr in ("coordinator", "admission_controller", "graph", "planner", "planner_runtime", "otel_tracer"):
        if hasattr(app.state, attr):
            delattr(app.state, attr)


async def test_query_error_stream_marks_task_failed(monkeypatch):
    """graph 异常路径：error 帧后任务落 failed（error=脱敏文本），done 不再覆盖终态。"""
    from agent_server.main import app as _app

    settings = _make_settings()
    monkeypatch.setattr("agent_server.api.query_router.get_settings", lambda: settings)
    monkeypatch.setattr("agent_server.api.query_router.get_cache", lambda _name: _FakeCache())
    monkeypatch.setattr("agent_server.api.query_router.get_pool", lambda: None)

    app = _app
    app.state.coordinator = _MockCoordinator()
    app.state.admission_controller = _MockAdmission()
    # 与上一个用例同一前提：planner/planner_runtime 显式置 None——本用例需要的是
    # 「graph 未装配 ⇒ AttributeError ⇒ error 帧」这条失败路径，若先跑的测试把真
    # planner 留在了共享 state 上，本用例会静默变成一次成功回答（error 帧消失）。
    app.state.graph = None
    app.state.planner = None
    app.state.planner_runtime = None
    app.state.otel_tracer = None
    # cache miss（enabled=False → 跳过缓存块，走主路径 graph=None → 异常）
    monkeypatch.setattr(
        "agent_server.api.query_router.get_cache",
        lambda _name: type("_NoCache", (), {"enabled": False})(),
    )

    finishes: list[dict] = []

    async def spy_begin(pool=None, **kwargs):
        return None

    async def spy_persist(pool=None, **kwargs):
        return None

    async def spy_finish(pool=None, **kwargs):
        finishes.append(kwargs)
        return True

    from agent_server.api import query_router as qr

    monkeypatch.setattr(qr._task_obs, "begin_task", spy_begin)
    monkeypatch.setattr(qr._task_obs, "persist_frame", spy_persist)
    monkeypatch.setattr(qr._task_obs, "finish_task", spy_finish)

    import httpx

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        async with client.stream("POST", "/query", json={"query": "hi"}) as resp:
            assert resp.status_code == 200
            body = b""
            async for chunk in resp.aiter_bytes():
                body += chunk

    assert b'"type": "error"' in body or b'"type":"error"' in body
    assert len(finishes) == 1  # error 帧后 finish(failed)；随后 done 帧不再覆盖
    assert finishes[0]["status"] == "failed"
    assert finishes[0]["error"] != ""  # 脱敏文本在场（非空即未静默）

    for attr in ("coordinator", "admission_controller", "graph", "planner", "planner_runtime", "otel_tracer"):
        if hasattr(app.state, attr):
            delattr(app.state, attr)
