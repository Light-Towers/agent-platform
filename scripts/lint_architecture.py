#!/usr/bin/env python3
"""架构约束 lint：检测违反模块边界的调用模式。

P4-2：收紧 registry.execute 直接可见性。
架构契约：Capability → Capability 组合唯一合法路径是 runtime.delegate()，
禁止在 capabilities/ 和 planner/ 外部直接调 registry.execute()。

白名单（宿主代码，有意保留）：
- planner/protocol.py（delegate 实现内部）
- agent_server/agent/graph.py（_invoke 回退，向后兼容）
- capabilities/registry.py（CapabilityRegistry 自身）
- tests/ / eval/（测试与评测）

P6：禁止对密钥类标识手写裸哈希（DUP-1 横向重复门禁，见下文）。B7b-5 反转后无白名单：
    kernel 的「凭据→摘要」单一实现已删，四个已退役入口名也不得再现（P6-3）。
P7：禁止在 kernel 外手写路径 containment / api 层绕过 ``guardrails.fs``（A 类横切收敛）。
P8：禁止在对外响应体（HTTP JSON / SSE 帧）回显异常消息或堆栈（C 类横切收敛）。
P9：禁止在 app 层裸调 ``monitor.report_tool*``（散点埋点，v3 合流并入）。
P10：禁止 ``from tools.*`` 直引 ``@tool`` 绕过 ``tool_registry.get_tool()``（v3 合流并入）。
P11：禁止无顶层 ``permissions:`` 块的 GitHub Actions workflow（GITHUB_TOKEN 未限权，
     对应 CodeQL ``actions/missing-workflow-permissions``，见 B7d 方案 §7）。
P12：禁止把 ``Depends(verify_api_key)`` 绑定的形参值当实参外流（凭据不得进审计/
     日志/派生主体，见 plan-audit-operator-principal-2026-10-03.md §4.3）。
L-1：禁止手动 .__enter__()/.__exit__()；L-2：禁止经 app.state 散点取用 tracer；
L-3：观测 init 仅限装配点（三条见 plan-observability-global-remediation-2026-09-29.md §3.3）。
L-4：OTel/langfuse 可选依赖多处声明下界必须归一（同方案，防组合解析回溯）。
P14：语义缓存单轨（ADR-0013 C）：valkey 客户端只在适配器内导入、CACHE_* 只在
     config.py 读取、Python 不再读写 PG semantic_cache 表、生产清单禁 pg 且必须显式 valkey。
P15：出站签名单入口窄门禁（方案 §8 P10=甲 / 1b）：``sign_internal_header(`` /
     ``build_internal_headers(`` 只准出现在棘轮基线登记位；单入口三层本体属 1c。
P16：「本轮不接线」机检（方案 §6 R2 / N7）：三处装配面不得出现权限集调用实参
     （``permissions=`` / ``caller_permissions=``）；F19 在册的同名透传不算接线。
P19：意图/改写单一实现（plan-intent-rewrite-unified-management 刀 5）：内核 rewrite.py
  协议必须在位；白名单外不得自建 RewriteResult / rewrite_query / apply_inheritance /
  step_3_extract_info（防改写散点复发）。
P20：SSE 生命周期单一实现（plan-query-lifecycle-global-contract-2026-12-13）：
  API 层不得自建 `guarded_task_stream` / `resource_lifecycle_stream`，必须调用
  `agent_runtime.stream_lifecycle` 的单一实现。
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _repo_file_listing() -> list[str] | None:
    """门禁"被检对象"的统一枚举口径：入库 ∪ 未跟踪未忽略，取不到清单返回 None。

    为什么需要单一实现：本轮之前有两处门禁各自手写"要检查哪些文件"。valkey-bundle 的
    那一份（`_VALKEY_PIN_SITES`）漏掉了三处真实引用位而**一直绿着**——手写清单等于"我只
    检查我已知的那些"，它绿的时候恰恰是最危险的时候（同族第二次：L-5 曾漏 agent_server）。
    所以凡"对每个 X 断言 Y"的门禁，X 都由这里派生，显式清单只作为**下限**保留（删掉必检项
    仍要报红），不作为上限。

    `--cached --others --exclude-standard` 而不是只 `--cached`：未提交的交付件（含生产
    Valkey 清单本身）也要被查到；gitignored 的 scratch 副本被 `--exclude-standard` 挡住，
    否则门禁恒红 ⇒ 早晚被人关掉。取不到（无 git 的源码树）返回 None 由调用方退回显式清单。
    """
    try:
        p = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if p.returncode != 0:
        return None
    return [
        rel.strip().replace("\\", "/")
        for rel in p.stdout.decode("utf-8", "replace").split("\0")
        if rel.strip()
    ]

# 模式：匹配 registry.execute( 和 get_registry().execute(
_PATTERN = re.compile(r"(?:get_registry\(\)|registry)\.execute\s*\(")

# 白名单：允许直接调用 registry.execute 的文件（相对路径前缀匹配）
_WHITELIST = (
    "packages/agent-runtime/agent_runtime/planner/protocol.py",
    "packages/agent-runtime/agent_runtime/capabilities/registry.py",
    "applications/agent_server/agent/graph.py",
    "tests/",
    "eval/",
    "scripts/lint_architecture.py",
    # 各包自身测试
    "packages/agent-core/tests/",
    "packages/agent-runtime/tests/",
    "applications/agent_federation/tests/",
    "applications/agent_server/tests/",
    "applications/kefu-service/tests/",
    "applications/exhibition-agent/tests/",
    "applications/knowledge-service/tests/",
    "applications/nl2sql-service/tests/",
)


def check() -> list[str]:
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        # 统一排除面（含 gitignored 的 .tmp-scratch / .evidence-out 台账目录）：
        # 本机临时工作副本不是仓库内容，扫进来只会制造与提交无关的红。
        if _skipped_rel(rel):
            continue
        if any(rel.startswith(w) or rel == w for w in _WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if _PATTERN.search(line):
                    violations.append(f"{rel}:{lineno}: {line.strip()}")
        except Exception:
            pass
    return violations


# ---------------------------------------------------------------------------
# P2 架构不变量：生产 FastAPI app 必须经 agent_core 统一工厂 ``build_api_app``
# 创建，由构造保证注册统一 500 脱敏 handler（仅扫 applications/**）。
# 见 docs/plans/plan-p2-unified-exception-handlers-2026-09-24.md §3.2/§3.3。
# 白名单：exhibition mock_server（dev fixture、非网关服务）；各 tests/ 已跳。
# knowledge-service main.py 已迁 build_api_app（观测方案 S2 尾项，2026-09-30），
# 其自有 M5 错误信封经 install_handlers=False 保留，不再占白名单。
# ---------------------------------------------------------------------------
_FASTAPI_PATTERN = re.compile(r"\bFastAPI\s*\(")
_FASTAPI_WHITELIST = (
    "applications/exhibition-agent/exhibition_agent/mock_server/warehouse_mock.py",
)


def check_fastapi_apps() -> list[str]:
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if not rel.startswith("applications/"):
            continue
        if any(p in rel for p in (".venv", "__pycache__", ".ruff_cache", ".egg-info",
                                   ".codeartsdoer", ".codebuddy")):
            continue
        if "/tests/" in rel:
            continue
        if any(rel == w or rel.startswith(w) for w in _FASTAPI_WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if _FASTAPI_PATTERN.search(line):
                    violations.append(f"{rel}:{lineno}: {line.strip()}")
        except Exception:
            pass
    return violations


# ---------------------------------------------------------------------------
# R19 架构不变量：生产 FastAPI app 必须显式关闭框架原生 telemetry（tracing）。
# 背景：FastAPI ≥0.142 原生 telemetry 默认开启 ⇒ ① 与 kernel TracingMiddleware
# 对同一请求各建一个同名 SERVER span（互为兄弟）；② 框架自行
# set_tracer_provider() 覆盖 kernel init_tracing 装配的 provider（观测状态机被
# 旁路）。默认取最小改动：build_api_app 内默认关（setdefault，调用方可显式覆盖），
# 其余构造点显式传 telemetry={"tracing": False}。
# 判定用 AST（非行级正则）：多行构造调用不得漏判。
# 白名单同 P2 口径（warehouse_mock 是 dev fixture）+ app_factory（工厂本体：
# 它在函数体内 setdefault 默认值，调用点无字面 keyword；其行为由 agent-core
# spy 用例钉住——两层保险，缺一不可）。
# 作用域扩到 packages/ 与 scripts/（P2 只扫 applications/，opencode_gateway
# 曾是盲区；tests/ 排除同 P2）。
# 方案：docs/plans/plan-r19-fastapi-native-telemetry-2026-10-19.md。
# ---------------------------------------------------------------------------
_R19_TELEMETRY_WHITELIST = (
    "applications/exhibition-agent/exhibition_agent/mock_server/warehouse_mock.py",
    "packages/agent-core/agent_core/guardrails/app_factory.py",
)
_R19_SCOPE_PREFIXES = ("applications/", "packages/", "scripts/")


def _is_fastapi_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "FastAPI"
    if isinstance(func, ast.Attribute):
        return func.attr == "FastAPI"
    return False


def check_fastapi_telemetry() -> list[str]:
    """R19：非白名单 FastAPI() 构造必须显式声明 telemetry keyword。"""
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if not rel.startswith(_R19_SCOPE_PREFIXES):
            continue
        if any(p in rel for p in (".venv", "__pycache__", ".ruff_cache", ".egg-info",
                                   ".codeartsdoer", ".codebuddy")):
            continue
        if "/tests/" in rel:
            continue
        if any(rel == w or rel.startswith(w) for w in _R19_TELEMETRY_WHITELIST):
            continue
        try:
            # utf-8-sig 同 P12：BOM 文件按加载器语义读，语法真坏仍报
            tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=rel)
        except (OSError, SyntaxError, ValueError) as exc:
            violations.append(f"{rel}: 无法解析（{exc}）")
            continue
        for node in ast.walk(tree):
            if not _is_fastapi_call(node):
                continue
            if not any(kw.arg == "telemetry" for kw in node.keywords):
                violations.append(
                    f"{rel}:{node.lineno}: FastAPI() 未声明 telemetry"
                    "（R19：原生 telemetry 默认开启会与 kernel TracingMiddleware 双建 SERVER span"
                    "并覆盖 kernel provider；显式传 telemetry={{\"tracing\": False}}，"
                    "见 plan-r19-fastapi-native-telemetry-2026-10-19）"
                )
    return violations


# ---------------------------------------------------------------------------
# P5 架构不变量：workspace 成员间顶层包名不得重复。
# 背景：uv/hatchling editable 安装以朴素 .pth 把成员源码根整体加入 sys.path，
# 源码根下任何含 __init__.py 的子目录都会成为可全局 import 的顶层包；
# 跨成员重名时解析结果取决于 .pth 顺序（隐式遮蔽，曾导致 ks 单测 collection 失败）。
# 历史冲突 eval（agent_federation vs knowledge-service）已于 2026-09-25 消歧义，
# 见 docs/plans/plan-workspace-toplevel-eval-disambiguation-2026-09-25.md。
# 规则：若成员源码根本身是包（含 __init__.py）则只暴露包名；否则暴露其下
# 含 __init__.py 且名为合法标识符的直接子目录（与 .pth 真实暴露机制同源）。
# ---------------------------------------------------------------------------
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _exposed_toplevel_names(source_root: Path) -> set[str]:
    """返回某 sys.path 暴露根下的顶层 regular package 名集合。"""
    if (source_root / "__init__.py").exists():
        # 源码根自身就是包：作为整体被暴露，其子目录已在包命名空间内，不占顶层
        return {source_root.name} if _IDENT_RE.match(source_root.name) else set()
    exposed: set[str] = set()
    for child in source_root.iterdir():
        if (
            child.is_dir()
            and not child.name.startswith((".", "_"))
            and _IDENT_RE.match(child.name)
            and (child / "__init__.py").exists()
        ):
            exposed.add(child.name)
    return exposed


def check_toplevel_package_clashes() -> list[str]:
    """跨 workspace 成员检测顶层包名重复；返回违规描述列表（空=通过）。"""
    with (ROOT / "pyproject.toml").open("rb") as f:
        data = tomllib.load(f)

    # 暴露根 = 各 workspace 成员目录 + 根包 wheel packages 的父目录（如 applications/）
    source_roots: list[Path] = [
        ROOT / m for m in data.get("tool", {}).get("uv", {}).get("workspace", {}).get("members", [])
    ]
    for pkg in data.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {}).get("wheel", {}).get("packages", []):
        pkg_dir = ROOT / pkg
        if pkg_dir.exists():
            source_roots.append(pkg_dir.parent)

    owners: dict[str, list[Path]] = {}
    seen_roots: set[Path] = set()
    for root in source_roots:
        if not root.is_dir() or root in seen_roots:
            continue
        seen_roots.add(root)
        for name in _exposed_toplevel_names(root):
            owners.setdefault(name, []).append(root)

    violations: list[str] = []
    for name, roots in sorted(owners.items()):
        uniq = sorted({r.relative_to(ROOT).as_posix() for r in roots})
        if len(uniq) > 1:
            violations.append(f"顶层包名 '{name}' 被多个成员同时暴露: {uniq}")
    return violations


# ---------------------------------------------------------------------------
# P6 架构不变量（DUP-1 横向重复门禁，**B7b-5 已反转**）：全仓不得再有「凭据 → 稳定
# 指纹」实现。背景：CodeQL ``py/weak-sensitive-data-hashing`` 的 5 条告警是同一操作被抄
# 4 遍且截断语义分裂（全量 vs ``[:12]`` 48bit、均无服务端 pepper）；当时新增本不变量，
# 以 kernel ``guardrails.auth`` 为唯一白名单实现。B7b 拆完三条链（会话身份 / 限流桶 /
# LLM 缓存键）后该实现已作为死代码删除 ⇒ **白名单置空**（继续留着就是留着缺口）。
# 两条子检查：
#   P6-1 同一行出现弱哈希调用 + 密钥语义标识即失败（无白名单）；
#   P6-3 「凭据→摘要」入口名（已退役的四个函数）以调用/定义形式出现即失败。
# 为何需要 P6-3：P6-1 的正则只抓 ``hashlib.<algo>(`` 同行共现，抓不到「调 kernel 函数
# 但被摘要的仍是凭据」这类写法，也抓不到改名绕过。改名消警是纯 gaming，而「把旧函数
# 名加回来」必须让 CI 失败而不是靠 review 自觉。判定抽成单行函数以便反例单测
# （沿用 ``_is_bare_secret_hash_line`` 的做法）。
# ---------------------------------------------------------------------------
_WEAK_HASH_CALL = re.compile(r"hashlib\.(?:md5|sha1|sha224|sha256|sha384|sha512)\s*\(")
_SECRET_IDENT = re.compile(r"api_?key|apikey|secret|passwo?rd|access_key|private_key", re.IGNORECASE)
# B7b-5：kernel 单一实现已删除 ⇒ 无白名单。置空而非删变量：保留名字供既有用例引用，
# 并让「未来有人想加回白名单」在 diff 里一眼可见。
_BARE_SECRET_HASH_WHITELIST: tuple[str, ...] = ()

# 本文刻意不写出「名字 + 左括号」的完整字面形式（改用 ``\s*`` 隔开），否则本文件会
# 命中自己的规则（与 ``_WEAK_HASH_CALL`` 的写法同理）。
_RETIRED_IDENTITY_HELPERS = re.compile(
    r"\b(?:fingerprint|derive_thread_id|legacy_thread_id|_hash_api_key)\s*\("
)


def _is_bare_secret_hash_line(stripped: str) -> bool:
    """单行判定（抽出以便反例单测）：弱哈希调用 + 密钥语义标识同行共现。

    纯注释行不判（文档/说明常引用反例写法）。
    """
    if stripped.startswith("#"):
        return False
    return bool(_WEAK_HASH_CALL.search(stripped) and _SECRET_IDENT.search(stripped))


def _is_retired_identity_helper_line(stripped: str) -> bool:
    """单行判定（抽出以便反例单测）：已退役的「凭据→摘要」入口名以调用/定义形式出现。

    纯注释行不判（文档/方案常引用旧写法）；名字后非左括号（如纯文本提及）也不判，
    守的是「真的又有人写/调它」而不是「文档里提到它」。
    """
    if stripped.startswith("#"):
        return False
    return bool(_RETIRED_IDENTITY_HELPERS.search(stripped))


def _iter_scanned_py_files():
    """逐仓 ``*.py`` 产出 ``(rel, path)``，跳过依赖/缓存/课件/测试面（见 ``_skipped_rel``）。"""
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if _skipped_rel(rel):
            continue
        yield rel, py_file


def check_bare_secret_hashing() -> list[str]:
    """扫全仓：禁对 api_key/secret 类变量裸用 hashlib（DUP-1，B7b-5 后无白名单）。"""
    violations: list[str] = []
    for rel, py_file in _iter_scanned_py_files():
        if any(rel == w or rel.startswith(w) for w in _BARE_SECRET_HASH_WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if _is_bare_secret_hash_line(stripped):
                    violations.append(f"{rel}:{lineno}: {stripped}")
        except Exception:
            pass
    return violations


def check_retired_identity_helpers() -> list[str]:
    """扫全仓：已退役的「凭据→摘要」入口名不得再现（被治理对象已消失 ⇒ 无白名单）。

    P6-2 的继任者：旧规则守的是「弱派生只允许迁移脚本调用」，而枚举式迁移不再从密钥
    复算 ⇒ 函数本体已删，守的是「不得再加回来」。
    """
    violations: list[str] = []
    for rel, py_file in _iter_scanned_py_files():
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if _is_retired_identity_helper_line(stripped):
                    violations.append(f"{rel}:{lineno}: {stripped}")
        except Exception:
            pass
    return violations


# ---------------------------------------------------------------------------
# P7 架构不变量（「用户可控路径」横切关注点单一实现门禁，CodeQL py/path-injection 根因）：
# containment 与文件名净化只能由 kernel ``agent_core.guardrails.fs`` 提供。
# 背景：``agent_federation/api/server.py`` 4 个文件端点各自手写
# ``resolve()`` + ``is_relative_to()``（防护有效但语义不一致，且散在私有写法难以被
# CodeQL / 人工 review 认定为统一 sanitizer）。与 P6 同构：前 3 条不变量均为
# 「禁止危险调用点」型，本不变量守的是「同一横切逻辑不得第二次实现」这一维度。
# 两条子检查：
#   P7-1 白名单外禁手写 ``.is_relative_to(``（路径包含判定只允许 kernel 一处）；
#   P7-2 api 层（``applications/**`` 下路径含 ``/api/`` 的模块）出现文件 I/O 出口
#        （``FileResponse(`` / ``.rglob(`` / ``.glob(``）时，该文件必须调用
#        ``safe_join`` / ``resolve_within``，否则视为新增端点绕过护栏。
# 白名单：kernel 单一实现文件；P7-2 另含「路径来自模块常量、无请求输入」的静态页面站点。
# ---------------------------------------------------------------------------
_MANUAL_CONTAINMENT = re.compile(r"\.is_relative_to\s*\(")
_FS_CONTAINMENT_WHITELIST = (
    "packages/agent-core/agent_core/guardrails/fs.py",
)

_API_IO_MARKER = re.compile(r"\bFileResponse\s*\(|\.rglob\s*\(|\.glob\s*\(")
_FS_HELPER_USE = re.compile(r"\bsafe_join\s*\(|\bresolve_within\s*\(")
_FS_IO_WHITELIST = (
    # 静态资源页：路径来自 PROJECT_ROOT / 模块常量拼接，不接受请求输入
    "applications/knowledge-service/knowledge_service/api/import_router.py",
    "applications/knowledge-service/knowledge_service/api/query_router.py",
)


def _skipped_rel(rel: str) -> bool:
    """扫描排除面：依赖/缓存/IDE 产物/课件示例/测试代码（与 P6 保持一致）。"""
    if any(p in rel for p in (".venv", "__pycache__", ".ruff_cache", ".egg-info",
                              ".codeartsdoer", ".codebuddy", ".tmp-scratch", ".evidence-out",
                              "courses/")):
        return True
    return "/tests/" in rel or rel.startswith("tests/")


def _is_manual_containment_line(stripped: str) -> bool:
    """单行判定（抽出以便反例单测）：手写 ``is_relative_to`` containment。

    纯注释行不判（文档/方案常引用旧写法）。
    """
    if stripped.startswith("#"):
        return False
    return bool(_MANUAL_CONTAINMENT.search(stripped))


def _api_io_violation(text: str) -> str | None:
    """文件粒度判定（抽出以便单测）：有文件 I/O 出口但未调 kernel 护栏→返回首个违规行。"""
    if not _API_IO_MARKER.search(text) or _FS_HELPER_USE.search(text):
        return None
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if _API_IO_MARKER.search(stripped):
            return f"{lineno}: {stripped}（无 safe_join/resolve_within 调用）"
    return None


def check_manual_path_containment() -> list[str]:
    """扫全仓：白名单外禁手写 ``is_relative_to`` 做路径 containment（P7-1）。"""
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if _skipped_rel(rel):
            continue
        if any(rel == w or rel.startswith(w) for w in _FS_CONTAINMENT_WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                stripped = line.strip()
                if _is_manual_containment_line(stripped):
                    violations.append(f"{rel}:{lineno}: {stripped}")
        except Exception:
            pass
    return violations


def check_api_layer_path_io() -> list[str]:
    """扫 api 层：有文件 I/O 出口但未过 kernel ``guardrails.fs`` 护栏的文件（P7-2，按文件粒度）。"""
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if not rel.startswith("applications/") or "/api/" not in f"/{rel}":
            continue
        if _skipped_rel(rel):
            continue
        if any(rel == w or rel.startswith(w) for w in _FS_IO_WHITELIST):
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except Exception:
            continue
        hit = _api_io_violation(text)
        if hit:
            violations.append(f"{rel}:{hit}")
    return violations


# ---------------------------------------------------------------------------
# P8 架构不变量（「内部异常详情」横切关注点，CodeQL py/stack-trace-exposure 根因）：
# 对外响应体（HTTP JSON / SSE 帧）不得回显异常消息或堆栈。
# 背景：``install_error_handlers`` 只能兜住「未捕获异常 → 500 信封」，对已经自行
# ``except`` 并 ``return JSONResponse`` / 推 SSE 帧的站点无能为力（流已开、状态码已发），
# 这类站点历史上的 ``str(e)`` / ``f"...{e}"`` 会把内部路径 / 上游响应体 / SQL 片段
# 送到客户端。脱敏边界点唯一：kernel ``agent_core.guardrails.errors``
# （未捕获异常走 ``install_error_handlers``，自行 catch 的出口走 ``mask_exception_for_client``）。
# 作用域：``applications/**`` 下含 HTTP/SSE 出口标记的模块（与 P7-2 同构的文件粒度前置）。
# 放行（不进判定面）：
#   1. 注释行（文档/方案常引用旧写法）；
#   2. 服务端日志行（``logger.*``——异常全貌的合规去向）；
#   3. 仅异常类名 ``type(x).__name__``（不含消息，不属堆栈回显）；
#   4. 4xx 客户端错误回显（D-2=A：不动各 app 现有 4xx ``{detail}`` 信封，
#      输入校验失败详情面向调用方自身输入）。依据：``normalize_http_errors`` 两处默认
#      均为 **False**（kernel + 工厂，由 ``test_factory_and_kernel_defaults_agree`` 钉同值），
#      G2 未逐 app 开启 ⇒ 这条放行仍与代码同形。若哪天默认被翻或某 app 显式开启，
#      本条依据失效，须先改这里再改产品代码（否则“合规回显”与“异常消息外泄”的边界就靠猜）。
# ``AppError(`` 在标记集里是**射程随新出口换形**，不是放宽：一个只抛 ``AppError``
# 而不带装饰器 / 不构 JSONResponse 的模块仍是对外出口（如 ``_map_input_error`` 这种
# 把异常映射为响应体的 helper 住在路由模块里）。它不在标记集时，整个文件会退出 P8
# 判定面 ⇒ “装了新的对外出口却逐片静默绕过门禁”，那比逐行漏一行严得多。
# ---------------------------------------------------------------------------
_HTTP_EXIT_MARKER = re.compile(
    r"@app\.|@router\.|add_api_route|JSONResponse\(|HTTPException\(|StreamingResponse\("
    r"|TextResponse\(|FileResponse\(|push_to_session\(|sse_pack\(|\b_sse\(|AppError\("
)
_EXC_MSG_CALL = re.compile(r"\bstr\(\s*(?:e|exc|err|error|exception)\b", re.IGNORECASE)
_EXC_F_INTERP = re.compile(r"\{\s*(?:e|exc|err|error|exception)\s*(?::[^{}]*)?\}")
_F_PREFIX = re.compile(r"\bf['\"]")
_TB_CALL = re.compile(r"\btraceback\.|format_exc\s*\(")
_CLASS_NAME_TOKEN = re.compile(r"type\(\s*[A-Za-z_]\w*\s*\)\.__name__")
_LOGGER_LINE = re.compile(r"\b(?:logger|log)\w*\.\w+\(")
_STATUS_4XX = re.compile(r"status_code\s*=\s*4\d\d")
# 白名单：故意置空——本不变量不允许静默例外，任何新增必须先在方案文档里说理。
_EXC_ECHO_WHITELIST: tuple[str, ...] = ()


def _is_http_exit_module(text: str) -> bool:
    """文件粒度前置：是否 HTTP/SSE 出口模块（含路由装饰器或响应/帧构造）。"""
    return bool(_HTTP_EXIT_MARKER.search(text))


def _is_exception_echo_line(stripped: str) -> bool:
    """单行判定（抽出以便反例单测）：对外出口回显异常消息 / 堆栈。

    先把仅类名写法 ``type(x).__name__`` 从行内剔除，剩下的才是消息级插值；
    否则 ``f"{type(e).__name__}: {e}"`` 这种「含消息」的行会被误放行。
    """
    if stripped.startswith("#"):
        return False
    if _STATUS_4XX.search(stripped):
        return False
    if _LOGGER_LINE.search(stripped):
        return False
    line = _CLASS_NAME_TOKEN.sub("__cls__", stripped)
    if _TB_CALL.search(line):
        return True
    has_interp = bool(_EXC_MSG_CALL.search(line)) or (
        bool(_EXC_F_INTERP.search(line)) and bool(_F_PREFIX.search(line))
    )
    return has_interp


def check_exception_echo_in_api_responses() -> list[str]:
    """扫 applications/** 的 HTTP/SSE 出口模块：禁回显异常消息/堆栈（P8）。"""
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if not rel.startswith("applications/"):
            continue
        if _skipped_rel(rel):
            continue
        if any(rel == w or rel.startswith(w) for w in _EXC_ECHO_WHITELIST):
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except Exception:
            continue
        if not _is_http_exit_module(text):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if _is_exception_echo_line(stripped):
                violations.append(f"{rel}:{lineno}: {stripped}")
    return violations


# ---------------------------------------------------------------------------
# P9 架构不变量（v3 合流并入，原「批 3」门禁）：tool 事件上报唯一出口 = agent_core.observability.observe_tool。
# applications/** 生产代码禁止裸调 monitor.report_tool / monitor.report_tool_outcome
# （散点埋点反模式，见 docs/plans/plan-tool-instrumentation-choke-point-2026-09-25.md
# §5 批 3）；outcome 语义经 ToolResult 返回承载（v3.1 定板）。
# 作用域仅 applications/**：kernel（agent_core/observability）为合法实现位；
# tests/ 由作用域排除；evaluation 订阅走 monitor.on 非本模式，天然不命中。
# ---------------------------------------------------------------------------
# 负向前瞻 (?<![\w.])：排除 foo_monitor / self._monitor 等误命中（仍精准匹配裸 monitor）
_TOOL_MONITOR_PATTERN = re.compile(r"(?<![\w.])monitor\.report_tool(?:_outcome)?\s*\(")
_TOOL_MONITOR_WHITELIST: tuple[str, ...] = ()


def check_tool_monitor_scatter() -> list[str]:
    """app 层禁止裸调 monitor.report_tool*（散点埋点）；返回违规描述列表。"""
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if not rel.startswith("applications/"):
            continue
        if any(p in rel for p in (".venv", "__pycache__", ".ruff_cache", ".egg-info",
                                   ".codeartsdoer", ".codebuddy")):
            continue
        if "/tests/" in rel:
            continue
        if any(rel == w or rel.startswith(w) for w in _TOOL_MONITOR_WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if _TOOL_MONITOR_PATTERN.search(line):
                    violations.append(f"{rel}:{lineno}: {line.strip()}")
        except Exception:
            pass
    return violations


# ---------------------------------------------------------------------------
# P10 架构不变量（v3 合流并入，原「C1 防回归」）：禁用 from tools.* 直引 @tool 对象
# 绕过 tool_registry.get_tool()（一旦绕过就丢掉 tool 级观测）。
# ---------------------------------------------------------------------------
_TOOL_REGISTRY_PATH = ROOT / "applications" / "agent_federation" / "agent" / "tool_registry.py"
_DIRECT_IMPORT_PATTERN = re.compile(r"^\s*from\s+tools\.[\w.]*\s+import\s+(.+)$")


def _load_registry_tool_names() -> set[str]:
    """从 TOOL_REGISTRY 解析已注册 @tool 属性名（module:attr 的 attr 即工具名）。"""
    try:
        text = _TOOL_REGISTRY_PATH.read_text(encoding="utf-8")
    except OSError:
        return set()
    names: set[str] = set()
    for m in re.finditer(r'"([\w]+)"\s*:\s*"tools\.[\w]+:([\w]+)"', text):
        names.add(m.group(2))
    return names


def check_tool_direct_import() -> list[str]:
    """禁止经 ``from tools.* import <@tool>`` 直引绕过 tool_registry.get_tool()（C1 根因防回归）。

    批 2 已将六条挂载路径统一经 get_tool() 取用（含 subagent 直引、bridge 直引），
    本检查封死「未来新增工具时直接 import @tool 对象跳过观测包装」的回归面。
    合法例外：tool_registry.py 自身（用字符串延迟定位）、tests/、普通函数
    （如 check_knowledge_health 非 @tool，不在 TOOL_REGISTRY 故不命中）。
    """
    tool_names = _load_registry_tool_names()
    if not tool_names:
        return []
    violations: list[str] = []
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if not rel.startswith("applications/"):
            continue
        if any(p in rel for p in (".venv", "__pycache__", ".ruff_cache", ".egg-info",
                                   ".codeartsdoer", ".codebuddy")):
            continue
        if "/tests/" in rel:
            continue
        if rel == "applications/agent_federation/agent/tool_registry.py":
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                m = _DIRECT_IMPORT_PATTERN.match(line)
                if not m:
                    continue
                for part in m.group(1).split(","):
                    sym = part.strip().split(" as ")[0].strip()
                    if sym in tool_names:
                        violations.append(
                            f"{rel}:{lineno}: 直引 @tool '{sym}' 绕过 get_tool()"
                            f"（应经 tool_registry.get_tool 取用，否则缺失 tool 级事件）"
                        )
        except Exception:
            pass
    return violations


# ---------------------------------------------------------------------------
# S1/S3 观测架构不变量（plan-observability-global-remediation-2026-09-29.md）：
# L-3：观测 init（init_tracing/init_otel）只允许出现在应用装配点（main/server）
#      与过渡门面，业务模块禁止私起——防止再长出第二个状态机（R6 根因）。
# L-1：禁止对上下文管理器手动 .__enter__()/.__exit__()——真 OTel（api≥1.27）
#      的 CM 生命周期与 SSE/后台任务跨 asyncio 任务边界不安全（R4/R8 根因，
#      NoOp 替身 __getattr__ 兜底使其在关闭态隐形）。
# ---------------------------------------------------------------------------
_INIT_PATTERN = re.compile(r"(?<!def )\b(?:init_tracing)\s*\(")
_INIT_WHITELIST = (
    "applications/agent_server/main.py",
    "applications/knowledge-service/knowledge_service/main.py",
    "applications/agent_federation/api/server.py",
    "applications/knowledge-service/eval/",  # 评测入口脚本（非服务进程，装配点等价）
    # 门面 otel.py 已退役（观测方案 §12，2026-09-30）：kernel 直调后 init_tracing 仅剩装配点。
    # exhibition 装配薄封装：无本地状态、委托 kernel，由其 server.py:59 装配点调用。
    "applications/exhibition-agent/exhibition_agent/observability/otel.py",
    # 阶段2 #12（2026-10-16）：补齐的两服务装配点。二者此前 0 装配 ⇒ 6/6 覆盖靠 L-5 存在性门禁兜住。
    # nl2sql 放 create_app 而非 lifespan：provider 必须先于 lifespan 内的模型/连接构造。
    "applications/kefu-service/kefu_agent/__main__.py",
    "applications/nl2sql-service/nl2sql_service/api/server.py",
)

# L-5 的平台服务清单：枚举必须与此**逐个名字相符**（防目录改名/新增未登记导致门禁静默失效）。
# 注意不能用 `applications/*/pyproject.toml` 当判据——agent_server 是根 workspace 成员
# （根 pyproject `packages = ["applications/agent_server"]`），自身无 pyproject.toml。
_PLATFORM_APPS = frozenset(
    {
        "agent_server",
        "agent_federation",
        "kefu-service",
        "nl2sql-service",
        "knowledge-service",
        "exhibition-agent",
    }
)

# P13（阶段2 #11，2026-10-16）：身份门卫**按服务登记它用的是哪一套实现**。
# 结构 = {服务名: (归属, 说明, 命中正则)}。按名字逐个比对而非全局扫模式：
# 某服务换实现 ⇒ 本条报红，必须**有意识地改这张表**（收敛 fork 时就是一次显式记账），
# 避免出现「门禁绿着但 6/6 其实是三套互不相干的实现」这种无法审计的口径。
# 归属取值：``shared`` = agent-runtime 的共享实现；``fork:<模块>`` = 该服务自带实现（在册债）。
# 正则一律取**调用形**（`名字(`，与 _INIT_PATTERN 同写法）：2026-10-16 的变异反证抓到，
# 只匹配裸名字会被「import 了但没调用」蒙过——而那正是本条要防的漏装形状。
_IDENTITY_ASSEMBLY: dict[str, tuple[str, str, re.Pattern]] = {
    "agent_server": (
        "shared",
        "main.py 直接 add_middleware(IdentityMiddleware)（比 #11 早，工厂无法承载：core ↛ runtime）",
        re.compile(r"(?<!def )\badd_middleware\s*\(\s*IdentityMiddleware\b"),
    ),
    "agent_federation": (
        "shared",
        "经 api/identity_bridge.mount_identity_middleware 挂共享中间件（独立头 X-Tenant-JWT）",
        re.compile(r"(?<!def )\bmount_identity_middleware\s*\("),
    ),
    "kefu-service": (
        "shared",
        "mount_identity_gate（2026-10-16 接入，observe 档）",
        re.compile(r"(?<!def )\bmount_identity_gate\s*\("),
    ),
    "nl2sql-service": (
        "shared",
        "mount_identity_gate（2026-10-16 接入，observe 档）",
        re.compile(r"(?<!def )\bmount_identity_gate\s*\("),
    ),
    "knowledge-service": (
        "fork:tenant_identity",
        "自带 TenantHeaderMiddleware（零依赖 agent-runtime）⇒ 收敛待拍板，见 plan-identity-gate-6of6 §5.1",
        re.compile(r"(?<!def )\badd_middleware\s*\(\s*TenantHeaderMiddleware\b"),
    ),
    "exhibition-agent": (
        "fork:execution_context_middleware",
        "自带 X-Execution-Context 解析，且是**逐端点调用**而非全局装配（DEV 档刻意不验签）"
        "⇒ 收敛与端点覆盖度均待拍板，见 plan-identity-gate-6of6 §5.1/§5.3",
        re.compile(r"(?<!def )\bresolve_execution_context\s*\("),
    ),
}

_MANUAL_CM_PATTERN = re.compile(r"\.__(?:enter|exit)__\s*\(")
_MANUAL_CM_WHITELIST: tuple[str, ...] = ()
# L-2（S2/S3）：禁止经 app.state 散点取用 tracer（R8/R12 土壤）——请求级 span 由
# TracingMiddleware 创建，业务层经 agent_core.tracing.current_span/record_request_attributes
# 取用；S2 迁移完成后白名单清零，新代码走散点即 CI 红。
_TRACER_STATE_PATTERN = re.compile(
    r"getattr\([^,)]*app\.state\s*,\s*[\"'](?:otel_)?tracer[\"']|app\.state\.(?:otel_)?tracer\b"
)
_TRACER_STATE_WHITELIST: tuple[str, ...] = ()


def _iter_prod_py():
    """遍历生产 py 文件（复用 _skipped_rel，与 P6/P7 同一套排除面）。"""
    for py_file in ROOT.rglob("*.py"):
        rel = py_file.relative_to(ROOT).as_posix()
        if _skipped_rel(rel):
            continue
        yield rel, py_file


def _is_code_line(line: str) -> bool:
    """过滤注释行与 rst 内联代码（``docstring 提及不算调用）。"""
    s = line.strip()
    return not (s.startswith("#") or "``" in s)


def _enumerate_platform_apps() -> set[str]:
    """枚举 `applications/` 下的平台服务目录名（L-5 与 P13 共用，单一实现）。

    判据是「含非测试 py 文件的直接子目录」，**不能用 `applications/*/pyproject.toml`**
    ——agent_server 是根 workspace 成员（根 pyproject `packages = ["applications/agent_server"]`），
    自身无 pyproject.toml，那样枚举只得 5 个（2026-10-16 实跑踩到）。
    """
    return {
        p.name
        for p in (ROOT / "applications").iterdir()
        if p.is_dir() and any(py for py in p.rglob("*.py") if "tests" not in py.parts)
    }


def check_init_scatter() -> list[str]:
    """L-3：观测 init 只允许在装配点/过渡门面出现（业务模块私起 init 即违规）。"""
    violations: list[str] = []
    for rel, py_file in _iter_prod_py():
        if not rel.startswith(("applications/", "packages/")):
            continue
        if any(rel == w or rel.startswith(w) for w in _INIT_WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if _INIT_PATTERN.search(line) and _is_code_line(line):
                    violations.append(
                        f"{rel}:{lineno}: {line.strip()}"
                        f"（观测 init 仅限装配点 main/server 与过渡门面，禁止业务模块私起第二状态机）"
                    )
        except Exception:
            pass
    return violations


def check_observability_assembly_coverage() -> list[str]:
    """L-5：观测装配**存在性**门禁（阶段2 #12，与 L-3 的禁止性互补）。

    L-3 只管「init 不许出现在装配点之外」，**没有任何规则管「每个服务都必须有 init」**
    ⇒ 漏装在 CI 里完全不可见：2026-10-16 实测 kefu-service / nl2sql-service 各 0 个装配点，
    而 roadmap #12 的判据原文正是「漏装即 CI 失败」。缺的这一半由本条补上。

    「一个 app」= `applications/` 下含 py 文件的直接子目录，并与下表**逐个名字比对**：
    只数数量会被"目录改名 / 新增服务未登记"骗过（2026-10-16 实跑即踩到：以
    `applications/*/pyproject.toml` 为判据会漏掉 agent_server——它是根 workspace 成员
    `packages = ["applications/agent_server"]`，自身无 pyproject.toml，枚举只得 5 个）。
    比对失败即违规 ⇒ 枚举失效不可能静默永绿。
    """
    apps = _enumerate_platform_apps()
    unknown = apps ^ _PLATFORM_APPS
    if unknown:
        return [
            f"L-5 自检失败：applications/ 枚举到 {sorted(apps)}，与已知 6 服务不符"
            f"（差集 {sorted(unknown)}）。目录改名/新增服务未登记/枚举失效都属此类 ⇒ "
            f"请同步更新 _PLATFORM_APPS，而不是放宽本条。"
        ]

    assembled: set[str] = set()
    for rel, py_file in _iter_prod_py():
        if not rel.startswith("applications/"):
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except Exception:  # pragma: no cover - 编码异常的文件不参与判定，交由 L-3 同面处理
            continue
        if any(_INIT_PATTERN.search(line) and _is_code_line(line) for line in text.splitlines()):
            assembled.add(rel.split("/")[1])

    return [
        f"applications/{a}: 无 init_tracing 装配点。"
        f"观测**默认关**也必须装——不装则 /health 无从上报、漏装不可见"
        f"（roadmap #12 判据「漏装即 CI 失败」；装配点须同时加入 _INIT_WHITELIST 以过 L-3）"
        for a in sorted(apps)
        if a not in assembled
    ]


def check_identity_assembly_coverage() -> list[str]:
    """P13：身份门卫装配**存在性 + 归属**门禁（阶段2 #11，2026-10-16；与 L-5 同族）。

    此前全仓**没有任何规则**管「每个服务是否装了身份门卫」——P12 管凭据外流、
    `check_retired_identity_helpers` 管退役函数名，都不是覆盖度 ⇒ 漏装在 CI 里完全不可见，
    而 roadmap #11 的判据原文正是「6/6 覆盖；门禁生效」。

    本条刻意**按服务查登记表取它自己的模式**，而不是拿一串模式全局扫：换实现 ⇒ 命不中 ⇒
    报红，于是「knowledge-service / exhibition-agent 从自带实现收敛到共享实现」必须
    经过一次有意识的改表（= 记账），不能静默发生。
    """
    apps = _enumerate_platform_apps()
    mismatch = apps ^ set(_IDENTITY_ASSEMBLY)
    if mismatch:
        return [
            f"P13 自检失败：applications/ 枚举到 {sorted(apps)}，与 _IDENTITY_ASSEMBLY 登记不符"
            f"（差集 {sorted(mismatch)}）。目录改名/新增服务未登记/枚举失效都属此类 ⇒ "
            f"请同步更新登记表并写清归属，而不是放宽本条。"
        ]

    assembled: set[str] = set()
    for rel, py_file in _iter_prod_py():
        if not rel.startswith("applications/"):
            continue
        app = rel.split("/")[1]
        _owner, _desc, pattern = _IDENTITY_ASSEMBLY[app]
        try:
            text = py_file.read_text(encoding="utf-8")
        except Exception:  # pragma: no cover - 编码异常的文件不参与判定（与 L-5 同面）
            continue
        if any(pattern.search(line) and _is_code_line(line) for line in text.splitlines()):
            assembled.add(app)

    return [
        f"applications/{app}: 无身份装配点。登记实现={_IDENTITY_ASSEMBLY[app][0]}"
        f"（{_IDENTITY_ASSEMBLY[app][1]}）⇒ 共享实现经 "
        f"agent_runtime.identity_assembly.mount_identity_gate(app, \"<服务名>\") 装配"
        f"（默认 observe 档，无凭据不改响应）；自带实现须在 _IDENTITY_ASSEMBLY 写清归属与理由"
        f"（roadmap #11 判据「6/6 覆盖；门禁生效」）"
        for app in sorted(apps)
        if app not in assembled
    ]


def check_manual_cm_lifecycle() -> list[str]:
    """L-1：禁止手动 .__enter__()/.__exit__()（CM 生命周期必须 with 配对，跨任务手动拆分配方=500）。"""
    violations: list[str] = []
    for rel, py_file in _iter_prod_py():
        if not rel.startswith(("applications/", "packages/")):
            continue
        if any(rel == w or rel.startswith(w) for w in _MANUAL_CM_WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if _MANUAL_CM_PATTERN.search(line) and _is_code_line(line):
                    violations.append(
                        f"{rel}:{lineno}: {line.strip()}"
                        f"（span/attach 上下文管理器必须 with 配对；手动 enter/exit 跨异步任务边界不安全）"
                    )
        except Exception:
            pass
    return violations


def check_tracer_state_scatter() -> list[str]:
    """L-2：禁止 app.state 取用 tracer 散点（应走中间件请求 span + current_span）。"""
    violations: list[str] = []
    for rel, py_file in _iter_prod_py():
        if not rel.startswith("applications/"):
            continue
        if any(rel == w or rel.startswith(w) for w in _TRACER_STATE_WHITELIST):
            continue
        try:
            for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), 1):
                if _TRACER_STATE_PATTERN.search(line) and _is_code_line(line):
                    violations.append(
                        f"{rel}:{lineno}: {line.strip()}"
                        f"（tracer 不得经 app.state 散点取用；请求级 span 由 TracingMiddleware 创建，"
                        f"业务属性经 agent_core.tracing.record_request_attributes 写入）"
                    )
        except Exception:
            pass
    return violations


# ---------------------------------------------------------------------------
# L-4（S3，依赖契约）：OTel/langfuse 可选依赖版本区间三处归一（R1/R2 防回归）。
# 背景：根 [otel]、agent-core [tracing] 两处 extras 与
# federation [observability] 的 langfuse 各自声明下界曾漂移（sdk>=1.20 vs >=1.24），
# 叠加 langfuse v2/v3 代际冲突导致 pip 必回溯。规则：
#   1) OTel 软导入面均在声明位有 extras（门面退役后 agent-runtime 无 otel 直导入，
#      声明位已摘；kernel 在 agent-core [tracing]，装配方在根 [otel]）；
#   2) 同一包在多处声明时下界版本必须一致；
#   3) agent-runtime 必须为 langfuse 软导入（tracing.py）声明 extras，且下界与
#      federation [observability] 一致（import 路径 v2→v3 迁移属 S4，见方案 §3.4）。
# ---------------------------------------------------------------------------
_OTEL_EXTRAS_SITES = (
    ("pyproject.toml", "otel"),
    ("packages/agent-core/pyproject.toml", "tracing"),
    ("packages/agent-runtime/pyproject.toml", "langfuse"),
    ("applications/agent_federation/pyproject.toml", "observability"),
    # exhibition 观测后端软依赖（llm_obs 懒导入）；S4 迁入，同受 langfuse 下界归一约束。
    ("applications/exhibition-agent/pyproject.toml", "langfuse"),
)
_OTEL_TRACKED_PKGS = (
    "opentelemetry-api",
    "opentelemetry-sdk",
    "opentelemetry-exporter-otlp",
    "langfuse",
    # langchain 顶层包是 langfuse.langchain 的导入前置（只用于读 __version__ 选 v1/v0
    # 分支），三处声明位漏其一就会在漏的那侧退化成"配了但不报"（2026-10-13 镜像内实测）。
    "langchain",
)


def _normalize_dep_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _otel_extras_candidate_sites() -> list[tuple[str, str]]:
    """派生"声明了被跟踪观测依赖的 extras 位"，补足 `_OTEL_EXTRAS_SITES` 手写表漏掉的包。

    实测漏掉的是 `applications/knowledge-service/pyproject.toml` 的 `[tracing]`：它声明
    `opentelemetry-api>=1.45.1` / `opentelemetry-sdk>=1.45.1`，与根 `[otel]`、agent-core
    `[tracing]` 是同一族软依赖，但 L-4 从不看它 ⇒ 那两处一旦改下界与其余三处回溯不兼容，
    门禁仍绿。判据按**内容**（该 extra 是否声明了 `_OTEL_TRACKED_PKGS` 里的包）而不是 extra
    名字：新起一个叫 `metrics` 的观测 extra 也该被查到。`_normalize_dep_name` 保证
    `langchain-core` 不会被当成 `langchain`（否则 nl2sql 的 `langchain-core>=0.3` 会误入）。
    手写表仍保留作**下限**：派生集合会随"声明消失"而缩小，光靠派生则删掉整个 `[observability]`
    反而变绿——那是 L-4 明确要报的红，必须由显式清单守住。
    """
    listing = _repo_file_listing()
    if listing is None:
        return []
    tracked = set(_OTEL_TRACKED_PKGS)
    sites: list[tuple[str, str]] = []
    for rel in listing:
        if not rel.endswith("pyproject.toml"):
            continue
        path = ROOT / rel
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, tomllib.TOMLDecodeError):
            continue  # 解析失败由 check_otel_extras_alignment 对必检位报红，这里不重复
        extras = (data.get("project") or {}).get("optional-dependencies") or {}
        for extra, reqs in extras.items():
            names = {
                _normalize_dep_name(re.split(r"[<>=!~;\[ ]", str(req), 1)[0])
                for req in (reqs or [])
            }
            if names & tracked:
                sites.append((rel, extra))
    return sites


def check_otel_extras_alignment() -> list[str]:
    """L-4：校验 OTel/langfuse extras 声明存在且多处下界一致。"""
    violations: list[str] = []
    declared: dict[str, list[tuple[str, str]]] = {}  # pkg -> [(site, lower)]
    required = set(_OTEL_EXTRAS_SITES)
    sites = sorted(required | set(_otel_extras_candidate_sites()))
    for rel, extra in sites:
        path = ROOT / rel
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError) as e:
            violations.append(f"{rel}: 无法解析（{e}）")
            continue
        deps = data.get("project", {}).get("optional-dependencies", {}).get(extra)
        site = f"{rel}[{extra}]"
        if deps is None:
            violations.append(f"{site}: extras 缺失（观测软依赖必须显式声明，见方案 §3.3 L-4）")
            continue
        for req in deps:
            name = _normalize_dep_name(re.split(r"[<>=!~;\[ ]", req, 1)[0])
            if name not in _OTEL_TRACKED_PKGS:
                continue
            m = re.search(r">=\s*([0-9][0-9a-zA-Z.]*)", req)
            lower = m.group(1) if m else "(无下界)"
            declared.setdefault(name, []).append((site, lower))

    for pkg, sites in sorted(declared.items()):
        lowers = {lower for _site, lower in sites}
        if len(lowers) > 1:
            detail = " vs ".join(f"{site}: >={lower}" for site, lower in sites)
            violations.append(f"'{pkg}' 下界不一致（{detail}）——归一到方案敲定版本，防组合解析回溯")
    return violations


# ---------------------------------------------------------------------------
# P11 架构不变量：GitHub Actions workflow 必须显式声明顶层 GITHUB_TOKEN 权限。
# 根因（CodeQL actions/missing-workflow-permissions）：未声明 permissions 的 job
# 会回落到组织/仓库级默认（常为读写），任何被引入的第三方 action 都能拿写权限。
# 判据只认顶层块：顶层声明由构造保证覆盖该 workflow 的全部 job，而 job 级声明
# 易漏且不可核（确需某 job 提升权限时在 job 级单独声明，顶层块仍不得省略）。
# 作用域仅仓库根 .github/workflows/：GitHub 只解析该目录，applications/** 下的
# 同名目录不会被 Actions 运行时加载，列入只会误伤占位文件。
# ---------------------------------------------------------------------------
_WORKFLOW_DIR_REL = ".github/workflows"


def _workflow_permission_violation(text: str) -> str | None:
    """单个 workflow 文本的权限判定：违规返回原因，合规返回 ``None``。"""
    lines = text.splitlines()
    idx = None
    for i, line in enumerate(lines):
        if line.startswith("permissions:"):
            idx = i
            break
    if idx is None:
        return "缺顶层 permissions: 块（GITHUB_TOKEN 权限未限制）"
    value = lines[idx].split(":", 1)[1].strip()
    if value == "write-all":
        return "顶层 permissions 取值为 write-all（等于放开全部作用域）"
    if value in ("", "{}", "null", "~"):
        # 块式声明：必须至少有一个缩进的子作用域
        for nxt in lines[idx + 1:]:
            if not nxt.strip() or nxt.strip().startswith("#"):
                continue
            if nxt[:1] in (" ", "\t"):
                return None
            break
        return "顶层 permissions: 为空块（未声明任何作用域）"
    return None


def check_workflow_permissions() -> list[str]:
    """根 workflow 必须带顶层 permissions 块；返回违规描述列表。"""
    workflow_dir = ROOT / _WORKFLOW_DIR_REL
    if not workflow_dir.is_dir():
        # fail-closed：目录被搬走也不能静默放行，否则本门禁退化为约定
        return [f"{_WORKFLOW_DIR_REL}/ 不存在（workflow 目录被移动？请同步修正本门禁作用域）"]
    violations: list[str] = []
    for wf in sorted(workflow_dir.glob("*.yml")) + sorted(workflow_dir.glob("*.yaml")):
        rel = wf.relative_to(ROOT).as_posix()
        try:
            text = wf.read_text(encoding="utf-8")
        except OSError as exc:  # 读不到就是违规，不等于通过
            violations.append(f"{rel}: 无法读取（{exc}）")
            continue
        reason = _workflow_permission_violation(text)
        if reason:
            violations.append(f"{rel}: {reason}")
    return violations


# ---------------------------------------------------------------------------
# P12 架构不变量：绑定凭据校验依赖的形参值，不得作为任何调用的实参外流。
# 根因（**人工语义审计发现，CodeQL 未报**）：``agent_server/api/session_router.py``
# 曾写 ``operator = api_key or "default"`` 再 ``revert(operator, ...)``，把
# ``verify_api_key`` 的**返回值（入站头原文，不是摘要）**当审计主体写进
# ``revert_audit.operator`` 与日志 ⇒ 部署密钥被持久化进审计痕迹。
# 为何扫不出来：CodeQL ``py/clear-text-logging-sensitive-data`` 要靠数据流把值分类
# 为 secret，而这里是凭据经跨模块形参（app → runtime）传出去的，未被接到流上
# ⇒「未报出 ≠ 不存在」，本不变量补的正是这段盲区。
# 判据（AST，作用域 ``applications/**``）：凡函数形参的默认值为
# ``Depends(<在册凭据依赖>)``（或 ``Security(...)``）者，该形参名不得作为**任何
# Call 的实参**（位置或关键字）出现在函数体内（含内层闭包）。违规即 CI 失败。
# 已知局限（**不得当作完备门禁**，也不得在汇报里声称“凭据不入审计已有全局完备门禁”）：
#   1) 名匹配抓不到「先赋给别名/属性再传」的间接流（本项缺陷本身就是人工发现的）；
#   2) 抓不到 ``return`` / 写入模块状态等其它外流形状；
#   3) kernel 内部对凭据的处理属 P6 地盘（那一层已无「凭据→摘要」实现）。
# ⇒ 定位是**防未来漂移的粗筛**，与 `tests/governance/test_audit_operator_principal.py`
# 的行为用例互补（AGENTS「三层齐备」的第三层）。不设白名单：同批清完两处死绑定后，
# 全仓违规数应为 0（给“绑了但没用”开后门就等于给下一次真用开后门）。
# ---------------------------------------------------------------------------
_CREDENTIAL_DEPS = ("verify_api_key",)
_INJECTION_MARKERS = ("Depends", "Security")
_CREDENTIAL_PARAM_SCOPE_PREFIX = "applications/"


def _is_credential_dep(default: ast.expr) -> bool:
    """默认值形如 ``Depends(verify_api_key)`` / ``Security(verify_api_key)`` 即凭据绑定。

    ``Depends(verify_api_key())`` 这一写法同样把返回值带进来 ⇒ 一并算。
    """
    if not isinstance(default, ast.Call) or not isinstance(default.func, ast.Name):
        return False
    if default.func.id not in _INJECTION_MARKERS:
        return False
    for value in (*default.args, *(kw.value for kw in default.keywords)):
        if isinstance(value, ast.Name) and value.id in _CREDENTIAL_DEPS:
            return True
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id in _CREDENTIAL_DEPS
        ):
            return True
    return False


def _credential_bound_params(node) -> set[str]:
    """该函数里被 ``Depends(凭据依赖)`` 绑定的形参名集合。"""
    a = node.args
    names: set[str] = set()
    positional = [*a.posonlyargs, *a.args]
    if a.defaults:
        offset = len(positional) - len(a.defaults)
        for i, default in enumerate(a.defaults):
            if _is_credential_dep(default) and positional[offset + i].arg:
                names.add(positional[offset + i].arg)
    for arg, default in zip(a.kwonlyargs, a.kw_defaults):
        if default is not None and _is_credential_dep(default):
            names.add(arg.arg)
    return names


def _credential_escape_lines(node, names: set[str]) -> list[tuple[int, str]]:
    """函数体内把 ``names`` 当实参传出的 ``(行号, 形参名)``。

    仅检查 ``node.body``：形参默认值里的 ``Depends(...)`` 本身不算外流。
    """
    if not names:
        return []
    hits: set[tuple[int, str]] = set()
    for stmt in node.body:
        for sub in ast.walk(stmt):
            if not isinstance(sub, ast.Call):
                continue
            for value in (*sub.args, *(kw.value for kw in sub.keywords)):
                if isinstance(value, ast.Name) and value.id in names:
                    hits.add((sub.lineno, value.id))
    return sorted(hits)


# ---------------------------------------------------------------------------
# P14 语义缓存单轨门禁（ADR-0013 C）：
#   ① valkey 客户端只能在 agent-runtime/cache/ 适配器内导入（禁止 app 层自建客户端，
#      否则又会出现两套 TTL/隔离/失效语义）；
#   ② CACHE_* 环境变量只允许 config.py 读取（禁止散点 os.getenv，历史缺陷正是
#      同一开关两套默认值 + 三处裸读）；
#   ③ Python 代码不得再读写 PG semantic_cache 表（迁移文件保留到 Stage 5 删表）；
#   ④ 生产清单禁止 CACHE_BACKEND=pg；agent-platform 清单必须显式 valkey + Secret 注入
#      VALKEY_URL（避免"清单没写、运行期回落"的静默分叉）。
#   ⑤ valkey-bundle 镜像坐标：**全部**引用位必须同一个 tag，且等于 _VALKEY_BUNDLE_PIN。
#      被检对象 = 手写三处（下限，删掉必检位的引用仍报红）∪ 按 git 清单派生的所有引用位；
#      初版只写死三处，实测漏掉三处真实引用（含本地栈与 Langfuse 栈，两处都会 ErrImagePull），
#      见 `_valkey_pin_candidate_sites` 的注记。
#   ⑥ 缓存后端只能在工厂构造：应用层出现 `ValkeySemanticCache(`/`DisabledSemanticCache(`
#      调用形即红。这条守的是"全局装配"那一层——AGENTS.md 要求横切关注点三层齐备
#      （单一实现 + 全局装配 + 强制门禁），① 只保证单一实现存在，并不保证大家用它。
# ---------------------------------------------------------------------------
# ⑤ 的 pin = valkey/valkey-bundle:9.1.2。**取证来源是真机，不是 git 标签列表。**
# 反例（我自己踩的，2026-10-26）：我曾用 GitHub 的 release/tag 列表（只到 9.0.1）推断
# "bundle 没发过 9.1.x ⇒ 现网上线即 ErrImagePull"，据此把六处坐标改成 9.0.1。该结论已被
# 测试机 <internal-node-01> 推翻：`lf-valkey` 容器用 `valkey/valkey-bundle:9.1.2` **健康运行 12 天**，
# 实例 `valkey_version:9.1.1`，`MODULE LIST` 里 `search ver=66049` ⇒ 按 (major<<16)|(minor<<8)|patch
# 解出 **1.2.1**。git 标签与 Docker 镜像标签是两个独立命名空间，前者不构成后者存在的证据。
# ⇒ 判"某镜像坐标在不在"只有两种合法取证：`docker images`/`docker inspect`（现场）或
#   registry API（本机房与本机都连不上 Docker Hub，curl 空返回，所以现场取证是唯一通路）。
# 该坐标的 L2 特性面已按真机逐项验到（CASESENSITIVE / DIALECT 2 / FT.INFO 的 state、
# hash_indexing_failures、num_docs / KNN `AS distance` / 键空间订阅），读数与出处记在
# ADR-0013 §9「真机取证」条；另按 1.0.2 源码核对过一版，两代措辞都进了自愈谓词与参数化用例。
# 升 pin 时这张清单要按新 ref 重取：特性可能在但**行号与报错措辞会漂移**，且分支文档
# 沉默不等于特性缺失（1.0 分支文档就没写 CASESENSITIVE，真去 grep 源码是有的）。
_VALKEY_BUNDLE_PIN = "valkey/valkey-bundle:9.1.2"
_VALKEY_IMAGE_REF = re.compile(r"valkey/valkey-bundle:[A-Za-z0-9._-]+")
# 派生扫描只收这些后缀（"可执行"= 会被容器/CI 真读的配置面）；*.md 故意排除。
_VALKEY_PIN_SCAN_SUFFIXES = frozenset({"yml", "yaml", "toml", "ini", "env", "sh", "py"})
_VALKEY_PIN_SITES = (
    ".github/workflows/agent-platform-ci.yml",
    "applications/agent_federation/docker-compose.yml",
)
_CACHE_ADAPTER_PREFIX = "packages/agent-runtime/agent_runtime/cache/"
_CACHE_ENV_ALLOWED = f"{_CACHE_ADAPTER_PREFIX}config.py"
_CACHE_MIGRATIONS_PREFIX = "packages/agent-runtime/agent_runtime/migrations/"
_CACHE_VALKEY_IMPORT = re.compile(r"^\s*(?:import\s+valkey\b|from\s+valkey\b)", re.MULTILINE)
# ⑥ 后端构造位只允许在工厂（`factory.get_cache`）。判据只认**调用形** `名字(`：
# 只 import 类名不算违规（测试与类型标注需要它）。docstring 里写成调用形会误报——
# 那是本仓 P 系列文本判据的既有代价，把说明写成"ValkeySemanticCache 类"即可。
_CACHE_BACKEND_CONSTRUCTION = re.compile(r"\b(?:ValkeySemanticCache|DisabledSemanticCache)\s*\(")
_CACHE_APP_PREFIX = "applications/"
_CACHE_BARE_ENV = re.compile(
    r"(?:os\.getenv|os\.environ\.get)\(\s*[\"']CACHE_[A-Z0-9_]*[\"']"
)
_CACHE_PG_SQL = re.compile(
    r"\b(?:FROM|INTO|UPDATE|TABLE(?:\s+IF\s+(?:NOT\s+)?EXISTS)?)\s+semantic_cache\b",
    re.IGNORECASE,
)
_CACHE_MANIFEST_PG = re.compile(r"CACHE_BACKEND\s*[:=]\s*[\"']?pg\b", re.IGNORECASE)
# k8s env 条目形状：- name: CACHE_BACKEND 换行 value: "pg"（前导 ``-`` 允许缺省，
# 兼容缩进列表里的裸 name: 片段，避免只认一种书写形状而漏判）
_CACHE_MANIFEST_PG_ENV = re.compile(
    r"(?:-\s*)?name:\s*CACHE_BACKEND\s*\n\s*value:\s*[\"']?pg[\"']?\s*$",
    re.MULTILINE | re.IGNORECASE,
)


def _cache_py_violation(rel: str, text: str) -> list[str]:
    """单文件判定（抽出以便正反例单测）。"""
    violations: list[str] = []
    if _CACHE_VALKEY_IMPORT.search(text) and not rel.startswith(_CACHE_ADAPTER_PREFIX):
        violations.append(
            f"{rel}: valkey 客户端只能在 {_CACHE_ADAPTER_PREFIX} 内导入"
            "（ADR-0013 C 单一实现；app 层自建客户端会复制隔离/TTL/失效语义）"
        )
    if _CACHE_BARE_ENV.search(text) and rel != _CACHE_ENV_ALLOWED:
        violations.append(
            f"{rel}: 裸读 CACHE_* 环境变量（统一经 agent_runtime.cache.config，"
            "禁止第二套默认值）"
        )
    if _CACHE_PG_SQL.search(text) and not rel.startswith(_CACHE_MIGRATIONS_PREFIX):
        violations.append(
            f"{rel}: 出现 PG semantic_cache 表 SQL（ADR-0013 C 已退役；"
            "迁移文件保留至 Stage 5 删表）"
        )
    if rel.startswith(_CACHE_APP_PREFIX) and _CACHE_BACKEND_CONSTRUCTION.search(text):
        violations.append(
            f"{rel}: 应用层直接构造缓存后端（必须经 agent_runtime.cache.get_cache）"
            "——工厂是唯一装配点：绕过它就拿不到 _BACKENDS 单例、close_cache 退出钩子"
            "与 /health 的 backend 读数，PII 写侧门禁虽在，但那份后端不在任何观测面上"
        )
    return violations


def _cache_manifest_violation(rel: str, text: str) -> list[str]:
    """生产清单判定：禁 pg + 关键清单必须显式 valkey 与 Secret 注入。

    只看非注释行：清单正文常写"禁止 CACHE_BACKEND=pg"这类说明，注释不是生效配置。
    """
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    violations: list[str] = []
    if _CACHE_MANIFEST_PG.search(code) or _CACHE_MANIFEST_PG_ENV.search(code):
        violations.append(f"{rel}: CACHE_BACKEND=pg 已退役（ADR-0013 C 只允许 valkey/disabled）")
    if rel == "deploy/k8s/20-agent-platform.yaml":
        if not re.search(
            r"-\s*name:\s*CACHE_BACKEND\s*\n\s*value:\s*[\"']valkey[\"']", code
        ):
            violations.append(
                f"{rel}: 生产清单必须显式 CACHE_BACKEND: \"valkey\"（不得依赖默认值）"
            )
        if not re.search(r"-\s*name:\s*VALKEY_URL\s*\n\s*valueFrom:", code):
            violations.append(
                f"{rel}: VALKEY_URL 必须从 Secret 注入（valueFrom.secretKeyRef）"
            )
    if rel == "docker-compose.yml" and not re.search(
        r"CACHE_BACKEND:\s*[\"']?valkey[\"']?\s*$", code, re.MULTILINE
    ):
        violations.append(f"{rel}: 开发/测试 compose 也必须 CACHE_BACKEND: valkey（单一轨道）")
    return violations


def _is_gitignored(rel: str) -> bool:
    """True 当该相对路径被 .gitignore 排除（故意不入库的脱敏资产）。

    P14 的两个子项依赖生产 Valkey 清单（deploy/k8s/15-valkey.yaml），该清单在公开镜像分支
    被 .gitignore 排除。若它"因被排除而缺失"就报红，会让公开镜像分支的 make lint 恒红——
    而它绿着却没真校验恰恰最危险（门禁早晚被人关掉）。故：资产缺失且被 gitignore 排除 ⇒
    视为预期的 skip 而非回归；资产缺失但**未被**排除（本应入库却丢了）⇒ 仍报红（真回归）。
    """
    try:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", rel],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        return proc.returncode == 0
    except (OSError, ValueError):
        return False


def check_cache_single_track() -> list[str]:
    """扫全仓 Python + 生产清单，落实 ADR-0013 C 的单轨不变量。"""
    violations: list[str] = []
    for rel, py_file in _iter_scanned_py_files():
        try:
            text = py_file.read_text(encoding="utf-8-sig")
        except (OSError, ValueError) as exc:
            violations.append(f"{rel}: 无法读取（{exc}）")
            continue
        violations.extend(_cache_py_violation(rel, text))

    manifests = [ROOT / "docker-compose.yml"]
    manifests.extend(sorted((ROOT / "deploy").rglob("*.y*ml")))
    for path in manifests:
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError) as exc:
            violations.append(f"{rel}: 无法读取（{exc}）")
            continue
        violations.extend(_cache_manifest_violation(rel, text))

    valkey_manifest = ROOT / "deploy" / "k8s" / "15-valkey.yaml"
    if not valkey_manifest.is_file():
        if not _is_gitignored("deploy/k8s/15-valkey.yaml"):
            violations.append("deploy/k8s/15-valkey.yaml 缺失（生产清单必须包含专用 Valkey）")
        else:
            print(
                "P14 skip：deploy/k8s/15-valkey.yaml 被 .gitignore 排除（脱敏资产），"
                "公开镜像分支不校验专用 Valkey 清单"
            )
    else:
        text = valkey_manifest.read_text(encoding="utf-8-sig")
        if "valkey/valkey-bundle" not in text:
            violations.append(
                "deploy/k8s/15-valkey.yaml: 必须使用 valkey-bundle 镜像（L2 依赖 Search 模块）"
            )
    violations.extend(_cache_bundle_pin_violations())
    return violations


def _valkey_pin_candidate_sites() -> list[str]:
    """从**版本控制清单**派生"可能承载镜像坐标"的入库文件，补足手写表覆盖不到的位。

    为什么必须派生而不是列举：`_VALKEY_PIN_SITES` 初版只列了三处，改 pin 时我以为"三处"就是
    全部，结果派生一跑就多捞出两处表外的镜像坐标位——
    `docker-compose.yml`（本地/开发栈，valkey 的 healthcheck 是 agent-platform 的 depends_on
    前置 ⇒ 镜像拉不到整套栈起不来）与 `deploy/observability/docker-compose.langfuse.yml`
    （valkey 是 langfuse 的 service_healthy 前置 ⇒ 整条观测链起不来）。
    "门禁自己数错了被检对象"是本仓反复复发的形状，所以这里不靠人记得加行。

    口径统一走 `_repo_file_listing()`（入库 ∪ 未跟踪未忽略；只取 `--cached` 会连"生产 Valkey
    清单本身还没入库"这一处都扫不到）。
    只收"可执行"后缀，`*.md` 一律排除：文档里的版本号是叙述，混进来门禁就变成措辞警察。
    取不到清单返回 []（调用方退回手写表）——这一票不 fail-closed 报红，因为脱离 git 的环境
    （容器里只有源码树）会把 P14 变成恒红；生产路径已由手写表覆盖，派生是"多加一层网"。
    """
    listing = _repo_file_listing()
    if listing is None:
        return []
    sites: list[str] = []
    for rel in listing:
        if not rel:
            continue
        name = rel.rsplit("/", 1)[-1]
        if "." not in name:
            continue
        if name.rsplit(".", 1)[-1].lower() not in _VALKEY_PIN_SCAN_SUFFIXES:
            continue
        if rel == "scripts/lint_architecture.py":
            # 本文件是 pin 的**定义处**不是使用处：把它扫进来等于"改一条注释会改变门禁行为"，
            # 自指没必要冒这个险。
            continue
        path = ROOT / rel
        if not path.is_file():
            continue
        if _VALKEY_IMAGE_REF.search(path.read_text(encoding="utf-8-sig", errors="replace")):
            sites.append(rel)
    return sites


def _cache_bundle_pin_violations(extra_sites: list[str] | None = None) -> list[str]:
    """⑤ valkey-bundle 坐标一致且等于实取过的 pin。

    扫描集合 = 三处必检位（CI service / 联邦 compose / 生产清单，缺一即红）
    ∪ 由 git 清单派生的全部"引用了 bundle 的可执行入库文件"（见 `_valkey_pin_candidate_sites`）。
    `extra_sites` 只为测试注入派生结果（临时目录里没有 git，派生恒空）；生产路径不传。
    不扫文档。真实缺陷是"从规划文档抄了个没发布过的 tag，多处一起错"，一致性本身防不住那次，
    所以 pin 旁边写死来源，改动时必须重新实取（见 _VALKEY_BUNDLE_PIN 上方注记）。
    """
    violations: list[str] = []
    required = set(_VALKEY_PIN_SITES)
    derived = set(extra_sites) if extra_sites is not None else set(_valkey_pin_candidate_sites())
    scanned = sorted(required | derived)
    for rel in scanned:
        path = ROOT / rel
        if not path.is_file():
            if rel in required and not _is_gitignored(rel):
                violations.append(f"{rel}: P14 要求的 bundle 引用位缺失")
            continue
        found = _VALKEY_IMAGE_REF.findall(path.read_text(encoding="utf-8-sig"))
        if not found:
            if rel in required:
                violations.append(f"{rel}: 未出现 {_VALKEY_BUNDLE_PIN.split(':')[0]} 引用")
            continue
        for ref in dict.fromkeys(found):
            if ref != _VALKEY_BUNDLE_PIN:
                violations.append(
                    f"{rel}: 镜像坐标 {ref} != 已实取的 {_VALKEY_BUNDLE_PIN}"
                    "（升 pin 需先按新 ref 重取 ADR-0013 §9「pin 的模块兼容性实取」那张清单）"
                )
    return violations


def check_credential_param_escape() -> list[str]:
    """扫 ``applications/**``：绑定凭据的形参值不得外流为实参（P12）。"""
    violations: list[str] = []
    for rel, py_file in _iter_scanned_py_files():
        if not rel.startswith(_CREDENTIAL_PARAM_SCOPE_PREFIX):
            continue
        try:
            # utf-8-sig：Python 源码加载器本身会剥 UTF-8 BOM（PEP 263）；若这里用 utf-8 读，
            # 一旦仓里混进 BOM 文件就会把它变成 U+FEFF 非法字符 ⇒ fail-closed 退化为「噪音必红」。
            # 语法真坏仍会报（走同一个 except 分支）。全仓 `.py` 的 BOM 已于 2026-10-16 清零
            # （原为 nl2sql_service/**/__init__.py 那 10 个，见 docs/TODO.md §5），此处保留
            # utf-8-sig 是**防再混入**，不是迁就现状。
            tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=rel)
        except (OSError, SyntaxError, ValueError) as exc:
            # fail-closed：读不到/解析不了不等于通过（与 P11 同一口径）
            violations.append(f"{rel}: 无法解析（{exc}）")
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            names = _credential_bound_params(node)
            for lineno, pname in _credential_escape_lines(node, names):
                violations.append(
                    f"{rel}:{lineno}: 凭据绑定形参 `{pname}` 的值被当作实参外流"
                    "（审计/日志/派生主体必须取服务端断言身份，见 lint P12）"
                )
    return violations


# ---------------------------------------------------------------------------
# P15 出站签名单入口「窄门禁」（方案 §8 P10=甲 / §7 lint 行 / §3 D11 ③）。
# 1b 只建这条门禁：单入口三层本体（agent-core ``build_internal_headers`` + 两应用
# 装配 + F20 九处发送方）属 1c，本批不碰。按 P10=甲，不钉 httpx 语法（语法上
# 不可区分），只钉签发符号的出现位。
# ---------------------------------------------------------------------------
_SIGN_SYMBOLS = frozenset({"sign_internal_header", "build_internal_headers"})

# 1b 棘轮基线 = 现状合法出现位（2 个定义 + 生产签发点）。
# 「为什么不绑 0」：本齿现在断言的是「不新增基线外的签发面」，**不是**「签发面已
# 收敛为一个」——后者是完整「出站签名单入口」改造（F20 九处 + 两应用装配点），
# 届时把本表收紧为「两个装配点 + agent-core 本体」。
# ❗ 2026-11-12 1c：+1 位 `applications/agent_server/capabilities.py` —— 问数出站
# 是 D11 的 role 承载主链路，必须签 r；这是**收编前的登记**不是放松：任何第 7 位
# 仍报红（合成违规反证见 tests/governance/test_role_feature_gates.py），且 1c 完整
# 单入口收编时本表要收紧而非继续扩。显式清单作**下限**保留（删掉任一必检位仍报红，
# 与 :960-961 / :1327-1328 的 L-4/P14 派生纪律同族）；无 git / 新克隆的环境靠这张表
# 也能复跑，不会恒红 ⇒ 门禁不会被下一轮关掉。
# ❗ 2026-11-12 批 2a：+1 位 `applications/agent_server/api/kb_router.py` —— 网关→KS
# 的新信任边界（D7 代理转发 + 方案补记 9 拍板：PATCH /kb/{id}/status 的 KS 上游为
# 新建 /reimport 入口）。role 刻意不签（KS fork 二元组验签「带而不用」，签无消费者
# 的键 = 无主契约面）。同为收编前的登记：任何第 8 位仍报红；1c 完整收编时收紧。
# ❗ 2026-11-17 多知识库：+1 位 `scripts/reimport_kb_to_milvus.py` —— 存量 PUBLISHED
# 文档重灌运维脚本，要向 KS /documents 与 /reimport 发内部请求，必须签 X-Internal-Tenant
# （KS 侧只认签名头断言、不收表单租户），与 kb_router.py 的代理出站同形。role 仍不签，
# 理由同上。本位是收编前登记：1c 完整单入口收编时本表收紧，不继续无条件扩。
_SIGN_SITE_ALLOWED = frozenset({
    "packages/agent-core/agent_core/internal_header.py",
    "packages/agent-runtime/agent_runtime/identity.py",
    "applications/agent_server/api/sql_router.py",
    "applications/agent_federation/tools/knowledge_tools.py",
    "applications/agent_federation/agent/async_subagents.py",
    "applications/agent_server/capabilities.py",
    "applications/agent_server/api/kb_router.py",
    # G3 刀 3 数据源代理：与 sql_router 同形，X-Internal-Tenant 签名头转发（role 不签）
    "applications/agent_server/api/datasources_router.py",
    # 2026-12-02 摘除 scripts/reimport_kb_to_milvus.py：该脚本已改纯 pymilvus 直连搬切片、
    # 不发出站 HTTP、不签名；此前登记（2026-11-17 称必须签 X-Internal-Tenant）已与代码脱节。
    # P15 要求登记位真有签发符号；无出站面则不应登记为必检签发位（plan-p8-p15-lint-root-2026-12-02）。
})


def _sign_symbol_sites(tree: ast.AST) -> list[int]:
    """签发符号被定义或调用的行号（AST 口径：注释 / docstring 提及不算）。"""
    lines: list[int] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in _SIGN_SYMBOLS:
                lines.append(node.lineno)
        elif isinstance(node, ast.Call):
            func = node.func
            name = (
                func.id if isinstance(func, ast.Name)
                else func.attr if isinstance(func, ast.Attribute)
                else None
            )
            if name in _SIGN_SYMBOLS:
                lines.append(node.lineno)
    return sorted(set(lines))


def _sign_site_scan() -> tuple[int, int, dict[str, list[int]], list[str]]:
    """返回 (扫描文件数, 符号命中数, 命中文件→行号, 解析错误)。

    拆出来供反例单测断言「真面参与判决」：只断言 ``check_*() == []`` 会把
    「扫不到对象所以绿」读成「已验」（AGENTS.md 硬规矩 #8）。
    """
    scanned = 0
    hits = 0
    found: dict[str, list[int]] = {}
    errors: list[str] = []
    for rel, py_file in _iter_scanned_py_files():
        scanned += 1
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=rel)
        except (OSError, SyntaxError, ValueError) as exc:
            errors.append(f"{rel}: 无法解析（{exc}）")
            continue
        sites = _sign_symbol_sites(tree)
        if sites:
            found[rel] = sites
            hits += len(sites)
    return scanned, hits, found, errors


def check_internal_header_sign_sites() -> list[str]:
    """P15：签发符号只准出现在基线登记的位；新增位 = 新签发面 = 报红。"""
    scanned, hits, found, errors = _sign_site_scan()
    violations = list(errors)
    for rel, linenos in sorted(found.items()):
        if rel in _SIGN_SITE_ALLOWED:
            continue
        for lineno in linenos:
            violations.append(
                f"{rel}:{lineno}: 签发符号出现在 P15 基线外——出站签名单入口收编属 1c/D11，"
                "不得另起第二个签发面（新增合法位须先改方案 §7 与本表，并写明理由）"
            )
    for rel in sorted(_SIGN_SITE_ALLOWED - set(found)):
        violations.append(f"{rel}: P15 必检签发位缺失（显式清单是下限，删掉必红）")
    if scanned == 0 or hits == 0:
        violations.append(
            "<<< SIGN-SITE-UNPARSED 扫描面为空 / 签发符号零命中：量具瞎不等于账面被抓，"
            "不得默默报绿（AGENTS.md 硬规矩 #7/#8）"
        )
    return violations


# ---------------------------------------------------------------------------
# P16「本轮不接线」机检（方案 §6 R2 改写后的形状 / §7 lint 行 / N7）。
# capability 级权限过滤的接线点是两个应用装配层，不是 runtime 内部；本齿把「没接线」
# 写成齿，防「接上权限引擎」被下一轮读成已具备。
# ---------------------------------------------------------------------------
_NO_WIRING_SCOPE = (
    "applications/agent_server/capabilities.py",
    "applications/agent_federation/planners/agentic_runtime_bridge.py",
    "packages/agent-runtime/agent_runtime/planner/execution_graph.py",
)
_PERMISSION_KWARGS = frozenset({"permissions", "caller_permissions"})


def _permission_wiring_lines(tree: ast.AST) -> list[tuple[int, str]]:
    """调用时真的传入权限集 = 接线；F19 在册的透传形状不算。

    排除两种既有形状：显式 ``None``，以及 ``caller_permissions=caller_permissions``
    同名形参逐层透传（默认 None，见 ``execution_graph.py:539/:574``）。函数定义里的
    形参声明也不算——那是「引擎在、声明面空」的本体，不是接线动作。
    """
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg not in _PERMISSION_KWARGS:
                continue
            value = kw.value
            if isinstance(value, ast.Constant) and value.value is None:
                continue
            if isinstance(value, ast.Name) and value.id == kw.arg:
                continue
            hits.append((node.lineno, kw.arg))
    return sorted(set(hits))


def check_capability_permission_no_wiring() -> list[str]:
    """P16：三处装配面不得出现权限集调用实参；接线须先改方案与本齿。"""
    violations: list[str] = []
    parsed = 0
    for rel in _NO_WIRING_SCOPE:
        path = ROOT / rel
        if not path.is_file():
            violations.append(f"{rel}: 无法解析（文件缺失）")
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=rel)
        except (OSError, SyntaxError, ValueError) as exc:
            violations.append(f"{rel}: 无法解析（{exc}）")
            continue
        parsed += 1
        for lineno, kwarg in _permission_wiring_lines(tree):
            violations.append(
                f"{rel}:{lineno}: 出现 `{kwarg}=` 权限集实参（R2：本轮不接线，N7 触发条件未到；"
                "接线须先改方案 §6 与本齿扫描面，不得静默启用）"
            )
    if parsed != len(_NO_WIRING_SCOPE):
        violations.append(
            f"<<< NO-WIRING-UNPARSED 三个装配面只解析到 {parsed}/{len(_NO_WIRING_SCOPE)}："
            "不投票的读数不是门禁（AGENTS.md 硬规矩 #8）"
        )
    return violations


# ---------------------------------------------------------------------------
# P17：富回答转换单一实现（plan-image-citation-e2e-2026-11-23 §2.3/§2.5）
#
# 病根：图片/引用曾各端自己拼，散点转换导致富信息在 SSE 出口被丢。治本是「单一真相源
# （shared-schemas RichAnswer）+ 单一转换点（adapter）+ 白名单强制」。本门禁钉住后两条：
#   ① 生产代码里 ImageRef/Citation 的构造只允许在 adapter 一处；
#   ② adapter 构造 ImageRef 必须同时调用 is_allowed_image_url（白名单不可绕过）。
# 两个纯判定函数（_is_image_ref_construction / _rich_conversion_violation）是治理测试的
# 反证面：种植违规必须报红，真面必须过（见 tests/governance/test_rich_answer_gate.py）。
# ---------------------------------------------------------------------------

_RICH_ADAPTER_REL = "applications/agent_server/rich_answer_adapter.py"
_RICH_ROUTER_REL = "applications/agent_server/api/query_router.py"


def _is_image_ref_construction(line: str) -> bool:
    """识别 ``ImageRef(...)`` 构造调用；排除 class 定义本身。"""
    stripped = line.strip()
    if stripped.startswith("class ImageRef"):
        return False
    return bool(re.search(r"\bImageRef\s*\(", stripped))


def _rich_conversion_violation(rel: str, text: str) -> str | None:
    """P17 单行判定：返回违规说明或 None（测试文件跳过）。"""
    if "/tests/" in rel or rel.startswith("tests/") or rel.endswith("_test.py"):
        return None
    # 复用既有纪律（P6/P7）：注释行与 rst 内联 ``...`` 里的写法不算真实构造调用，
    # 否则本门禁自己的 docstring（`ImageRef(...)`）会被判成违规。
    has_ctor = any(
        _is_image_ref_construction(line) and _is_code_line(line)
        for line in text.splitlines()
    )
    if rel == _RICH_ADAPTER_REL:
        if has_ctor and "is_allowed_image_url" not in text:
            return f"{rel}: 构造 ImageRef 却未调用 is_allowed_image_url（白名单被绕过）"
        return None
    if rel == _RICH_ROUTER_REL:
        if has_ctor or re.search(r"\bCitation\s*\(", text):
            return f"{rel}: router 不得自行构造 ImageRef/Citation（单一转换点在 adapter）"
        return None
    if has_ctor:
        return f"{rel}: ImageRef 构造必须收敛到 {_RICH_ADAPTER_REL}"
    return None


def check_rich_answer_single_conversion() -> list[str]:
    """P17 扫描：富回答构造只在一处 + 白名单强制；adapter 缺失也算违规（fail-closed）。"""
    violations: list[str] = []
    adapter_seen = False
    for rel, py_file in _iter_prod_py():
        if rel == _RICH_ADAPTER_REL:
            adapter_seen = True
        try:
            text = py_file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        violation = _rich_conversion_violation(rel, text)
        if violation:
            violations.append(violation)
    if not adapter_seen:
        violations.append(f"<<< RICH-ADAPTER-MISSING 缺 {_RICH_ADAPTER_REL}：不投票的读数不是门禁")
    return violations


# ---------------------------------------------------------------------------
# P18：构建期 PyPI 源不得回退到慢源（plan-build-pypi-acceleration-2026-11-23）
#
# 反复踩坑：3 个 Dockerfile 曾各自硬编码清华源（容器实测 50–160kB/s，阿里云 19MB/s），
# 靠每次 --build-arg 覆盖 ⇒ 既慢又靠人记得（P2/P3 违规）。本门禁钉住：Dockerfile 的
# 默认 PIP 源只能是快源，禁止再出现 tuna.tsinghua。torch 本体可走 download.pytorch.org
# （阿里云无 +cpu 版），但必须 --no-deps + 传递依赖预装，否则依赖也从慢源拉。
# 纯判定函数 _dockerfile_source_violation 是治理测试的反证面（种植能咬、真面过）。
# ---------------------------------------------------------------------------

_SLOW_PIPY_HOST = "pypi.tuna.tsinghua.edu.cn"


def _dockerfile_source_violation(rel: str, text: str) -> str | None:
    """P18 纯判定：慢源 / torch 行无 --no-deps 即违规（注释行不算）。"""
    for line in text.splitlines():
        if not _is_code_line(line):
            continue
        if _SLOW_PIPY_HOST in line:
            return f"{rel}: 构建默认 PyPI 源不得为慢源 {_SLOW_PIPY_HOST}（改用阿里云，见 plan-build-pypi-acceleration）"
        # torch 可从 pytorch.org 拉本体，但必须 --no-deps（传递依赖已从快源预装），
        # 否则 pip 会把 networkx/sympy/... 也从慢源拉（部署期实测 30kB/s + 断连）。
        if "download.pytorch.org" in line and "--index-url" in line and "--no-deps" not in line:
            return f"{rel}: torch --index-url pytorch.org 必须带 --no-deps（传递依赖先从快源预装）"
    return None


def check_build_pypi_source() -> list[str]:
    """P18 扫描：Dockerfile + 入库构建配方层(scripts/deploy-recipe/) 不得含慢源；配方层必须在位。"""
    violations: list[str] = []
    build_env = ROOT / "scripts/deploy-recipe/build-env.sh"
    if not build_env.is_file():
        violations.append("<<< BUILD-ENV-MISSING 缺 scripts/deploy-recipe/build-env.sh：构建源无入库真相源，下个 agent 会再踩慢源")
    for path in ROOT.rglob("*"):
        is_dockerfile = path.name == "Dockerfile" or path.name.startswith("Dockerfile.")
        is_build_recipe = "scripts/deploy-recipe/" in path.as_posix().replace("\\", "/") and path.suffix == ".sh"
        if not (is_dockerfile or is_build_recipe):
            continue
        rel = path.relative_to(ROOT).as_posix()
        if _skipped_rel(rel):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        violation = _dockerfile_source_violation(rel, text)
        if violation:
            violations.append(violation)
    # 配方层必须指向快源（防止有人把 build-env.sh 默认改回慢源）
    if build_env.is_file():
        env_text = build_env.read_text(encoding="utf-8", errors="replace")
        if _SLOW_PIPY_HOST in "\n".join(
            line for line in env_text.splitlines() if _is_code_line(line)
        ):
            violations.append("scripts/deploy-recipe/build-env.sh: 默认 PyPI 源不得为慢源")
    return violations


# ---------------------------------------------------------------------------
# P19：意图/改写单一实现（plan-intent-rewrite-unified-management 刀 5，2026-11-30）
#
# 病根：改写散落三个服务、契约不同构，内核连协议都没有（rewritten_query 只是散落 state 键）。
# 层次 1 统一了协议 (agent_core/intent/rewrite.py::RewriteResult) + 三处薄适配器，算法零改动。
# 门禁钉住"新服务不得自建改写结果类型或改写算法函数"，必须收敛到内核协议/既有适配器。
# 白名单 = 内核协议 + 三处现有适配器 + app 侧第四处（intent_rewrite.py，层次2接线新增，
# review P2-8：它是 app 侧单一实现，产出内核 RewriteResult，不复制联邦/KS 算法）。
# ---------------------------------------------------------------------------

_REWRITE_PROTOCOL_REL = "packages/agent-core/agent_core/intent/rewrite.py"
_REWRITE_ALLOWED_RELS = frozenset({
    _REWRITE_PROTOCOL_REL,
    "applications/agent_federation/agent/rewrite/rewrite_node.py",
    "applications/knowledge-service/knowledge_service/query_process/agent/nodes/node_item_name_confirm.py",
    "applications/nl2sql-service/nl2sql_service/services/query_rewriter.py",
    "applications/agent_server/intent_rewrite.py",  # 层次2 app 侧单一实现（review P2-8 登记）
})
# 自建改写符号：新服务若定义这些，就是绕开内核协议另起一套
_REWRITE_OWN_SYMBOLS = re.compile(
    r"^\s*(class\s+RewriteResult\b|def\s+(rewrite_query|apply_inheritance|step_3_extract_info|rewrite_query_for_query)\s*\()",
    re.MULTILINE,
)


def _rewrite_single_impl_violation(rel: str, text: str) -> str | None:
    """P19 纯判定：白名单外不得自建改写结果类型 / 改写算法函数。"""
    if rel in _REWRITE_ALLOWED_RELS:
        return None
    m = _REWRITE_OWN_SYMBOLS.search(text)
    if m:
        return f"{rel}: 改写符号 {m.group(1)} 必须收敛到内核 {_REWRITE_PROTOCOL_REL} 或既有适配器（plan-intent-rewrite-unified-management）"
    return None


_STREAM_LIFECYCLE_DEF = re.compile(
    r"^\s*(?:async\s+def|def)\s+(?:_?guarded_task_stream|_?lifecycle_stream)\s*\("
)


def _stream_lifecycle_violations(root: Path) -> list[str]:
    violations: list[str] = []
    for py_file in root.rglob("*.py"):
        rel = py_file.relative_to(root).as_posix()
        if "/tests/" in rel or _skipped_rel(rel):
            continue
        if not rel.startswith("applications/") or "/api/" not in f"/{rel}":
            continue
        try:
            text = py_file.read_text(encoding="utf-8")
        except OSError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if _STREAM_LIFECYCLE_DEF.match(line):
                violations.append(
                    f"{rel}:{lineno}: {line.strip()}"
                    "（P20：SSE 生命周期只能由 agent_runtime.stream_lifecycle 单一实现）"
                )
    query_router = root / "applications/agent_server/api/query_router.py"
    if query_router.exists() and "from agent_runtime.stream_lifecycle import" not in query_router.read_text(encoding="utf-8"):
        violations.append(
            "applications/agent_server/api/query_router.py: 未装配 agent_runtime.stream_lifecycle"
        )
    return violations


def check_stream_lifecycle_single_implementation() -> list[str]:
    return _stream_lifecycle_violations(ROOT)


def check_rewrite_single_implementation() -> list[str]:
    """P19 扫描：协议/适配器必须在位；白名单外自建改写符号即违规（fail-closed）。"""
    violations: list[str] = []
    seen_protocol = False
    for rel, py_file in _iter_prod_py():
        if rel == _REWRITE_PROTOCOL_REL:
            seen_protocol = True
        try:
            text = py_file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        violation = _rewrite_single_impl_violation(rel, text)
        if violation:
            violations.append(violation)
    if not seen_protocol:
        violations.append(f"<<< REWRITE-PROTOCOL-MISSING 缺 {_REWRITE_PROTOCOL_REL}：不投票的读数不是门禁")
    return violations


def main() -> int:
    rc = 0
    v1 = check()
    if v1:
        print("P4-2 架构约束违反：registry.execute() 仅允许经 delegate() 调用")
        print("白名单文件外的直接调用：")
        for v in v1:
            print(f"  {v}")
        rc = 1
    else:
        print("P4-2 架构约束通过：无白名单外 registry.execute() 调用")

    v2 = check_fastapi_apps()
    if v2:
        print("P2 架构约束违反：生产 FastAPI app 必须经 agent_core build_api_app 创建（裸 FastAPI( 不允许）")
        print("白名单外的裸构造：")
        for v in v2:
            print(f"  {v}")
        rc = 1
    else:
        print("P2 架构约束通过：无白名单外裸 FastAPI() 构造")
    v2b = check_fastapi_telemetry()
    if v2b:
        print("R19 架构约束违反：非白名单 FastAPI() 必须显式声明 telemetry（防 ≥0.142 原生 telemetry 双 SERVER span / provider 覆盖）")
        print("缺 telemetry keyword 的构造点：")
        for v in v2b:
            print(f"  {v}")
        rc = 1
    else:
        print("R19 架构约束通过：所有 FastAPI() 构造点均显式声明 telemetry")
    v3 = check_toplevel_package_clashes()
    if v3:
        print("P5 架构约束违反：workspace 成员间顶层包名重复（editable .pth 全暴露，解析取决于安装顺序）")
        print("修复：重命名其中一方或将工具目录收进各自命名空间包（见 plan-workspace-toplevel-eval-disambiguation）：")
        for v in v3:
            print(f"  {v}")
        rc = 1
    else:
        print("P5 架构约束通过：无跨成员顶层包名冲突")
    v4 = check_bare_secret_hashing() + check_retired_identity_helpers()
    if v4:
        print("P6 架构约束违反：全仓不得再有「凭据 → 摘要」实现（DUP-1 / CodeQL py/weak-sensitive-data-hashing），")
        print("   B7b 已拆完三条链并删除 kernel 单一实现 ⇒ 白名单为空，旧入口名也不得加回来")
        print("对 api_key/secret 裸用 hashlib，或再现已退役身份派生入口名的站点：")
        for v in v4:
            print(f"  {v}")
        rc = 1
    else:
        print("P6 架构约束通过：无裸 hashlib 作用于密钥类标识，且已退役的「凭据→摘要」入口名零再现")
    v5 = check_manual_path_containment() + check_api_layer_path_io()
    if v5:
        print("P7 架构约束违反：路径 containment / 文件名净化 必须走 kernel 单一实现 agent_core.guardrails.fs（A 类 py/path-injection 根因）")
        print("白名单外手写 is_relative_to，或 api 层文件 I/O 未过 safe_join/resolve_within 护栏的站点：")
        for v in v5:
            print(f"  {v}")
        rc = 1
    else:
        print("P7 架构约束通过：无白名单外手写路径 containment，api 层文件 I/O 均经 kernel guardrails.fs")
    v6 = check_exception_echo_in_api_responses()
    if v6:
        print("P8 架构约束违反：对外响应体（HTTP JSON / SSE 帧）不得回显异常消息或堆栈（C 类 py/stack-trace-exposure 根因）")
        print("自行 catch 的出口请取 kernel 脱敏边界点：未捕获异常走 install_error_handlers，其余走 mask_exception_for_client（异常全貌只入服务端日志）：")
        for v in v6:
            print(f"  {v}")
        rc = 1
    else:
        print("P8 架构约束通过：HTTP/SSE 出口无异常消息/堆栈回显")
    v7 = check_tool_monitor_scatter()
    if v7:
        print("P9 架构约束违反：app 层禁止裸调 monitor.report_tool*（散点埋点）")
        print("修复：工具经 tool_registry.get_tool() 取用，outcome 语义经 ToolResult 返回承载：")
        for v in v7:
            print(f"  {v}")
        rc = 1
    else:
        print("P9 架构约束通过：无白名单外散点 tool 埋点")
    v8 = check_tool_direct_import()
    if v8:
        print("P10 架构约束违反：经 from tools.* import <@tool> 直引绕过 get_tool()（观测断点）")
        print("修复：统一经 tool_registry.get_tool() 取用：")
        for v in v8:
            print(f"  {v}")
        rc = 1
    else:
        print("P10 架构约束通过：无 @tool 直引旁路")
    v9 = check_workflow_permissions()
    if v9:
        print("P11 架构约束违反：workflow 必须显式声明顶层 permissions（GITHUB_TOKEN 最小权限）")
        print("修复：在 jobs: 之前加顶层块，只开该 workflow 实际需要的最小作用域（常规为 contents: read）：")
        for v in v9:
            print(f"  {v}")
        rc = 1
    else:
        print("P11 架构约束通过：所有根 workflow 均声明了顶层 permissions")
    v14 = check_credential_param_escape()
    if v14:
        print("P12 架构约束违反：绑定 ``Depends(verify_api_key)`` 的形参值不得作为实参外流（凭据不得进审计/日志/派生主体）")
        print("修复：审计主体取服务端断言身份（``server_tenant_id`` / ``server_user_id``）；若确不使返回值，形参改名 _auth 以保证签名级不留缺口：")
        for v in v14:
            print(f"  {v}")
        rc = 1
    else:
        print("P12 架构约束通过：无「凭据绑定形参值被当作实参外流」的站点")
    v10 = check_init_scatter()
    if v10:
        print("L-3 观测架构约束违反：init_tracing/init_otel 仅限装配点（main/server/过渡门面/eval 入口）调用")
        print("修复：接线收敛到应用启动装配点，业务模块经 get_tracer()/请求上下文取用（见 plan-observability-global-remediation）：")
        for v in v10:
            print(f"  {v}")
        rc = 1
    else:
        print("L-3 观测架构约束通过：观测 init 无业务模块私起")

    v15 = check_observability_assembly_coverage()
    if v15:
        print("L-5 观测装配覆盖违反：每个 applications/* 服务都必须有 init_tracing 装配点（漏装即 CI 失败，roadmap #12）")
        print("修复：在应用装配点（main.py / server.py 的 create_app，须早于 lifespan 内构造模型）调用 init_tracing(service_name=...)；"
              "默认关闭由 AGENT_CORE_TRACE_ENABLED / OTEL_EXPORTER_OTLP_ENDPOINT 决定，装配不改变运行行为：")
        for v in v15:
            print(f"  {v}")
        rc = 1
    else:
        print("L-5 观测装配覆盖通过：6/6 服务均有观测装配点")

    v16 = check_identity_assembly_coverage()
    if v16:
        print("P13 身份装配覆盖违反：每个 applications/* 服务都必须有身份门卫装配点（roadmap #11 判据「6/6 覆盖；门禁生效」）")
        print("修复：默认 observe 档不改变响应——在应用装配点调用 "
              "agent_runtime.identity_assembly.mount_identity_gate(app, \"<服务名>\")；"
              "自带实现的服务须在 _IDENTITY_ASSEMBLY 登记归属与理由（不得静默换实现）：")
        for v in v16:
            print(f"  {v}")
        rc = 1
    else:
        _owners = [v[0] for v in _IDENTITY_ASSEMBLY.values()]
        print(
            "P13 身份装配覆盖通过：6/6 服务均有身份门卫装配点"
            f"（shared {sum(o == 'shared' for o in _owners)} / "
            f"fork {sum(o != 'shared' for o in _owners)}，归属与在册债见 _IDENTITY_ASSEMBLY）"
        )

    v11 = check_manual_cm_lifecycle()
    if v11:
        print("L-1 观测架构约束违反：禁止手动 .__enter__()/.__exit__()（真 OTel 下 CM 跨任务拆分配方=500）")
        print("修复：with start_span(...)/with use_context(...) 标准形配对，或 start_span(context=)+finally end()：")
        for v in v11:
            print(f"  {v}")
        rc = 1
    else:
        print("L-1 观测架构约束通过：无手动 CM 生命周期拆分配对")

    v12 = check_tracer_state_scatter()
    if v12:
        print("L-2 观测架构约束违反：禁止经 app.state 散点取用 tracer（应走 TracingMiddleware 请求 span）")
        print("修复：业务属性经 agent_core.tracing.record_request_attributes / current_span 写入：")
        for v in v12:
            print(f"  {v}")
        rc = 1
    else:
        print("L-2 观测架构约束通过：无 app.state tracer 散点取用")

    v13 = check_otel_extras_alignment()
    if v13:
        print("L-4 依赖契约违反：OTel/langfuse extras 必须声明且多处下界一致（R1/R2 防回归）")
        print("修复：归一到方案敲定下界（见 plan-observability §3.3 L-4）：")
        for v in v13:
            print(f"  {v}")
        rc = 1
    else:
        print("L-4 依赖契约通过：OTel/langfuse extras 声明齐备且下界一致")

    v17 = check_cache_single_track()
    if v17:
        print("P14 语义缓存单轨违反（ADR-0013 C）：valkey 客户端/配置读取/PG 旧表/生产清单出现第二轨")
        print("修复：实现只在 agent_runtime/cache/，配置只经 cache/config.py，生产清单显式 CACHE_BACKEND=valkey：")
        for v in v17:
            print(f"  {v}")
        rc = 1
    else:
        print(
            "P14 语义缓存单轨通过：单一 Valkey 实现 + 配置单点 + PG 旧 SQL 零再现 + "
            "清单显式 valkey + bundle 镜像坐标一致（" + _VALKEY_BUNDLE_PIN + "）"
        )

    v18 = check_internal_header_sign_sites()
    if v18:
        print("P15 架构约束违反：出站签发符号只准出现在棘轮基线登记位（窄门禁，P10=甲）")
        print("修复：单入口三层收编属 1c/D11；新增合法位须先改方案 §7 与 _SIGN_SITE_ALLOWED 并写明理由：")
        for v in v18:
            print(f"  {v}")
        rc = 1
    else:
        print("P15 架构约束通过：签发符号零基线外出现位（基线为下限，见 _SIGN_SITE_ALLOWED 注记）")

    v19 = check_capability_permission_no_wiring()
    if v19:
        print("P16 架构约束违反：本轮不接线——三处装配面不得出现权限集调用实参（R2/N7）")
        print("修复：capability 级权限过滤须先改方案 §6 与本齿扫描面，不得静默启用：")
        for v in v19:
            print(f"  {v}")
        rc = 1
    else:
        print("P16 架构约束通过：三处装配面零权限集接线（F19 同名透传形状不算接线）")

    v20 = check_rich_answer_single_conversion()
    if v20:
        print("P17 架构约束违反：富回答构造必须单一实现（adapter）+ ImageRef 必经 URL 白名单（plan-image-citation-e2e）")
        for v in v20:
            print(f"  {v}")
        rc = 1
    else:
        print("P17 架构约束通过：富回答构造只在 adapter 一处，且 ImageRef 构造必经 is_allowed_image_url")

    v21 = check_build_pypi_source()
    if v21:
        print("P18 架构约束违反：Dockerfile + scripts/deploy-recipe/ 配方层不得回退慢源，且配方层须在位（plan-build-pypi-acceleration）")
        for v in v21:
            print(f"  {v}")
        rc = 1
    else:
        print("P18 架构约束通过：Dockerfile + scripts/deploy-recipe/ 配方层均非慢源，且配方层在位")

    v22 = check_rewrite_single_implementation()
    if v22:
        print("P19 架构约束违反：意图/改写必须收敛到内核协议 + 既有适配器（plan-intent-rewrite-unified-management）")
        for v in v22:
            print(f"  {v}")
        rc = 1
    else:
        print("P19 架构约束通过：改写协议/适配器在位，白名单外无自建改写符号")

    v23 = check_stream_lifecycle_single_implementation()
    if v23:
        print("P20 架构约束违反：SSE 生命周期必须由 agent_runtime.stream_lifecycle 单一实现")
        for v in v23:
            print(f"  {v}")
        rc = 1
    else:
        print("P20 架构约束通过：API 层零自建 SSE 生命周期外壳")
    return rc


if __name__ == "__main__":
    sys.exit(main())
