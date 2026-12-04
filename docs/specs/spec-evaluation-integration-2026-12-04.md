# Spec：Agent 评测集成层（Evaluation Integration）— 2026-12-04

> 类型：Spec（做什么 / 为什么 / 验收），对应 Plan `docs/plans/plan-evaluation-integration-2026-12-04.md` 与 ADR-0018。
> 状态：已实现并部署（2026-12-04，最终 rev `8c37e3b5`，镜像 `sha256:fffe46fa...`；现网 E2E 6/6 关联、PASS）。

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
9. **启用受控**：`evaluation_enabled` 默认关，打开后才暴露 `POST /evaluations`。

## 4. 明确不做

- Agent 版本管理与发布审批；自动阻断发布。
- 平台内 Dataset CRUD 与 LLM 标注后台（Dataset 真值在 git，标注在 Langfuse）。
- LLM-as-a-Judge、Hosted Dataset、多 run 趋势图、跨租户评估、trace 级租户属性（实测不可行）。
- 自动删除超期数据（先人工 SOP，删除需审批）。

## 5. 验收证据

- 单测：评测相关 20/20 绿。
- CLI：`python eval/run_eval.py` 15/15、退出码 0。
- lint：全仓 ruff 与架构门禁绿；前端 lint / typecheck / tokens / UI / 事件门禁绿。
- 现网：`EVALUATION_ENABLED=True`、镜像 GIT_REV 一致、`/health` 正常、四表存在、`/evaluations` 路由已注册（401）。
- 全量测试：1209 passed / 34 skipped / 7 red；红项为 5 个外网超时与 2 个既有环境期望冲突，未消除、不宣称全绿。
