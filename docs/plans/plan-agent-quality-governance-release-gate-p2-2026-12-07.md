# Plan：Agent Quality Governance & Release Gate（P2）— 2026-12-07

> 类型：Plan（怎么做 / 分几步 / 验收），对应
> `docs/plans/roadmap-agent-evaluation-2026-12-04.md` §4、P1 Plan
> `docs/plans/plan-evaluation-regression-p1-2026-12-06.md` 与 P0 Plan
> `docs/plans/plan-evaluation-integrity-p0-2026-12-04.md`。
> 状态：**方案 v3 + P2 Final Audit 2 完成本地审核、CI 与真环境复核；P2 正式冻结**。
> 当前基线：P0 与 P1 均已完成并部署验证；P2 Final Audit Fix rev `65435fcd` 已完成真环境复核并重新冻结。契约见 `docs/specs/spec-agent-quality-governance-2026-12-07.md`。

## 0. 结论与边界

P0 解决"一次评测的 PASS 是否可信"，P1 解决"两次 Run 的质量差异是否可比"。P2 只做一件事：

> **把已有的评测证据变成发布准入决策，并让该决策可审计、可复核、可追溯。**

P2 不重新设计评分器，不新增在线评测，不把发布执行器塞进 Evaluation 模块。

职责边界：

- Agent Runtime：执行。
- Observability：观察。
- Evaluation：验证。
- Quality Governance：汇总证据并做质量决策。
- Release Management：消费决策，执行发布或回滚。

P2 产物是**发布准入判决与证据链**，不是自动发布器。

## 1. P2-0：设计决策冻结（开工前）

| 决策项 | 推荐结论 | 理由 |
|---|---|---|
| 发布对象 | `git_rev + image_digest + profile + dataset_sha256 + evaluator_version` | 不虚构 Agent 语义版本；P1 已验证这套指纹可复现 |
| Release Gate 判决 | PASS / FAIL / INCONCLUSIVE / ERROR 四态 | 复用 P0 Gate 语义；不新增第五态 |
| 证据来源 | 只引用 P0/P1 已落库的 Run / Score / Metric / Gate / Compare 结果 | P2 不复制原始证据，只存引用与 hash |
| CI 触发 | PR 只跑静态 + 单测 + 前端 + 离线/replay；真实评测只在 release candidate 阶段执行一次 | 避免免费额度模型 key 被反复消耗 |
| Gate 粒度 | 每个 release candidate、每个 profile 一次 Gate 判决 | 与 P1 Profile 配置化对齐 |
| 发布执行 | Release Manager 消费 Gate；Evaluation 不直接 rollout | 避免评测模块越权 |
| 人工审批 | 只能对 PASS 做发布批准；FAIL/INCONCLUSIVE/ERROR 不得直接批准 | 风险接受必须显式留痕，但不伪造 Gate |
| 风险接受 | 允许 admin 对 INCONCLUSIVE 做"接受风险"例外，但必须写理由、审批人、证据引用，并在 Scorecard 标记 | 不把缺失证据伪装成 PASS |
| Scorecard | 由现有 Run / Gate / Compare 结果聚合，不引入新评分公式 | 防止 P2 变成第二套评测体系 |
| 多环境 | dev/staging/production 只比较已有 Run 快照；production 侧采样评测留 P3 | P2 不碰线上自动采样 |
| 回滚 | 本轮提供 Gate=FAIL 信号与证据包，不自动执行回滚 | Release Management 职责；避免越界 |
| 分支 | 继续当前 `feat/evaluation-integration-2026-12-04`，按提交粒度回滚 | 与 P0/P1 一致 |
| 开关 | `release_gate_enabled` 默认 False，部署态显式开启 | 发布准入默认不应静默生效 |
| Release Gate 幂等键 | `(tenant_id, release_id, profile, candidate_fingerprint)`；相同键重复请求返回既有 Gate，不新建记录；若关键证据引用变化则 409 | CI/CD 重试不能制造重复发布准入记录，也不能静默改写既有判决 |

## 2. 现状基线

### 2.1 已具备

