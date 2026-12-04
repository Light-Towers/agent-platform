# ADR-0018: 评测基础设施选型——Langfuse 开源自托管作为实验与评分底座

- 状态：**已接受（Accepted，D1）——2026-12-04 用户批准「§8 按建议批准」**
- 日期：2026-12-04
- 来源：`docs/plans/plan-evaluation-integration-2026-12-04.md` §8 的 D-A 决策；该方案经独立 agent 评审与两轮 241 实测后提交拍板
- 关联：ADR-0013（单一实现 / 无自动切换的治理范式）、`docs/plans/plan-langfuse-wiring-2026-10-13.md`（trace 接线，本 ADR 不改）、`docs/plans/plan-observability-target-model-2026-10-14.md`（关联维度缺口）
- 边界：本 ADR 只记录「评估数据与实验基础设施」的选型；平台侧执行隔离、元数据绑定、质量门禁的决策仍以方案 §8 其余各项为准。**落盘本 ADR 未修改任何产品代码。**

## 1. 结论先行

**采纳 Langfuse OSS 自托管（现网 241，服务端 4.57.0）作为评测基础设施**：Dataset 真值留在 git，Langfuse 承载 **Experiment、Trace、Score**；Agent Platform 承载真实 Runtime 执行、运行元数据、质量门禁与发布流程衔接。

三条硬边界：

1. **不重复建设**：平台不自建 Dataset/Experiment/Score 存储，也不自研 LLM 评分平台；Dataset/Experiment 的具体数据由 Langfuse 管，门禁策略与黄金集真值在 git。
2. **执行统一**：评估必须调用平台当前真实 Runtime（进程内 `plan/execute`），不得另写评估专用执行引擎。
3. **归属以平台为准**：G5 实测确认 trace/observation 无法承载 `evaluation_run_id` / `tenant_id`；平台用 `score metadata + PG 映射 → trace_id` 建立归属，不依赖 Langfuse 的 `experiment_id` 过滤。

## 2. 为什么这么选

### 2.1 实测证据（2026-12-04，241）

| 判据 | 读数 |
|---|---|
| SDK / 服务端兼容 | 部署镜像内 `langfuse 5.3.0`，服务端 `/api/public/health` = `4.57.0`、`200` |
| Local Experiment | 2 条 synthetic case + Code Evaluator 跑通，Experiment ID `22fa6462d6a69ce5`，Trace/EVALUATOR observation/Score 落库；换容器进程后可读回 |
| 归属 | `scores.get_many(trace_id=...)` 查到对应 Score；`scores.get_many(experiment_id=...)` 返回 0 ⇒ 平台必须自建映射 |
| 幂等 | 同 `score_id + name + timestamp` 写两次只留 1 条；同 `score_id` 改 timestamp 未产生第二条 ⇒ 幂等以确定性 `score_id` 为准 |
| 元数据 | `run_experiment(metadata=...)`、OTel `span.set_attribute`、`start_as_current_observation(metadata=...)` 均无法让 run/case/tenant 出现在 observation 上；`Evaluation(metadata=...)` / `create_score(metadata=...)` 可查，但需 `fields="details"` |
| 许可 | web/worker 无 EE license 环境变量；项目 `agent-platform-126` 的 `retention_days=None` |
| 官方功能分界 | Datasets、Experiments via SDK/UI、Evaluation Scores、LLM-as-judge evaluators、Human Annotation 属 OSS 核心；Project-level RBAC、Audit Logs、Data retention policies 属 Enterprise |

### 2.2 方案对照

| 方案 | 结论 | 理由 |
|---|---|---|
| A. 维持现状脚本 | 否 | 根 `eval/` 只测路由函数，不测真实 Runtime；结果不绑版本，基线已过期 |
| B. 外部来稿全平台方案 | 否 | 依赖平台不存在的 Agent 版本/发布体系；CI 门禁将依赖外部服务 |
| C. git 黄金集 + Langfuse Hosted Dataset 镜像 | 条件回退 | 多一层同步与双重数据归属；仅在 Local Experiment 不可用、且 Hosted Dataset 实测可用时启用 |
| **D. git 黄金集 + Langfuse Local Experiment** | **采纳** | 真值单源、无需镜像、复用已部署服务；实测闭环成立 |
| LangSmith / Braintrust | 否 | 自托管为 Enterprise 附加项或托管优先，带来新凭据、新数据与计费面；不比已部署 Langfuse 多出本批需要的能力 |
| Arize Phoenix | 否 | Elastic License 2.0（非 OSI 批准）且需重做 OTel/OpenInference 插桩 |
| promptfoo / Ragas / DeepEval | 参考，不采用为底座 | 断言/指标口径可借鉴，但驱动不了本仓真实 Runtime；直接采用会形成第二份黄金集 |

## 3. 后果

### 3.1 正面

- 黄金集真值在 git，CI 门禁不依赖 Langfuse 可用性；实验结果仍可在 Langfuse UI 查看。
- 实验、评分、Trace 用已部署的开源能力，不引入新平台/新凭据/数据出境。
- Provider 接口 + Mock Provider 使上层不直接依赖 Langfuse SDK，未来可替换。

### 3.2 代价与约束

- Trace 上没有 run/tenant 属性；所有跨系统归属必须靠平台 PG 表 + score metadata，查询时需 `fields="details"`。
- `scores.get_many(experiment_id=...)` 不可用，实验结果汇总要走平台自己的 case↔trace↔score 映射。
- Langfuse OSS 没有审计日志、项目级 RBAC、自动保留策略：审计由平台落库；访问范围本期限定管理员 + 专用评估租户；数据清理靠人工/平台流程，`retention_days=None` 意味着不会自动过期。
- 本地实验仍会把输入/输出写入内网 Langfuse；需运维侧确认保留期限与访问控制。
- SDK 版本敏感：`run_experiment` 的 task 收到本地样本是 dict；`dataset_run_id` / `dataset_run_url` 已废弃，需用 `experiment_id` / `experiment_url`。

### 3.3 可逆性

- Provider 接口 + Mock 可替换后端；黄金集真值始终在 git，回退 C 不需迁移数据。
- 若 Local Experiment 与 Hosted Dataset Experiment 均不可用，暂停 D/C 实施，先解决 SDK/服务端兼容性，不把 C 当作无条件可行备选。

## 4. 复审触发条件

1. Langfuse SDK 或服务端升级后 Local Experiment / Score 写入任一实测不过。
2. 需要 Enterprise 能力（项目级 RBAC、审计日志、自动保留策略）成为硬需求。
3. 需要按租户开放 Langfuse 控制台，而单 project 边界无法满足。
4. 需要把评估结果作为自动阻断发布的 Release Gate（本 ADR 只覆盖质量决策）。
5. 15 条黄金集扩充后，统计口径或可比性规则需要重定。
