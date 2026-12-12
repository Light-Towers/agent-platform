"""API 层 Pydantic 契约（类型安全，防幻觉式字段拼写）。

app 的查询/健康契约统一接入联邦网关的 shared_schemas，成为唯一事实来源：
- QueryRequest / HealthResponse 直接复用 shared_schemas，入站字段使用网关
  标准名（query / session_id）。旧字段名（question / thread_id）的双写兼容
  已于 2026-08-16 移除（U-1 收敛）。
- 运行时契约（AdmissionDecision / CoordinationDecision / RevertResult /
  McpServerConfig / McpToolResult）已随实现全部迁入 agent-runtime（Plan-F
  Phase 0），此处 re-export 保持 `from app.schemas import X` 兼容。
- 其余 app 内部专用类型（HistoryItem 等会话层契约）仍本文件定义，
  不属于跨服务联邦契约。
"""

from datetime import datetime
from typing import Any, Literal

from agent_runtime.schemas import (
    AdmissionDecision as AdmissionDecision,
)
from agent_runtime.schemas import (
    CoordinationDecision as CoordinationDecision,
)
from agent_runtime.schemas import (
    McpServerConfig as McpServerConfig,
)
from agent_runtime.schemas import (
    McpToolResult as McpToolResult,
)
from agent_runtime.schemas import (
    RevertResult as RevertResult,
)
from pydantic import BaseModel, ConfigDict, Field
from shared_schemas import (
    CacheStatsReport as CacheStatsReport,
)
from shared_schemas import (
    HealthResponse as BaseHealthResponse,
)
from shared_schemas import (
    Priority,
)
from shared_schemas import (
    QueryRequest as BaseQueryRequest,
)

# 重新导出联邦类型，供 app 内部（routes.py 等）从 app.schemas 统一引用
__all__ = [
    "AdmissionDecision",
    "Capability",
    "CoordinationDecision",
    "McpServerConfig",
    "McpToolResult",
    "RevertResult",
    "HealthResponse",
    "Priority",
    "QueryRequest",
    "HistoryItem",
    "HistoryResponse",
]

Capability = Literal["search", "rag", "sql", "direct", "mcp", "code_execution"]


class QueryRequest(BaseQueryRequest):
    """联邦统一查询请求 + app 向后兼容别名。

    入站 JSON 同时接受网关标准名（query/session_id）与旧客户端名
    （question/thread_id）；内部统一以标准名（query/session_id）存储，
    routes.py 使用标准名访问。user_id/priority 沿用基类可选字段，
    app 仅覆盖默认值（user_id 默认 "default"、priority 默认 "normal"）。
    """

    model_config = ConfigDict(populate_by_name=True)

    # 覆盖基类字段，统一使用网关标准名 query（U-1 已收敛：旧字段名 question/
    # thread_id 的入站双写兼容于 2026-08-16 彻底移除，存量客户端须改用 query/
    # session_id）。内部 graph state 字段仍名为 question，与入站契约无关。
    query: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="用户查询文本（网关标准名 query）",
    )
    session_id: str | None = Field(
        default=None,
        description="会话 ID（网关标准名 session_id）",
    )
    # 工作空间隔离键（优化 G）：跨会话记忆与 RAG 文档按 workspace 隔离；
    # 未传时记为 default（全局共享空间）。user_id 仅作辅助归属维度，不参与隔离。
    workspace_id: str = Field(default="default")
    # 知识库归属键（plan-knowledge-base-model）：文档检索按 knowledge_id 收窄范围；
    # 空 = 全部知识库（对话区"知识范围"选择器的默认态）。
    knowledge_id: str = Field(default="", max_length=256)
    # app 业务默认值：未传 user_id 时记为 default（基类为 None）
    user_id: str = Field(default="default")
    priority: Priority = Field(default="normal")


class ImportResponse(BaseModel):
    doc_id: str
    source: str
    chunks: int


class SqlTrainRequest(BaseModel):
    ddl: str | None = None
    documentation: str | None = None
    question: str | None = None
    sql: str | None = None
    # 归属维（ADR-0006）：训练语料落到哪个 workspace；租户边界由服务端上下文
    # 解析，不在请求体开放（旧实现缺省落 '' 空串桶，已收敛到 default）。
    workspace_id: str = Field(default="default", max_length=128)


class SqlTrainResponse(BaseModel):
    ddl_stored: bool = False
    doc_stored: bool = False
    example_stored: bool = False
    # A 方案 Stage ③：摄入改走 nl2sql /api/meta/ingest，明细（计数 + 三类
    # 记账：坏 DDL/未命中文档/空 question）随响应回传——flag 只答"喂了没"，
    # "喂进去多少、跳过了什么"看 report。历史调用方只读 flag，行为不变。
    report: dict | None = None