- P0：Run / Case / Score / Run Metric / Gate 证据链，ExecutionPolicy Fail Closed，租户隔离，真 PG 024 验证。
- P1：dataset_version / evaluator_version / agent_version / image_digest / profile / is_baseline，异步任务，compare，paired regression，前端任务闭环。
- Gate：`router_quality_profile` 与 `full_agent_profile` 配置化；未知 Profile Fail Closed。
- Baseline：同一 `(dataset_sha256, evaluator_version, profile)` 只能有一个 active baseline。
- Compare：`GET /evaluations/compare` 可产出 `comparable` 与回归判决。
- 证据：P1 真环境 Run `72f14f407b624533adf9dca084f92606`，Gate PASS，baseline 与 compare PASS。

### 2.2 缺口

| 缺口 | 现状 |
|---|---|
| 发布候选没有质量判决对象 | 只有 Run 与 compare 结果，没有 release candidate 聚合 |
| 证据引用没有审计表 | Gate detail 里有 JSON，但不是独立可审计证据链 |
| 无质量评分卡 | 前端只有单 Run 详情与两次对比 |
| 无 CI/CD 准入接口 | 工作流无法拿到稳定 release gate id 与判决 |
| 无审批 / 风险接受记录 | 人工决策无法追溯 |
| 无多环境快照对比 | dev/staging/prod 结果没有统一视图 |

## 3. 目标架构

```
CI/CD 或 Release Manager
        ↓
Release Gate Service
        ├─ 选择 candidate run（staging 真实评测一次）
        ├─ 选择 active baseline
        ├─ 读取 P0 Gate + P1 Compare 结果
        ├─ 生成 release_gate 判决
        ├─ 固化 evidence refs + hash
        └─ 产出 Quality Scorecard
              ↓
Release Manager 消费判决 → 发布 / 阻断 / 风险接受审批
```

### 3.1 Release Gate 判决规则

| 情况 | 判决 |
|---|---|
| 必需 Run 缺失 / 证据不完整 | INCONCLUSIVE |
| 未知 Profile / 不可比 / baseline 缺失且策略要求 baseline | INCONCLUSIVE |
| P0 Gate=FAIL 或 P1 Compare=FAIL | FAIL |
| Evaluator / Provider / DB 异常 | ERROR |
| 全部必需 Gate PASS，证据齐全 | PASS |

### 3.1.1 Release Gate 与 Release Approval 状态分离

| 状态族 | 取值 | 回答的问题 |
|---|---|---|
| Release Gate | PASS / FAIL / INCONCLUSIVE / ERROR | 这个候选版本的**质量是否达标** |
| Release Approval | PENDING / APPROVED / REJECTED / ACCEPTED_WITH_RISK | 组织是否**批准发布** |

两者独立保存：

- 未产生 PASS Gate 时，审批可以是 PENDING / REJECTED，但不得是 APPROVED。
- `ACCEPTED_WITH_RISK` 只能记录在 Approval 状态中，**不得反向修改 Release Gate**。
- Release Manager 同时消费 Gate 与 Approval；Evaluation 模块不直接发布。

**重要：**

- 人工风险接受不能把 Gate 改成 PASS，只能产生 `approved_with_risk=true` 的发布决策。
- 任何 PASS 仍能回溯到 Run ID、Score ID、Metric ID、Gate ID、Compare ID、git rev、image digest。

## 4. 任务分解

### P2-0 决策冻结

- 冻结 §1 全部决策。
- 同步 Spec。
- 不写代码。

### P2-1 迁移 028：发布准入与评分卡数据模型

新增 `028_release_quality_governance.up/down.sql`。026 已用于 P1 审计修复，027 已用于 HA schema 修复，P2 不得占用。

`release_gates`：

- `id`, `tenant_id`
- `release_id`, `candidate_git_rev`, `image_digest`
- `profile`, `dataset_sha256`, `evaluator_version`
- `candidate_run_id`, `baseline_run_id`, `compare_result_id`
- `environment`, `deployment_id`, `deployment_timestamp`, `service_config_version`
- `decision`, `reasons JSONB`
- `created_at`, `decided_at`

`compare_result_id` 指向 `evaluation_gate_results` 中 `result_type='COMPARE'` 的记录，不是 Evaluation Run。

`release_gate_evidence`：

- `id`, `tenant_id`, `gate_id` FK
- `evidence_type`（RUN / SCORE / METRIC / RUN_GATE / COMPARE / POLICY / IMAGE / DEPLOYMENT）
- `evidence_table`, `evidence_id`, `evidence_hash`
- `created_at`
- 唯一键 `(gate_id, evidence_type, evidence_table, evidence_id)`

