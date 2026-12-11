"""HTTP 端点聚合：/health、/query(SSE)、/import、/kb/*、/sql/train、/session/revert、/history、/api/executions、/auth/*。

D6: 按业务域拆分为子模块，本文件为聚合入口（main.py 仍 `from agent_server.api.routes import router`）。
"""

from fastapi import APIRouter

from agent_server.api.auth_router import router as auth_router
from agent_server.api.callback import router as callback_router
from agent_server.api.chat_router import router as chat_router
from agent_server.api.console_router import router as console_router
from agent_server.api.control import router as control_router
from agent_server.api.datasources_router import router as datasources_router
from agent_server.api.evaluation_router import router as evaluation_router
from agent_server.api.health_router import router as health_router
from agent_server.api.human_task import router as human_task_router
from agent_server.api.image_router import router as image_router
from agent_server.api.import_router import router as import_router
from agent_server.api.kb_router import router as kb_router
from agent_server.api.query_router import router as query_router
from agent_server.api.release_gate_router import router as release_gate_router
from agent_server.api.release_router import router as release_router
from agent_server.api.session_router import router as session_router
from agent_server.api.sessions_router import router as sessions_router
from agent_server.api.sql_router import router as sql_router
from agent_server.api.task_router import router as task_router

router = APIRouter()
router.include_router(health_router)
router.include_router(auth_router)
router.include_router(chat_router)
router.include_router(query_router)
router.include_router(task_router)
router.include_router(import_router)
router.include_router(kb_router)
router.include_router(datasources_router)
router.include_router(evaluation_router)
router.include_router(release_gate_router)
router.include_router(release_router)
router.include_router(sql_router)
router.include_router(session_router)
router.include_router(sessions_router)
router.include_router(control_router)
router.include_router(callback_router)
router.include_router(human_task_router)
router.include_router(image_router)
router.include_router(console_router)
