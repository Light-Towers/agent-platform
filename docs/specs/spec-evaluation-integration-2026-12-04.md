# Spec：Agent 评测集成层（Evaluation Integration）— 2026-12-04

> 类型：Spec（做什么 / 为什么 / 验收），对应 Plan `docs/plans/plan-evaluation-integration-2026-12-04.md` 与 ADR-0018。
> 状态：已实现并部署（2026-12-07，P0 最终 rev `c1ccd1881caec835c2e0842243c3a7e880f492c2`，镜像 `sha256:0314d6be...`；完整 golden E2E：12 success + 3 skipped，12 Score / 12 Trace，Gate=PASS）。
> P0 增强：本 Spec 的「结果可信性」由 `docs/plans/plan-evaluation-integrity-p0-2026-12-04.md`（v2）补齐；§6 记录已冻结的 P0-0 决策与本 Spec 的对齐关系。
> 历史证据：`8c37e3b5` / `fffe46fa` / 6-of-6 为 2026-12-04 的历史上线证据；P0 真环境放行读数见 P0 Plan §9.5。
> P1 增强：Baseline Regression / 版本化 / 真异步 / Profile 配置化 / 前端任务闭环已完成并部署（rev `c682731f`，镜像 `sha256:f37a5fce...`），详见 `docs/plans/plan-evaluation-regression-p1-2026-12-06.md` §9.1。

## 1. 问题

平台此前有五类分散的评测资产，但没有统一入口：根 `eval/` 只测路由函数，结果不绑版本；领域脚本各自维护 baseline；没有可追溯的失败样本视图；没有质量决策。用户改完 prompt、路由或知识库后无法用一次可复现实验回答"有没有退化"。

## 2. 用户与场景

系统只有 `admin` / `user` 两个角色；下列场景均为 admin 角色下的任务，不新增角色。

| 场景 | 用户要完成什么 |
|---|---|
| 评测执行 | 改完 prompt / 路由 / 检索配置 / 知识库后，一次可复现 run 拿到指标、失败样本与 baseline 差异 |
| 质量决策评审 | 评审某候选 rev 的质量决策记录，用于判断质量，**不替代发布审批** |
| 标注复核 | 只把 `approved` 且带 reviewer / reviewed_at 的样本纳入黄金集 |

## 3. 必须满足（验收口径）

1. **执行真实**：评估调用平台当前 Runtime（进程内 `plan/execute`），不另写执行引擎。
2. **副作用隔离**：评估不写会话、checkpointer、Memory、缓存；工具只允许声明只读 `effect_contract` 的 Capability。
3. **真值单源**：黄金集在 git；每次 Run 固化内容摘要（`dataset_sha256`）、样本数与顺序摘要，不依赖 Langfuse 托管数据集。
4. **结果可追溯**：每条 case 有 execution_id / trace_id；分数写 Langfuse Score metadata，平台用 PG 四表映射到 trace。
5. **质量可判定**：五态决策 PASS / FAIL / INCONCLUSIVE / ERROR / INCOMPLETE；样本不足或不可比时不得判 PASS。
6. **平台可见**：admin 能在页面看到任务列表、详情、失败样本、Trace 跳转与两次实验对比。
7. **CI 不受影响**：`make eval` 不依赖 Langfuse，退出码语义不变；CLI 与实验共用同一评分函数。
8. **保留期**：评估数据保留 3 个月，由平台侧清理；Langfuse OSS 无自动保留策略。
9. **启用受控**：`POST /evaluations` 仅在 `evaluation_enabled=True` 时暴露。当前部署态为 **`evaluation_enabled=True`（用户明确要求打开，非默认回退值）**；如需恢复默认关，是一行配置反转（见 `config.py` 注释与部署清单）。"默认关"是配置项初始设计值，不等于当前生产部署态。

## 4. 明确不做