`quality_scorecards`：

- `id`, `tenant_id`
- `scope_key`, `environment`, `profile`
- `deployment_id`, `image_digest`, `service_config_version`
- `window_start`, `window_end`
- `snapshot JSONB`
- `source_run_ids JSONB`
- `computed_at`
- 唯一键 `(tenant_id, scope_key, environment, profile, window_start)`

`quality_approvals`：

- `id`, `tenant_id`, `gate_id` FK
- `actor`, `state`（PENDING / APPROVED / REJECTED / ACCEPTED_WITH_RISK）
- `reason`, `evidence_hash`, `created_at`

要求：

- `release_gate_evidence` / `quality_approvals` 使用 `(tenant_id, gate_id)` 复合外键；`quality_scorecards` 是租户级聚合快照，不带 `gate_id`，以 `(tenant_id, scope_key, environment, profile, window_start)` 唯一约束幂等。
- `evidence_table` 必须是白名单表；服务层在写入前校验 `evidence_id` 与 `tenant_id` 在源表中真实存在。
- `evidence_hash` 统一定义为：对证据对象做键排序、剔除密钥字段后的规范化 JSON 取 SHA-256。
- 环境身份不可只靠 `environment` 字符串；必须同时有 `deployment_id`、`deployment_timestamp`、`image_digest` 与服务配置版本。
- down 只回滚 028 本次新增对象，不影响 026/027。

### P2-2 服务层

- `create_release_gate()`：固化候选、证据引用与初始状态。
- `decide_release_gate()`：读取 P0/P1 结果，产出四态决策。
- `list_release_gates()` / `get_release_gate()`：带 tenant 过滤与真实 total。
- `record_approval()`：只记录审计，不修改 Gate 判决。
- `build_scorecard()`：从 Run / Gate / Compare 聚合，不新增评分公式。
- `list_scorecards()` / `get_scorecard()`。

### P2-3 Gate 聚合逻辑

- 从 candidate_run 取 P0 Gate。
- 从 compare_result 取 P1 回归判决。
- 检查 evidence refs 是否齐全。
- 检查 image digest 与 git rev 是否来自服务端部署证据。
- 产出 release decision 与 reasons。
- 不直接触发 rollout。

### P2-4 API 与 CI/CD 集成

新增端点：

- `POST /release-gates/evaluate`
- `GET /release-gates/{id}`
- `POST /release-gates/{id}/approve`
- `POST /release-gates/{id}/accept-risk`
- `GET /quality/scorecards`
- `GET /quality/trends`
- `GET /quality/environments/compare`

CI 规则：

- PR：静态检查 + 单测 + 前端门禁 + 离线/replay，禁止真实模型调用。
- release candidate：人工触发或 tag 触发，每个 candidate 每个 profile 只跑一次真实评测。
- 产出 `release_gate_id` 作为发布流水线准入证据。

### P2-5 前端

- Release Gate 详情页：候选版本、证据列表、判决、审批记录。
- Quality Scorecard 页：按 profile / environment 展示路由准确率、回归 delta、最近状态。
- 多环境对比页：dev / staging / production 快照对齐。
- 审批与风险接受入口只对 admin 可见。

### P2-6 审计与趋势

- 每次 Gate 判决固化证据 hash。
- Scorecard 支持按时间窗口查询。
- 趋势只展示已有数据，不预测、不自动告警。
- 风险预警留 P3，避免提前建设复杂规则引擎。

## 5. 验收矩阵

| 验收项 | 通过标准 |
|---|---|
| 数据模型 | 028 up/down 正确；复合外键、唯一键、evidence hash 验证通过 |
| 判决真实性 | 缺证据、不可比、未知 Profile 均不 PASS |
| 人工审批 | 不能把 FAIL/INCONCLUSIVE/ERROR 改成 Gate PASS |
| 风险接受 | 必须记录 actor / reason / evidence_hash，并在 Scorecard 标记 |
| CI 成本 | PR 阶段零真实模型调用；release candidate 阶段每 profile 一次 |
| Scorecard | 所有数值都能回溯到 Run / Gate / Compare ID |
| 多环境 | 只有 dataset/evaluator/profile 可比时才展示回归结论 |
| 租户隔离 | 跨租户访问 release gate / scorecard / approval 一律拒绝 |
| 发布职责 | P2 不调用 rollout，不修改部署资源 |
| 文档 | rev、镜像 digest、release_gate_id、E2E 证据真实留档 |