class KbStatusRequest(BaseModel):
    """知识条目生命周期状态变更入参（批 2a；PATCH /kb/{knowledge_id}/status）。

    - status 值域收在提审/发布两档：kb.publish 的界面语义（D8「提审→发布」），
      其它迁移（EXPIRED/REVOKED/SUPERSEDED）不进本轮界面；非法迁移由 KS 侧
      VALID_TRANSITIONS 校验兜底 400。
    - 三字段仅在目标 PUBLISHED 时被 KS 前置校验用（缺 authority/effective_from/
      effective_to 不得发布）；空串 = 沿用上传登记值。
    """

    status: Literal["REVIEWING", "PUBLISHED"]
    authority: str = Field(default="", max_length=256)
    effective_from: str = Field(default="", max_length=32)
    effective_to: str = Field(default="", max_length=32)


class HealthResponse(BaseHealthResponse):
    """联邦统一健康检查响应 + app 能力标志。

    复用 shared_schemas.HealthResponse（status: HealthStatus enum / version /
    dependencies），app 独有能力标志（coordination/admission/revert/...）已在
    共享契约中以可选字段提供，此处仅做显式再导出以保持对外形态一致。

    新增字段一律**带默认值的可选项、只加不改形状**，且只加在本 app 的子类上：
    共享基类被另外三个服务直接返回，把 agent_server 独有的部件加到基类上，等于让
    它们报出一堆默认 false 的误导性字段（它们根本没有这些部件）。

    三个字段刻意只报布尔/模式名而不回显任何值——/health 是免鉴权的探针路径
    （见 agent_core.guardrails.auth.DEFAULT_EXEMPT_PATHS）：
    - auth_enabled：仅 bool(settings.api_key)，不含密钥；
    - identity_mode：仅 jwt/single/insecure 三态名；
    - nl2sql：仅问数服务是否已注册，不回显 NL2SQL_SERVICE_URL（2026-10-28 补）。
    """

    # V3 执行平台装配态：由 main.py lifespan 按开关条件写入，None 即"未装配"。
    scheduler: bool = Field(False, description="ExecutionScheduler 是否已装配（SCHEDULER_ENABLED）")
    control_plane: bool = Field(False, description="ControlPlane 是否已装配（随 scheduler 一同）")
    cost_governance: bool = Field(False, description="CostGovernance 是否已装配")
    forensic: bool = Field(False, description="轨迹/取证存储（trajectory_store）是否已装配")
    git_rev: str = Field(default="", description="部署镜像对应的完整 git 提交（构建注入，非 /health 静态版本）")
    # 语义检索真值灯：backend 为实际类型名，real=False 即"退化成按字面比对"（MockEmbedder）。
    # 覆盖面必须写清：本灯描述的是 RAG/记忆检索这条 resolve_provider() 路径；
    # 意图路由（agent_core.intent.classifier）自己 `LocalEmbedder()` 直连，既不看
    # EMBEDDING_MODE 也不受 EMBEDDING_REQUIRE_REAL 约束，失败静默降级关键词规则 ⇒ 不在本灯覆盖内。
    embedding_backend: str | None = Field(
        None,
        description="启动期预热得到的 embedder 实际类型名（LocalEmbedder/RemoteEmbedder/MockEmbedder/unknown）；"
                    "仅描述 RAG/记忆检索路径，不含意图路由的本地模型路径",
    )
    embedding_real: bool = Field(False, description="RAG/记忆检索是否真在算语义（False=MockEmbedder 字面比对）")
    planner: str | None = Field(None, description="当前执行路径（默认 deterministic）")
    guard_enabled: bool = Field(False, description="输入护栏（PII/injection）是否打开")
    # 问数面（ADR-0011 选项 A）：本服务不连业务库，这一位只说 nl2sql capability 是否因
    # NL2SQL_SERVICE_URL 非空而注册（意愿位，不是探活）。“问数能不能答”看 nl2sql-service 的 /ready。
    nl2sql: bool = Field(False, description="问数子代理是否已注册（NL2SQL_SERVICE_URL 非空；不证明服务可用）")
    # Langfuse 观测面（方案 plan-langfuse-wiring §2.2）：两盏灯必须分开报，合成一盏就退回
    # "配置项非空 = 可用"那个已被证伪的读法（llm 位在账号 403 时照样 true）。
    langfuse_enabled: bool = Field(
        False, description="LANGFUSE_PUBLIC_KEY/SECRET_KEY/HOST 三者是否都非空（配置意愿，**不是能力位**）"
    )
    langfuse_ready: bool = Field(
        False, description="启动期 LLM 回调是否真装配成功（false 且 enabled=true ⇒ 配了但没接上，多为镜像未装客户端包）"
    )
    langfuse_ui_url: str | None = Field(
        None, description="Langfuse UI 地址（浏览器可达时供评估 Trace 跳转；不暴露密钥）"
    )
    # 语义缓存（ADR-0013 C）：backend 是实际后端名（valkey/disabled），ready 是运行态真值。
    # degraded_reason 已脱敏（不含 VALKEY_URL）；三者分开报，避免把"关了"与"坏了"合成一盏灯。
    cache_backend: str | None = Field(None, description="语义缓存实际后端：valkey / disabled")
    cache_ready: bool = Field(False, description="缓存后端当前是否可用（backend=valkey 且 false ⇒ 降级运行）")
    cache_degraded_reason: str | None = Field(
        None, description="缓存降级原因（已脱敏，不含连接串口令）；ready=true 时为 null"
    )
    # 命中率与分账计数（ADR-0013 Stage 4 判据「命中率/延迟可在指标或 health 读到」的下半段）。
    # 刻意用固定形状模型而不是裸 dict：裸 dict 会让"这个计数没发生"与"这个计数没上报"同形。
    # 取数是纯内存读（get_stats() 不打 Valkey），不违反探针路径的有界红线。
    cache_stats: CacheStatsReport | None = Field(
        None, description="语义缓存命中率与分项计数（total=0 时 hit_rate=0.0，键集合恒定）"
    )
    auth_enabled: bool = Field(False, description="是否启用入站鉴权（只接受登录令牌，不回显密钥）")
    identity_mode: str | None = Field(
        None, description="租户身份模式：jwt / single / insecure（与启动守卫同一判定）"
    )


