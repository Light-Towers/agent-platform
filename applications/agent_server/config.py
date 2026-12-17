"""集中配置：全部来自环境变量 / .env，pydantic-settings 校验。"""

from functools import lru_cache

from pydantic_settings import SettingsConfigDict
from shared_schemas.settings import BaseLLMSettings


class Settings(BaseLLMSettings):
    # model_ 前缀字段（如 model_context_window）与 pydantic 保留命名空间冲突，
    # 显式清空 protected_namespaces 以消除警告
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", protected_namespaces=()
    )

    # 服务
    host: str = "0.0.0.0"
    port: int = 8000
    # 鉴权启用开关（**不是要比对的静态密钥**）：非空 ⇒ 入站只接受已验签的登录令牌、
    # 且 resolve_thread_id 忽略客户端 thread_id；为空 ⇒ 纯开发模式旁路。静态
    # X-API-Key 通道已退役，本字段保留仅为上述开关与会话防劫持语义，勿删。
    api_key: str = ""

    # 登录面（方案 docs/plans/plan-web-auth-user-minimal-2026-11-05.md）。
    # 三个都是**部署级开关**，不接受请求体/查询参数传入（否则等于让客户端自选注册到哪个 org）。
    # 登录令牌寿命。**默认 3600 而不是方案 D-j 原写的 28800**：`identity.verify_token` 对
    # `exp - iat` 有一道安全上限（`TENANT_JWT_MAX_TTL_S`，默认 3600），两边不一致时症状不是
    # 「寿命短」而是「登录 200、下一个请求当场 401」（签出去的令牌自己验不回来）。实取见
    # 本轮取证件（ttl=28800 → `令牌 TTL 28800s 超上限 3600s`）。要 8h 覆盖一个工作日，两边必须
    # **同时抬**（本项与 `TENANT_JWT_MAX_TTL_S` 都是清单里的 ConfigMap 键）；只抬一边就是在
    # 造一个开箱即碎的配置。auth_router 另有一道签发后自验，不让这种形状以「登录成功」出得去。
    auth_token_ttl: int = 3600
    signup_enabled: bool = True  # D-f：演示期默认开；内网外暴露时置 false 关死自助注册
    signup_org_id: str = ""  # D-e：注册落哪个企业；空 = 回落 default_tenant_id（同值域决策）
    # 签发令牌的 kid。**必须与 TENANT_JWT_PUBLIC_KEYS_FILE 里那把公钥的键名一致**：
    # verify_token 按 header kid 选公钥，对不上就是「kid 缺失或无匹配公钥」当场拒（不逐把试，
    # 那是轮转期的错误方向）。名字由部署声明，不进仓（Secret 侧同一枚值）。
    tenant_jwt_kid: str = "platform"

    # 存储
    database_url: str = ""  # 空 = 内存模式（无持久化，仅开发）
    db_pool_max_size: int = 20  # 连接池上限（高并发 admission 全局限流 100/s 时避免池耗尽）

    # 隔离域（ADR-0006）：服务端租户安全边界。/import、/sql/train 等无请求体租户的
    # 写入口经 server_tenant_id() 解析：请求链路 ContextVar 优先，其次本配置。
    # 单租户部署显式保持 default；多租户部署必须按部署单元注入真实租户。
    default_tenant_id: str = "default"

    # LLM 补充字段
    llm_fallback_model: str = "gpt-4o-mini"

    # 多模态（会话传图提问，plan-image-qa-fullstack-2026-11-23）：
    # 复用 KS 已配的 VL 模型；与 llm_* 同一端点/密钥。空 = 不启用多模态（降级文本占位）。
    vl_model: str = "Qwen/Qwen3-VL-8B-Instruct"
    # VL 端点独立于 LLM_*：硅基流动提供该模型，agent_server 的 LLM_BASE_URL(modelscope) 不提供。
    # API key 默认空（部署从 KS SILICONFLOW_API_KEY 复制进 Secret），空则 VL 不可用、降级文本。
    vl_base_url: str = "https://api.siliconflow.cn/v1"
    vl_api_key: str = ""
    image_qa_enabled: bool = True  # 关掉时带图请求降级为文本占位，不崩
    image_qa_force_deterministic: bool = True  # 带图请求强制走 deterministic（graph 路径不支持图）
    # 解析与图片资源预算（plan-query-lifecycle-global-contract-2026-12-13 P2）
    document_pdf_max_pages: int = 200
    document_parse_max_files: int = 4
    document_parse_max_chars_per_file: int = 30000
    document_parse_total_chars: int = 60000
    document_parse_timeout_seconds: float = 10.0
    document_parse_total_timeout_seconds: float = 30.0
    document_parse_concurrency: int = 2
    document_parse_cpu_limit_seconds: int = 5
    document_parse_memory_limit_mb: int = 768
    document_parse_file_size_limit_mb: int = 1
    image_max_pixels: int = 20_000_000
    image_max_dimension: int = 8192
    image_max_frames: int = 200
    image_data_uri_max_chars: int = 8 * 1024 * 1024
    image_decode_concurrency: int = 2

    # 会话上传图片存 PG bytea（chat_images 表）；单张上限字节数 + 保留天数（TTL 清理）
    chat_image_max_bytes: int = 5 * 1024 * 1024
    chat_file_max_bytes: int = 20 * 1024 * 1024   # 对话文档上传单文件大小上限（PDF/docx/txt/md）
    chat_image_ttl_days: int = 7
    chat_file_ttl_days: int = 7                   # chat_files 与图片同 TTL，启动时+每日回收

    # Embedding 补充字段
    embedding_mode: str = "auto"  # auto | mock | remote

    # 联网搜索
    search_api_key: str = ""

    # Text-to-SQL 数据面已移交 nl2sql-service（ADR-0011 选项 A）：平台侧刻意不留
    # sql_dsn / sql_max_rows——它们在 2026-10-28 批次 5 随 `/health` 的 sql_backend 假灯一并
    # 退役（全仓零消费点）。要重新注入请先证明平台自己会读它，而不是为了「让某盏灯亮着」。

    # 健壮性（语义缓存配置统一由 agent_runtime.cache 读取，见 ADR-0013 C）
    memory_enabled: bool = True
    memory_extraction_enabled: bool = False  # 优化 H：LLM 抽取结构化事实（默认关，无 LLM 时退化存原文）
    memory_forget_threshold: float = 0.1  # 优化 H：低价值记忆惰性淘汰阈值（importance）
    breaker_failure_threshold: int = 3
    breaker_recovery_seconds: float = 30.0

    # 可观测
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = ""

    # RAG
    rag_top_k: int = 4  # 区别于 knowledge(5)/nl2sql(10)：本服务为 supervisor 级多工具编排，每个子查询只注入少量高相关文档
    # Rerank：RRF 融合后是否用硅基流动 bge-reranker-v2-m3 重排 top-K
    # 用户拍板 2026-11-22 翻默认 True；注意 rerank_effective_enabled 仍须 rerank_api_key 非空才真生效，
    # 未配 key 时 get_reranker() 返回 None、检索保持原序（不报错、不空转）
    rerank_enabled: bool = True
    rerank_top_n: int = 8  # 融合后送入 rerank 的候选数（>= rag_top_k）
    rerank_api_key: str = ""
    rerank_base_url: str = "https://api.siliconflow.cn/v1"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"

    # 文档检索后端开关（方案 docs/plans/plan-knowledge-base-model-2026-11-17.md）：
    # milvus（对齐 KS 上传链路，混合检索）| pgvector（自启降级备选）。
    # 上传（/kb/uploads）与检索（rag_query）都经 get_document_store() 读同一份配置，
    # 保证「写哪个后端就查哪个后端」——修复上传写 KS Milvus、检索读 pgvector 的断链。
    doc_backend: str = "milvus"  # 默认 milvus（与 KS 上传管线同集合，上传即检索）；pgvector 为本地降级备选
    doc_milvus_uri: str = ""  # 空 = milvus 后端不可用（get_document_store 返回 None → 可读降级）
    doc_milvus_token: str = ""
    doc_milvus_collection: str = "platform_doc_v3_bge_m3"  # v3 含 status 软删除字段；不复用旧集合 product_manual_v1_bge_m3
    # 文档集合专用 embedding 配置：必须与写该集合的模型一致（bge-m3 = 1024 维）。
    # 未配 api_key 时回退 app 主 embedder，部署侧须自行保证 EMBEDDING_* 与集合对齐。
    doc_embed_api_key: str = ""
    doc_embed_base_url: str = "https://api.siliconflow.cn/v1"
    doc_embed_model: str = "BAAI/bge-m3"
    doc_embed_dim: int = 1024

    # 富回答图片白名单（plan-image-citation-e2e-2026-11-23 §2.5）：逗号分隔的可信图片
    # 主机名（不含端口/协议，如 minio,kb.internal）。空 = 拒绝一切图片回显（fail-closed），
    # 部署侧必须显式配置；adapter 构造 ImageRef 前 + 前端渲染时各校验一次（双保险）。
    rich_image_allowed_hosts: str = ""

    # 图片代理（plan-image-qa-fullstack D1=B）：agent_server 用这些凭证从私有 MinIO 桶取
    # 图片字节，流式回给浏览器（浏览器无法直连集群内 minio:9000）。连接信息集群内有效。
    minio_endpoint: str = "minio:9000"
    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_secure: bool = False
    minio_bucket: str = "kb-import-bucket"

    # 图控制
    max_iterations: int = 2

    # 上下文压缩
    compaction_enabled: bool = True
    compaction_threshold_ratio: float = 0.8  # 占模型窗口比例，超过则触发压缩
    # 模型上下文窗口 token 数。务必按实际模型填写（可用环境变量 MODEL_CONTEXT_WINDOW 覆盖），
    # 切勿依赖 128000 默认值当成万能值：qwen-max 仅 32768、qwen-long 达 1000000，
    # 填错会导致压缩触发比例与真实窗口脱节。
    model_context_window: int = 128000  # 默认 128K（OpenAI 系常见值），按模型改

    # Phase 2: 会话并发协调
    coordination_enabled: bool = True
    coordination_policy: str = "queue"  # queue | reject

    # Phase 2: durable admission（opt-in，默认 false）
    admission_enabled: bool = False
    admission_queue_capacity: int = 100
    admission_queue_timeout_seconds: float = 10.0
    admission_rate_limit_per_user: int = 10
    admission_rate_limit_per_session: int = 10
    admission_rate_limit_global: int = 100

    # Phase 2: 会话回退 revert
    revert_enabled: bool = True

    # Phase 2: OTel 接线（用户拍板 2026-11-22 翻默认 True）
    # 注意真正导出仍需 otel_exporter != "none" 且 otel_endpoint 非空；endpoint 为空时按现有实现不导出
    otel_enabled: bool = True
    otel_exporter: str = "otlp"  # otlp | jaeger | console | none
    otel_endpoint: str = ""
    otel_sampling_rate: float = 1.0
    otel_service_name: str = "agent-platform"

    # Phase 2: MCP client（用户拍板 2026-11-22 翻默认 True）
    # 真正挂载工具仍需 mcp_servers 非空（JSON 配置列表）；为空时不挂任何工具、不报错
    mcp_enabled: bool = True
    mcp_servers: str = ""  # JSON 编码的 server 配置列表

    # 输入护栏（用户拍板 2026-11-22 翻默认 True）：PII 脱敏 + prompt injection 检测
    # ⚠ 真拦截：命中 injection 短路返回"输入包含不安全内容"；PII（手机/邮箱/身份证/银行卡/IP）被替换为占位符。
    # 会展问数场景若用手机号/身份证当查询条件，脱敏后会影响 SQL 生成；可用 GUARD_BLOCK_INJECTION=false 只告警不拦。
    guard_enabled: bool = True

    # 层次2（plan-query-intent-rewrite-wiring）：默认 /query 链路接入意图识别与改写。
    # 2026-12-02 用户拍板默认开启（必要能力不该默认关）；env INTENT_ENABLED=false /
    # REWRITE_ENABLED=false 仍可临时关闭。开启态硬伤已按 review 修复（护栏/闸门/cache-hit），
    # 降级完备（无 LLM / mock 语义异常逐层 passthrough），eval 15/15 + 48 单测通过。
    intent_enabled: bool = True
    rewrite_enabled: bool = True

    # Plan-F Phase 2: Planner 实现选择（deterministic | graph | agentic | auto），PLANNER env 覆盖。
    # ``auto`` 启用 Phase A Mode Selector：按问题/能力自动选 deterministic/workflow/graph/agentic；
    # 其余值为强制 override（调试/灰度）。
    planner: str = "deterministic"

    # Plan-F Phase 3: Capability 组合治理（agentic 组合路径的护栏边界；
    # deterministic 静态 DAG 天然无环，不使用这些限制）
    max_capability_depth: int = 4
    max_steps: int = 20
    # P5-1：语义循环指纹（capability + 归一化 args），重复指纹拒绝继续（默认关，避免误伤合法重放/重规划）
    enable_loop_fingerprint: bool = False

    # Plan-F Phase 3: 单次 execution 的 wall-clock 上限（秒），None/0 不启用；
    # 经 PlannerRuntime.max_duration_seconds 注入 execution() 边界，由 execute_graph
    # 按层检查 deadline 提前终止（超限产出 error 事件）。
    max_execution_seconds: float = 60.0

    # Plan-F Context Pipeline：统一上下文组装（agent_runtime/context/）
    context_budget_tool_results_ratio: float = 0.35  # tool_results 层占比
    tool_result_max_tokens: int = 8192  # 单条工具结果超此阈值则外置 + 截断视图
    tool_result_store_dir: str = ""  # 空则复用 session_dir
    memory_gate_top_k: int = 5  # 记忆召回门控：预算内最多注入的条数
    tool_result_compression_enabled: bool = False  # opt-in：Capability 出口统一压缩（默认关，避免改变现有返回结构）

    # CORS：允许的前端来源（逗号分隔），为空时默认回环 127.0.0.1:5173
    cors_allow_origins: str = ""

    # 前端视觉层构建产物目录（PR-0 刀⑱）：空 = 自动探仓库根下 web/dist。
    # 目录不存在则不挂 /ui（保住 AGENTS.md 明文的零依赖冒烟路径）；显式配了却指到空处
    # ⇒ 启动记 WARNING，不静默跳过 —— 与 Dockerfile 里 langfuse 那段「关了与坏了分不清」同族。
    web_ui_dist: str = ""

    # Remote Capability 端点（P1：重服务 HTTP 调用）
    knowledge_service_url: str = ""  # 空 = 不注册 knowledge capability
    knowledge_service_key: str = ""
    nl2sql_service_url: str = ""  # 空 = 不注册 nl2sql capability
    kefu_service_url: str = ""  # 空 = 不注册 kefu capability
    exhibition_service_url: str = ""  # 空 = 不注册 exhibition capability（G4）

    # §20: 运行时模式（决定持久化后端与 fail-fast 行为）
    # local       -> InMemory 后端，无需 DATABASE_URL（开发/测试默认）
    # single_node -> PG 可选（有 DATABASE_URL 用 PG，无则降级 InMemory）
    # distributed -> PG 必须（无 DATABASE_URL 启动即报错，fail fast）
    runtime_mode: str = "local"

    # 分布式 session lease（仅 runtime_mode=distributed 使用）
    coordination_lease_ttl_seconds: float = 300.0
    coordination_lease_heartbeat_seconds: float = 60.0

    # V3 Phase 2: ExecutionScheduler（opt-in，默认关）
    # 启用后请求过 Queue → Dispatch → Execute，未启用时走原路径（Admission → Planner → Execute）
    scheduler_enabled: bool = False
    scheduler_max_concurrent: int = 10
    scheduler_max_concurrent_per_tenant: int = 5
    scheduler_queue_capacity: int = 1000
    # V3-4B: lease 失效执行的恢复决策（retry/query/fail/human）。默认关：开启后
    # Rescheduler 会向队列新入 `:retry:N` 请求，重试消耗队列容量（QueueFull 时静默失败）。
    # 关闭时 Reaper 逐字保持旧行为（只标 FAILED + 释放 slot）。
    scheduler_recovery_enabled: bool = False
    scheduler_recovery_max_retries: int = 3

    # Evaluation Integration：历史上按 opt-in 设计；当前值为 True，是用户明确
    # 要求打开的部署态，不是"接线即启用"的静默回退。恢复默认关只需改回 False。
    # 打开后才暴露 POST /evaluations；数据集真值在 git，Langfuse 只做实验与评分存储。
    evaluation_enabled: bool = True
    # P1 任务级并发上限（按 Run 而非按 case）；Langfuse Runner 内部仍固定单并发。
    evaluation_max_concurrency: int = 1
    # P2 Release Gate：默认关闭，部署配置显式开启。
    release_gate_enabled: bool = False
    # P3 Release Management：默认关闭，部署态显式开启。
    release_management_enabled: bool = False
    # P2 可信部署来源：逗号分隔白名单；为空表示没有可验证部署来源。
    trusted_deployment_ids: str = ""
    trusted_service_config_versions: str = ""
    trusted_image_digests: str = ""
    # 服务端部署注册表：JSON object，key=deployment_id，
    # value={image_digest, service_config_version, environment}。
    trusted_deployment_registry: str = ""

    # 部署版本：Dockerfile 把 build-arg GIT_REV 同时写成 ENV 与容器内文件，
    # 这里由 pydantic-settings 从 ENV 读取；未设置时为空，不伪造版本。
    git_rev: str = ""
    # 部署镜像 digest；由运维在部署配置中注入，不接受客户端传入。
    image_digest: str = ""

    # V3-6 Layer B: 大 payload 外部化（opt-in，默认关）。开启后 checkpoint 的 completed 里
    # 超阈值的节点结果落到 blob store，JSONB 只留 reference（缺口 7）。
    # enabled=true 时必须同时给 dir，否则启动即 fail-fast（见 main._build_payload_externalizer）。
    payload_externalization_enabled: bool = False
    payload_externalization_dir: str = ""
    payload_externalization_threshold_bytes: int = 1024 * 1024
    # GC 年龄下限（小时，#121 env 化）。只删年龄 ≥ 此值**且仍被 checkpoint 引用**的
    # blob 才会被保留（引用检查见 PayloadExternalizer.sweep / PgCheckpointStore.
    # collect_externalized_keys）。**必须大于最长合法挂起时长**（awaitable resume
    # 天数上限）——age 下限是第二道边际，引用检查是第一道。
    payload_externalization_gc_min_age_hours: int = 168

    # V3 Phase 4: Cost Governance（opt-in，默认关）
    # 启用后请求路径加 budget check/record，超限返回 429
    cost_governance_enabled: bool = False
    budget_limit_requests: int = 0  # 0 = 不限制
    budget_limit_tokens: int = 0
    budget_limit_cost: float = 0.0
    budget_window_seconds: float = 3600.0

    @property
    def db_enabled(self) -> bool:
        return bool(self.database_url)

    @property
    def signup_effective_org_id(self) -> str:
        """注册落点 org（D-e）：显式 ``SIGNUP_ORG_ID`` 优先，否则部署级租户。

        两者都空时返回空串，由 :func:`agent_server.api.auth_router` 转成 503——不拿
        ``"default"`` 字面量兜底：那等于静默造出一个谁都能注册进去的 org，而配错部署
        与没配 org 在读数上就分不开了（与 ``WEB_UI_DIST`` 那条「关了与坏了分不清」同族）。
        """
        return (self.signup_org_id or self.default_tenant_id).strip()

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key and self.langfuse_host)

    @property
    def admission_effective_enabled(self) -> bool:
        return self.admission_enabled and self.db_enabled

    @property
    def otel_effective_enabled(self) -> bool:
        return self.otel_enabled and self.otel_exporter != "none"


@lru_cache
def get_settings() -> Settings:
    return Settings()