## 6. 故障注入

| 场景 | 预期 |
|---|---|
| candidate run 缺失 | INCONCLUSIVE |
| candidate evidence_status != COMPLETE | INCONCLUSIVE |
| baseline 缺失 | INCONCLUSIVE 或按 profile 策略允许无基线绝对阈值 |
| compare 不可比 | INCONCLUSIVE |
| P0 Gate=FAIL | Release Gate=FAIL |
| Provider 异常 | Release Gate=ERROR |
| 证据 hash 不匹配 | Release Gate=ERROR |
| 非 admin 审批 | 403 |
| FAIL 后 admin approve | 403 / 409，不得改变 Gate |
| INCONCLUSIVE 风险接受 | 允许，但 Gate 仍为 INCONCLUSIVE，并写 approval 记录 |
| tenant B 访问 tenant A gate | 404 |
| PR CI 触发真实模型 | 门禁失败 |
| release candidate 重复 evaluate | 幂等返回既有 gate 或明确拒绝重复 |

## 7. 风险与控制

| 风险 | 控制 |
|---|---|
| P2 变成第二套评分平台 | 只聚合 P0/P1 结果，不新增评分公式 |
| 发布模块越权 | Release Gate 只输出判决和证据，不执行 rollout |
| 模型额度被 CI 耗尽 | PR 只离线/replay；release candidate 每 profile 一次真实评测 |
| 审批掩盖失败 | 审批只记录发布意图，不改 Gate 判决 |
| 证据链膨胀 | 只存引用与 hash，不复制原始 Trace/Score |
| 多环境误比 | 复用 P1 可比性条件，不一致直接 INCONCLUSIVE |
| 趋势过度解读 | 只展示事实，不做自动预测与告警 |

## 8. 建议执行顺序

1. P2-0 决策冻结并同步 Spec。
2. P2-1 迁移 026 + 服务层。
3. P2-2 / P2-3 Gate 聚合逻辑。
4. P2-4 API 与 CI/CD 集成。
5. P2-5 前端 Scorecard / Gate 页面。
6. P2-6 审计与趋势。
7. 本地审核通过后，再一次性真环境验证。

## 9. 明确不做

- 在线 Trace 自动采样与评测。
- 用户反馈、人工标注、专家仲裁。
- 失败样本自动回流 Dataset。
- Evaluator / Judge 校准。
- 自动回滚执行器。
- 语义化 Agent Version 树。
- 发布策略引擎 / 多审批流编排。
- 把 P2 做成新的评测平台。

## 10. P2 与 P3 的边界

P2 结束时应能回答：

> 当前候选版本能否发布？证据是什么？谁批准的？风险是否被显式接受？

P3 才回答：

> 线上真实质量是否仍然满足？哪些线上问题应进入下一轮评测集？

## 11. 实现记录（2026-12-07）

| 项 | 状态 |
|---|---|
| P2-0 | 决策冻结完成；Plan v3 修正迁移编号、FK、hash 描述与幂等键 |
| 迁移 028 | `release_gates`、`release_gate_evidence`、`quality_scorecards`、`quality_approvals` 已新增 |
| 服务层 | `release_gate_service.py` 实现幂等创建、证据引用、Gate 判决、审批、Scorecard、趋势聚合 |
| Gate 判决 | 只消费 P0/P1 的 `RUN_GATE` 与 `COMPARE` 结果；不重新评分；取更差判决 |
| 审批状态 | `APPROVED` / `ACCEPTED_WITH_RISK` 与 Gate 判决分离；非 PASS 不得 APPROVED |
| API | `/quality/release-gates/*`、`/quality/scorecards`、`/quality/trends`、`/quality/environments/compare` 已注册 |
| 前端 | 新增 `/quality` 页面：创建 Gate、Gate 列表、Scorecard、趋势 |
| 开关 | `release_gate_enabled` 默认 False，部署态显式开启 |
| 证据完整性 | `add_evidence()` 校验证据表白名单、源记录存在性与租户归属；hash 按源记录规范化 JSON SHA-256 计算；判决前重新校验 hash |
| CI/CD | `scripts/release_gate_check.py` 可作为流水线准入脚本；非 PASS 时返回非零退出码；不执行部署 |
| 本地审核 | P2 专项 14/14；全量 `1315 passed / 34 skipped / 5 skill_live 外网超时（已忽略）`；ruff / 架构 / 公开镜像 / 前端门禁全绿 |
| 契约 Spec | `docs/specs/spec-agent-quality-governance-2026-12-07.md`，明确 Gate/Approval/Evidence/Scorecard/环境对比契约 |

