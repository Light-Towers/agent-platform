# Agent Release Assurance V1 — 生产上线前只读检查清单（2026-12-18）

> 性质：上线门禁核对表。代码冻结（V1 FROZEN）不依赖本清单，但**生产部署前必须逐项执行并留证**。
> 所有命令均为只读，不修改数据；在目标环境（126/生产库）执行。
> 关联：`docs/plans/plan-agent-release-assurance-2026-12-17.md` §7.1。

## 已知待优化（不阻塞 V1，用户决定后续处理）

`agent-platform-ha-assembly`（装配门禁）在 HEAD `3db58cb6` 的运行 `50246200170` 因境外 GitHub Runner 拉 aliyun pip 源仅 70–80 kB/s、镜像构建超过 45 分钟 job 上限被取消，非功能失败。CI（50246177153）与 HA 真 PG（50246194825）在同一 HEAD 均 success。用户决定 **ha-assembly 暂不处理，后续有时间再优化**。可选优化方向（仅记录，不实施）：在 workflow 的 `docker compose build` 传 `--build-arg PIP_INDEX_URL=https://pypi.org/simple/` 使用 Runner 就近源（Dockerfile 已支持该 build-arg），或按需调整 job 超时。

## 检查 1：旧算法 `expected_case_ids_hash` 的历史 Run

V1 Coverage Validator 使用 `scoring.expected_case_ids_hash()`（规范化 JSON 数组）。旧算法为 `"|".join(sorted(ids))` 的 SHA-256，两者结果不同。旧 Run 若被 V1 复核会判 `expected_case_ids_hash mismatch`。

### 1.1 只读统计（Python，复用真实算法，避免 SQL 序列化差异）

```bash
cd /opt/agent-platform   # 生产 checkout 或容器挂载
uv run python - <<'PY'
import asyncio, hashlib, json
from agent_runtime.db import get_pool  # 或项目实际 pool 入口
from agent_server.evaluation.scoring import expected_case_ids_hash

async def main():
    pool = get_pool()
    async with pool.connection() as conn:
        cur = await conn.execute(
            "SELECT id, metadata_snapshot FROM evaluation_runs "
            "WHERE metadata_snapshot ? 'expected_case_ids' "
            "AND metadata_snapshot ? 'expected_case_ids_hash'"
        )
        rows = await cur.fetchall()
    old_ok = new_ok = neither = 0
    affected = []
    for run_id, meta in rows:
        if isinstance(meta, str):
            meta = json.loads(meta)
        ids = [str(x) for x in meta.get("expected_case_ids", [])]
        stored = str(meta.get("expected_case_ids_hash", ""))
        old = hashlib.sha256("|".join(sorted(ids)).encode()).hexdigest()
        new = expected_case_ids_hash(ids)
        if stored == old:
            old_ok += 1; affected.append(run_id)
        elif stored == new:
            new_ok += 1
        else:
            neither += 1; affected.append(run_id)
    print(f"total={len(rows)} old_algorithm={old_ok} new_algorithm={new_ok} neither={neither}")
    print("affected_run_ids=", affected[:50])

asyncio.run(main())
PY
```

### 1.2 判据与处置

- `old_algorithm > 0` 或 `neither > 0`：这些 Run 不可直接用于 V1 发布资格复核。
  - 若这些 Run 仍需复用：为 hash 增加算法版本标识并显式兼容（需独立 ADR），或**重新生成 Run**（推荐，不改已冻结的完成态快照）。
  - 若这些 Run 仅作历史归档、不参与发布：记录数量与 Run ID 清单即可，不阻塞。
- `new_algorithm == total`：通过，留证。

## 检查 2：是否存在执行过旧版 039 的持久化库

039 在分支开发期多次修改（曾修 up 重跑的 trigger 重复、函数解耦）。已执行旧版 039 的库可能出现 checksum 漂移或触发器缺失。

```sql
-- 2.1 迁移版本与 checksum
SELECT version, name, checksum, applied_at
FROM schema_migrations
WHERE version IN (38, 39, 40)
ORDER BY version;

-- 2.2 当前仓库 039/040 的文件 checksum（在 checkout 目录执行）
--   uv run python -c "from agent_runtime.migrations.base import discover; \
--     print([(m.version,m.checksum()) for m in discover() if m.version>=39])"
--   与 2.1 的 checksum 逐项比对；不一致即漂移。

-- 2.3 触发器实际状态
SELECT tgname, tgrelid::regclass AS relation, tgenabled
FROM pg_trigger
WHERE tgname IN (
  'trg_release_gates_terminal_immutable', 'trg_eval_case_immutable',
  'trg_eval_run_identity_immutable', 'trg_release_deployments_no_delete',
  'trg_releases_no_delete'
)
ORDER BY tgname;

-- 2.4 FK 级联状态（应全部为 RESTRICT，confdeltype='r'）
SELECT conrelid::regclass AS child, conname, confdeltype
FROM pg_constraint
WHERE contype='f' AND confdeltype='c'
  AND conrelid::regclass::text IN (
    'release_deployments','release_audit_events','quality_approvals',
    'release_gate_evidence','releases'
  );
```

判据：

- 2.1 中 38/39/40 均存在且 checksum 与 2.2 一致 → 通过；
- 2.3 五个触发器全部存在且 `tgenabled='O'` → 通过；
- 2.4 返回 **0 行** → 通过（无遗留 CASCADE）。
- 任一不满足：在**备份副本**上验证后再处理；禁止直接改写已执行 migration 文件，一律用 040+ 前向迁移。

## 检查 3：依赖安全（3 个 Critical）

2026-12-18 实测（默认分支 dependabot alerts）：

| # | CVE | 包 | 生态 | 作用域 | 状态 | 修复版本 |
|---|---|---|---|---|---|---|
| 263 | CVE-2026-137199 | cross-spawn | npm | development | open | 7.1.0 |
| 262 | CVE-2026-140097 | vite | npm | runtime | open | 8.3.7 |
| 261 | CVE-2026-140097 | vite | npm | development | open | 8.3.7 |

事实：本分支相对 main 的 16 个提交**未修改** `package.json` / `pnpm-lock.yaml` / `uv.lock` / `pyproject.toml`，三条均为默认分支既有的传递依赖告警，非本分支引入。

判据（生产部署前逐项确认并留证）：
- `cross-spawn`（development、传递依赖）：确认是否仅构建期可达、生产镜像是否含该包；
- `vite` runtime scope：确认生产运行时是否实际加载 vite（通常仅 dev server / build 期使用）；若生产镜像为构建产物静态托管，则 runtime 不可达；
- 若任一为运行时可达：升级到修复版本（vite 8.3.7 / cross-spawn 7.1.0）并重新跑 CI + 前端构建门禁；
- 若均不可达：记录可达性分析结论，作为风险接受（非 Gate PASS，不影响 V1 冻结）归档。

复查命令：
```bash
gh api repos/Light-Towers/agent-platform/dependabot/alerts \
  --jq "[.[] | select(.security_advisory.severity == \"critical\") | {number, cve: .security_advisory.cve_id, package: .dependency.package.name, scope: .dependency.scope, state, fix: .security_advisory.vulnerabilities[0].first_patched_version}]"
```

## 留证

每项检查记录：执行时间、执行人、环境标识、命令输出、判定结论，归档到本次发布的 release evidence。