- Agent 版本管理与发布审批；自动阻断发布。
- 平台内 Dataset CRUD 与 LLM 标注后台（Dataset 真值在 git，标注在 Langfuse）。
- LLM-as-a-Judge、Hosted Dataset、多 run 趋势图、trace 级租户属性（实测不可行）。
- 跨租户**联合**评估（一次 Run 跨多个租户取样）；租户隔离本身是 P0 必做项（见 §6），详情/样本/分数/门禁接口必须按 tenant 过滤。
- 自动删除超期数据（先人工 SOP，删除需审批）。

## 5. 验收证据

- 单测：评测相关 20/20 绿。
- CLI：`python eval/run_eval.py` 15/15、退出码 0。
- lint：全仓 ruff 与架构门禁绿；前端 lint / typecheck / tokens / UI / 事件门禁绿。
- 现网：`EVALUATION_ENABLED=True`、镜像 GIT_REV 一致、`/health` 正常、四表存在、`/evaluations` 路由已注册（401）。
- 全量测试：1209 passed / 34 skipped / 7 red；红项为 5 个外网超时与 2 个既有环境期望冲突，未消除、不宣称全绿。

## 6. P0-0 决策冻结对齐（由 Plan §1 同步）

> 来源：`docs/plans/plan-evaluation-integrity-p0-2026-12-04.md` §1，已冻结。本节只做 Spec 对齐，不引入新语义。

| 冻结决策 | 对 Spec 的影响 |
|---|---|
| Quality Profile：默认 `router_quality_profile`，Safety 不在此 Profile 必需指标内 | 评测默认语义为 **Router Quality PASS**，不得对外称完整 Agent 质量通过；完整 `full_agent_profile` 可要求 Safety 但本轮不实现评测器 |
| Safety Evaluator：本轮不建完整评测器；只定义 `safety_status` 接口与 Profile 开关 | `safety_status` = `PASS/FAIL/NOT_RUN/ERROR`；不得默认 `PASS`；router profile 中 `NOT_RUN` 不阻塞，`full_agent_profile` 中 `NOT_RUN` → INCONCLUSIVE |
| Run Status 与 Gate Status 分离 | Run 只反映 Agent 执行（COMPLETED/INCOMPLETE/ERROR）；外部 score 超时不改 Run，只让 `evidence_status=PARTIAL`、Gate=INCONCLUSIVE |
| Score Completeness：按 `Case × Metric` 精确关联校验 | 非仅数量比较；缺项 → INCONCLUSIVE，重复/错绑 → 数据完整性 ERROR |
| Metric 唯一键 `(run_id, case_id, name, metric_version)`；外部 `langfuse_score_id` 在 run 内唯一；Run Metric 独立表 | `evaluation_scores` 只存 Case Score（`case_id` 非空）；`evaluation_run_metrics` 只存 Run Metric（无 `case_id`） |
| ExecutionPolicy：缺失/不可验证时 Fail Closed，评测失败，不允许降级为生产模式 | 评测模式零 Memory/Cache/Session/Checkpoint 写入；Policy 丢失时评测 Run 进 ERROR，不静默降级 |
| Tenant Isolation：`run_id` 全局唯一 + `UNIQUE(tenant_id, id)`；所有子表 `(tenant_id, run_id)` 复合外键 | 详情/样本/分数/门禁接口统一 tenant 过滤；跨租户访问 404/统一拒绝 |
| Fingerprint：Run / Evaluator / Case 三层；规范化 JSON；禁止密钥进入 hash 输入 | 服务端生成三层指纹，忽略请求中的 `config_fingerprint`；metadata_snapshot 禁止含 API Key/Token/密码 |
| `evaluation_enabled=True`（用户明确要求打开） | 与 §3.9 一致，当前为已打开的部署态，修正注释与部署说明即可 |
| 分支：继续当前 `feat/evaluation-integration-2026-12-04` | 按提交粒度回滚，不另开分支 |