### 11.1 真环境验证（2026-12-07）

| 项 | 读数 |
|---|---|
| 部署 rev | `eb4d8b9e3e273885317d96277cb5ad7bf0e1b018` |
| 镜像 digest | `sha256:6647c65ee3366723d01b23f26eecc8b4ba5e611aef7a3d7fd0509b94ae363f99` |
| Pod | `agent-platform-574c7b6dfb-cs24n` Running/Ready |
| 028 现网 schema | 4 张 P2 表、release gate 幂等索引、两条租户复合外键、Scorecard 窗口唯一键均存在 |
| 028 隔离库 | 023 → 024 → 025 → 026 → 028 up → 跨租户证据插入拒绝 → 028 down → 基表保留，全部通过 |
| Release Gate PASS | gate `c49e3a9df880440496752f1f4c3b3c13`，decision=PASS，重复请求返回同一 gate（幂等） |
| 审批 | PASS gate 产生 `APPROVED`；Gate 判决保持 PASS |
| Release Gate FAIL | gate `bc1017ba25e34a15b0b97bf14e50b123`，decision=FAIL；风险接受后 Gate 仍 FAIL |
| Scorecard | `run_count=3`、`metric_sample_count=3`、`route_accuracy_mean≈0.889`、`pass_count=2` |
| 模型额度 | 全程复用 P0/P1 已有证据，未调用真实模型 |

**阶段性结论：** 当时完成首轮真环境验证；后续外部审计发现新的 P0/P1 缺陷，因此该冻结结论已作废。

## 12. P2 Final Audit Fix（2026-12-07）

| 优先级 | 问题 | 修复 |
|---|---|---|
| P0 | Full Agent Profile 永远缺 SAFETY 证据 | evaluate_release_gate() 从 RUN_GATE 结果写入 SAFETY 证据；decide 仍校验 safety_status=PASS |
| P0 | DEPLOYMENT 只是请求参数 hash | 新增 `trusted_deployment_ids` / `trusted_service_config_versions` / `trusted_image_digests`；不可信时 Gate=INCONCLUSIVE；新增 029 `evaluation_run_deployments` 记录服务端归属 |
| P0 | Candidate Run 状态未直接校验 | decide 前直接校验 COMPLETED + evidence COMPLETE + Profile 一致 |
| P0 | Migration 静态门禁失败 | 029 将幂等键改为表级 UNIQUE；`lint_migration_refs.py` 已通过 |
| P1 | Compare 记录 run_id 未绑定 | `_validate_compare_binding()` 校验 `compare_row.run_id == candidate_run_id` |
| P1 | Scorecard 环境/部署过滤不完整 | Scorecard join `evaluation_run_deployments`，按 environment/deployment_id/config/image_digest 过滤 |
| P1 | Environment Compare 把同环境当多环境 | 按可比身份分组，每组要求至少两个不同环境且每环境仅一份快照 |
| P1 | Approval actor 默认 dev | 服务端身份缺失直接 401；新增 `release_gate.approve` / `release_gate.accept_risk` 权限码 |

本地审核：P2 Final Audit 专项 22/22；全量 `1320 passed / 34 skipped / 5 skill_live 外网超时（已忽略）`；ruff / 架构 / 迁移静态 / 公开镜像 / 前端门禁全绿。

### 12.1 Final Audit Fix 真环境复核（2026-12-07）