class RevertRequest(BaseModel):
    session_id: str = Field(min_length=1)
    checkpoint_id: str = Field(min_length=1)


class RevertResponse(BaseModel):
    session_id: str
    checkpoint_id: str
    context_summary: str
    reverted_at: str


class HistoryAttachment(BaseModel):
    """用户随消息附带的附件元数据（图片/文件），供历史气泡回显。"""

    kind: str  # 'image' | 'file'
    ref: str   # 不透明引用，走 /chat/upload-image 或 /chat/upload-file 产生；读取服务端断言租户
    name: str = ""
    mime: str = ""


# 优化 I：精确回忆——按 thread_id 回溯历史对话原文
class HistoryItem(BaseModel):
    index: int
    role: str  # user / assistant / tool / system
    content: str
    id: str | None = None
    created_at: str | None = None
    attachments: list[HistoryAttachment] = []


class HistoryResponse(BaseModel):
    thread_id: str
    count: int
    items: list[HistoryItem]


# 多会话目录契约（服务端签发 session_id + 归属断言；见 api/sessions_service.py）
class SessionCreateRequest(BaseModel):
    title: str = Field(default="", max_length=200)
    workspace_id: str = Field(default="default", max_length=200)


class EvaluationCreateRequest(BaseModel):
    """发起一次评估：数据集与策略固定为 git 内默认文件，不接受客户端路径。"""

    run_id: str | None = Field(default=None, max_length=64)
    git_commit: str = Field(default="", max_length=64)
    config_fingerprint: str = Field(default="", max_length=128)
    profile: str = Field(default="router_quality_profile", max_length=64)
    dataset_version: str = Field(default="golden.v1", max_length=32)
    timeout_minutes: int = Field(default=30, ge=1, le=240)


class ReleaseGateCreateRequest(BaseModel):
    """基于已有 P0/P1 证据创建发布准入；不执行部署。"""

    release_id: str = Field(min_length=1, max_length=128)
    candidate_run_id: str = Field(min_length=1, max_length=128)
    baseline_run_id: str = Field(default="", max_length=128)
    compare_result_id: str = Field(default="", max_length=128)
    profile: str = Field(default="router_quality_profile", max_length=64)
    environment: str = Field(default="staging", max_length=32)
    deployment_id: str = Field(default="", max_length=128)
    deployment_timestamp: datetime | None = None
    service_config_version: str = Field(default="", max_length=128)


class ReleaseApprovalRequest(BaseModel):
    """审批人从服务端身份上下文获取，请求体只提供理由。"""

    reason: str = Field(default="", max_length=512)


class EvaluationCompareRequest(BaseModel):
    baseline: str = Field(min_length=1, max_length=128)
    candidate: str = Field(min_length=1, max_length=128)


class ReleaseCreateRequest(BaseModel):
    release_id: str = Field(min_length=1, max_length=128)
    environment: str = Field(min_length=1, max_length=32)
    gate_id: str = Field(min_length=1, max_length=128)
    git_rev: str = Field(default="", max_length=128)
    image_digest: str = Field(default="", max_length=256)
    config_version: str = Field(default="", max_length=128)
    source: str = Field(default="manual", max_length=32)


class ReleaseActionRequest(BaseModel):
    reason: str = Field(default="", max_length=512)


class ReleaseDeploymentResultRequest(BaseModel):
    deployment_id: str = Field(min_length=1, max_length=128)
    success: bool
    detail: dict[str, Any] = Field(default_factory=dict)


class ScorecardBuildRequest(BaseModel):
    scope_key: str = Field(min_length=1, max_length=128)
    environment: str = Field(default="staging", max_length=32)
    profile: str = Field(default="router_quality_profile", max_length=64)
    window_start: datetime
    window_end: datetime
    deployment_id: str = Field(default="", max_length=128)
    image_digest: str = Field(default="", max_length=256)
    service_config_version: str = Field(default="", max_length=128)
    metric_version: str = Field(default="v1", max_length=32)


class SessionInfo(BaseModel):
    session_id: str
    title: str
    title_source: str = "default"
    workspace_id: str
    created_at: str | None = None
    last_active_at: str | None = None


class SessionUpdateTitleRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class SessionListResponse(BaseModel):
    sessions: list[SessionInfo]
    count: int


class SessionDeleteResponse(BaseModel):
    session_id: str
    deleted: bool = True


