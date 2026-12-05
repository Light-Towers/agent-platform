# 评测集成部署与调试清单

> 适用范围：`Evaluation Integration`（T1–T10 及其后续修复）。
> 目标：把 2026-12-04 复盘中的"探针前置、覆盖层调试、最后再构建一次"固化成机制。
> 原则：不靠重建镜像调试；不为凑绿改测试；外部系统不可达时如实记录，不造绿。

## 1. 什么时候用

- **开工/每天首次联调**：跑环境基线 + 契约探针。
- **改了 Python 代码要验证**：先用覆盖层，再决定是否构建镜像。
- **准备上线**：按 §4 上线清单逐项打钩，任何一项不满足都不发版。
- **上线后**：按 §5 留证据。

## 2. 开工前：环境基线与契约探针

### 2.1 现场依赖基线（在控制面 126 执行）

```bash
bash eval/probes/probe_cluster.sh
```

预期：

- `agent-platform` / `nl2sql-service` / `postgres` Running。
- `ks-web`、`ks-milvus`、`ks-mongo`、`ks-neo4j`、valkey 全部 Ready。
- `knowledge-service-web` 的 EndpointSlice 中 endpoint `ready=true`。
- `skill_live_check` 依赖的主机（默认 `192.168.100.9:80`）可达；不可达时相关测试应保持失败，不 skip。

任何依赖不健康：先记为**环境债**，不要把它算进评测代码问题。

### 2.2 契约探针（在仓库根执行）

```bash
make eval-probe
```

| 探针 | 守什么 |
|---|---|
| `probe_langfuse.py` | SDK 版本、`scores.get_many(fields="details")` 可读回、score metadata 形状 |
| `probe_db_row_factory.py` | psycopg 真实行形状（可能是 tuple）、023 四表存在、`gate_decision` 第 21 列不丢 |
| `probe_execution_entry.py` | `build_chat_model()` 能真实调用，router 结构化输出路径可用 |

**先探针，再写代码**。任何"我以为 SDK/DB 会这样"的假设都必须由探针证实。

## 3. 调试：覆盖层优先（不要重建镜像）

适用场景：只改 Python 文件、需要现网依赖（Langfuse/PG/LLM）才能验证。

流程：

1. 把改动文件放到 Pod 的 `/tmp`（应用用户可写），例如：

   ```bash
   kubectl -n agent-platform cp <local.py> <pod>:/tmp/<module>_override.py
   ```

2. 在调试脚本里按文件路径加载，并注册到 `sys.modules`，**不碰 site-packages**：

   ```python
   spec = importlib.util.spec_from_file_location(
       "agent_server.evaluation.orchestrator", "/tmp/orchestrator.py"
   )
   module = importlib.util.module_from_spec(spec)
   sys.modules["agent_server.evaluation.orchestrator"] = module
   spec.loader.exec_module(module)
   ```

3. 跑最小复现（优先 1 条样本），确认问题分层：平台代码 / SDK 行为 / 外部依赖。
4. 验证通过后，清理 `/tmp` 覆盖文件。
5. **所有覆盖层 E2E 绿后，才做一次正式构建分发**。

红线：不得为了省步骤把临时覆盖文件当生产修复；不得在覆盖层未验证时反复 build/distribute。

## 4. 上线清单

### 4.1 代码与契约

- [ ] 全仓 `ruff check .` 绿
- [ ] `python scripts/lint_architecture.py` 绿
- [ ] `pytest tests -q` 跑完；红项逐条分类（代码债 / 环境债），不造绿
- [ ] 前端 `npm run lint && npm run typecheck && node web/scripts/check-*.mjs` 绿
- [ ] `make eval-probe` 全绿或有已登记的环境债

### 4.2 镜像内容（构建后、分发前）

- [ ] `docker run --rm agent-platform:dev sh -c "cat /srv/agent-platform/GIT_REV"`，回读与提交 sha 一致
- [ ] `langfuse.__version__` 与预期一致
- [ ] `/srv/agent-platform/eval/golden.jsonl`、`gate_policy.json` 存在且非空
- [ ] 构建只打变更镜像；registry 分发覆盖 125 / 126 / 241，两个 ref digest 一致

### 4.3 现网接口与页面

- [ ] `/health`：`langfuse_enabled/ready=true`、`langfuse_ui_url` 可见
- [ ] `/evaluations` 路由已注册（未带凭据 401，不是 404）
- [ ] 迁移 023 四表存在：`evaluation_runs/cases/scores/gate_results`
- [ ] 迁移 024 对象存在：`evaluation_runs.evidence_status`、`evaluation_cases.forensic_snapshot`、`evaluation_run_metrics` 表；`evaluation_scores` 唯一键为 `(run_id, case_id, name, metric_version)`，外部 Score ID 在 run 内非空唯一
- [ ] 024 up 前置检查（新唯一键比 023 严）：执行前只读查询确认存量没有重复 `(run_id, case_id, name, metric_version='')`；若有重复需先人工清理，不要靠改迁移绕过
- [ ] `eval/gate_policy.json` 的 `safety.required=false`：默认 `router_quality_profile` 不要求 Safety；`full_agent_profile` 由 Gate 的 `SAFETY_REQUIRED_PROFILES` 强制要求，与配置文件无关
- [ ] `list_runs.total` 来自独立 COUNT；详情/样本/分数/门禁端点带 tenant 过滤
- [ ] admin 侧边栏有「评估记录」入口；非 admin 不可见
- [ ] 列表列：短版本、数据集名+短摘要、中文状态、真实门禁决策、开始时间
- [ ] 详情/对比页能打开；样本 Trace 链接可点

### 4.4 E2E 门禁

- [ ] 真实 Run 跑完（不只用 mock）
- [ ] `linked_langfuse_scores` / `linked_langfuse_traces` 与 case 数一致（异步摄入用有界轮询，不伪造）
- [ ] 门禁决策符合预期；任何 PASS 都有完整证据链：`evidence_status=COMPLETE`、逐 Case×Metric Score 无缺失/重复/错绑、三层指纹可复现且不含密钥
- [ ] Safety=NOT_RUN 只在 `router_quality_profile` 下不阻塞；对外表述为「Router Quality PASS」
- [ ] 失败样本有可读异常文本
- [ ] 评分 metadata 含 `evaluation_run_id` / `evaluation_case_id`，`fields="details"` 可读回

## 5. 证据留档

每次上线在 `docs/plans/plan-evaluation-integration-2026-12-04.md` 追加一节，至少包含：

| 项 | 必填 |
|---|---|
| 提交 | 完整 sha |
| 镜像 | digest；registry 分发读数 |
| Pod | 名称、Ready、节点、imageID |
| E2E | run id、experiment id、case/score/trace 数、门禁决策 |
| 测试 | passed / skipped / failed；红项逐条归因 |
| 债 | 本轮新增/关闭的 issue 号 |

命名语义先写清：平台 execution_id、Langfuse trace id、score id 分别落在不同列；外部 ID 只从真实回查结果写入。