| 项 | 读数 |
|---|---|
| 部署 rev | `65435fcd1e168ca9f78af68ff55d6243ca0ad1ec` |
| 镜像 digest | `sha256:bd7416f9cee023c8687d44c8eea5938eb436ccb2f7189a21f971d448f32e1c33` |
| Pod | `agent-platform-5f586b4494-xfb29` Running/Ready |
| 可信部署配置 | `TRUSTED_DEPLOYMENT_IDS=p2-audit`、`TRUSTED_SERVICE_CONFIG_VERSIONS=cfg-v1` |
| 029 现网 | 表级 `uq_release_gate_idempotency` 约束存在；`evaluation_run_deployments` 存在 |
| 029 隔离库 | 023 → 024 → 025 → 026 → 028 → 029 up → 跨租户 deployment 插入拒绝 → 029 down → 基表保留，全部通过 |
| Release Gate PASS | gate `5118e917e4ce46caa46baf7a0efca09d`，decision=PASS，重复请求幂等，approval=APPROVED |
| Release Gate FAIL | gate `9ac6a955447c4b0d8f8ef5031f21cefe`，decision=FAIL，风险接受后 Gate 仍 FAIL |
| Scorecard | `run_count=2`、`metric_sample_count=2`、`route_accuracy_mean≈0.833`、`pass_count=1`，按部署归属过滤 |
| 本地审核 | Final Audit 专项 22/22；全量 `1320 passed / 34 skipped / 5 skill_live 外网超时（已忽略）`；迁移静态门禁 0 违规 |

**阶段性结论：** 当时完成复核；后续 Final Audit 2 发现部署归属与 Scorecard 仍有数据一致性风险，故再次冻结作废。

## 13. P2 Final Audit 2（2026-12-07）

| 优先级 | 问题 | 修复 |
|---|---|---|
| P0 | 白名单不等于部署来源认证 | 新增服务端 `TRUSTED_DEPLOYMENT_REGISTRY`，按 deployment_id 精确校验 image_digest / config / environment；空 digest 直接 UNVERIFIED |
| P0 | Scorecard 混入 UNVERIFIED Run | Scorecard SQL 强制 `d.provenance='VERIFIED'` |
| P1 | Run 部署归属可被后续请求覆盖 | `evaluation_run_deployments` 改为 DO NOTHING；不一致时 409，不覆盖历史事实 |
| P1 | Candidate Fingerprint 缺 environment / policy_hash | 幂等键纳入环境与策略 hash，环境变化不能复用旧 Gate |
| P1 | Scorecard 唯一键缺部署身份 | 迁移 030 唯一键加入 deployment_id / image_digest / service_config_version |
| P1 | Approval 并发风险 | `record_approval()` 使用事务 + `FOR UPDATE` 行锁 |
| P1 | Environment Compare 丢分组 | API 返回 `groups`，每组独立判断，整体只要存在有效组即可比 |
| P1 | Feature Matrix 漂移 | 权限矩阵补齐 `release_gate.approve` / `release_gate.accept_risk` |
| P2 | 029 Down 真 PG 测试 | HA 真 PG 迁移测试新增 029 down/up 回归 |

本地审核：专项 56/56；全量 `1326 passed / 35 skipped / 5 skill_live 外网超时（已忽略）`；迁移静态门禁 0 违规；ruff / 架构 / 前端门禁全绿。

### 13.1 P2 Final Audit 2 Freeze Evidence（2026-12-08）

| 项 | 读数 |
|---|---|
| 部署 rev | `7542cc0448b4510885d391d516ea04cdea269eb1` |
| 镜像 digest | `sha256:49f27d650a49ef56d188fbf8964d3ae5239ceca1fc09878228943aa5d51bab9e` |
| Pod | `agent-platform-84cbf5fbf5-sg4rz` Running/Ready |
| GitHub Actions | ci / ha / ha-assembly 全部 success |
| 可信部署注册表 | `p2-audit` → `sha256:fa2-fixture` / `cfg-v1` / `staging` |
| 029/030 现网 | release gate 表级唯一键、deployment 表、scorecard 部署身份唯一键均存在 |
| 029/030 隔离库 | up / 跨租户拒绝 / 030 多部署快照共存 / down / up 全部通过 |
| PASS Gate | `2adfbe9909c84cb8b58360778747ae0d`，decision=PASS，重复请求幂等，APPROVED 后仍 PASS |
| FAIL Gate | decision=FAIL，ACCEPTED_WITH_RISK 后仍 FAIL |
| Profile / 身份 / 部署 | profile mismatch=409，missing actor=401，untrusted deployment=INCONCLUSIVE |
| 部署归属不可变 | 不同 deployment_id 复用同一 Run → 409 |
| Scorecard | staging：4 runs / 4 samples / mean≈0.833；production：2 runs / 2 samples / mean=1.0 |
| Environment Compare | API 返回 groups，分组数 1，按组可比 |

**结论：P2 正式冻结。** P3 Release Management 可进入实施准备；P4 在线反馈仍未启动。

P2 不提前建设 P4 的在线反馈闭环。
