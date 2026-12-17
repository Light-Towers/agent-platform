# Plan：Agent Release Management & Quality Operations（P3）— 2026-12-07

> 类型：Plan（做什么 / 边界 / 验收），对应
> `docs/plans/roadmap-agent-evaluation-2026-12-04.md` 与 P2 Spec
> `docs/specs/spec-agent-quality-governance-2026-12-07.md`。
> 状态：**Final Hardening 2 完成本地审核、CI 与真环境复核；P3 重新冻结**。
> 实施前提已满足：**P2 Freeze Evidence 已完成**（rev `7542cc04`，Final Audit 2 CI / 真 PG / E2E 通过）。

## 0. 结论与边界

P0 让评测结果可信，P1 让版本比较可信，P2 让发布准入判决可信。P3 只做一件事：

> **把 P2 的 Release Gate 与 Approval 变成受控发布流程，并把发布结果、部署事实和质量证据绑定成可审计闭环。**

P3 不重新评测，不重新评分，不重复建设 Approval。

职责链：

```text
Agent 开发 / 提交
   ↓
Evaluation（P0/P1）执行评测
   ↓
Quality Governance（P2）生成 Release Gate + Approval
   ↓
Release Management（P3）消费 Gate / Approval
   ↓
部署（受控、可审计）
   ↓
线上观察与人工回滚（P3 v1 只做人工闭环）
```

## 1. P3-0：设计决策冻结（开工前）

| 决策项 | 推荐结论 | 理由 |
|---|---|---|
| 实施依赖 | P2 Freeze Evidence 完成后才进入 P3 实现 | P3 消费 P2 Gate；P2 未冻结会污染发布决策 |
| 发布对象 | `release_id + artifact_id + git_rev + image_digest + config_version` | 不虚构语义版本；以可验证指纹为准 |
| 质量前置 | P2 Gate 必须 PASS 或显式 ACCEPTED_WITH_RISK，且证据新鲜 | 不允许过期 Gate 放行新部署 |
| 审批边界 | P2 Approval 是质量治理审批；P3 Release Authorization 是发布执行授权 | 两者不混用 |
| 部署方式 | v1 先做 manual-only adapter + deployment callback | 先可信，后自动化 |
| 回滚方式 | v1 只做人工回滚意图 + 人工回滚结果登记 | 不做自动回滚执行器 |
| 灰度 | v1 支持 canary 状态与人工 promote / rollback，不自动决策 | 避免在线质量反馈尚未建设时自动判断 |
| 审计 | append-only 审计事件，写入后不可修改 | 发布审计必须可追溯 |
| 幂等键 | `(tenant_id, release_id, environment)` | CI/CD 重试不能创建重复 Release |
| 迁移编号 | 从 031 起，避免占用 P2 的 028-030 | 保持迁移链清晰 |
| 分支 | 当前 `feat/evaluation-integration-2026-12-04`，按提交粒度回滚 | 与 P0-P2 一致 |

## 2. 当前基线

### 2.1 已完成

- P0：评测完整性、ExecutionPolicy、Gate 防假通过、Langfuse 精确关联。
- P1：版本字段、Baseline、Compare、回归判定、异步任务、前端任务闭环。
- P2：Release Gate、Approval、Evidence Contract、Scorecard、Environment Compare。
- P2 Final Audit 2：代码与 CI 已完成，真环境复核待完成。

### 2.2 P3 必须等待的条件

- P2 真环境复核完成。
- 029/030 真 PG up/down 通过。
- Release Gate PASS / FAIL / 风险接受 / Scorecard / Approval 权限验证通过。
- P2 Freeze Evidence 落库并提交。

## 3. 目标架构

```text
Release Request
   ↓
Release Preflight
   ├─ 校验 P2 Gate 新鲜度
   ├─ 校验 Gate.candidate_fingerprint 与 Release Artifact 一致
   ├─ 校验 P2 Approval 状态和权限
   ├─ 校验 environment / deployment identity
   └─ 校验当前无更新版本漂移
   ↓
Release Authorization
   ├─ 人工授权
   └─ 记录 actor / reason / evidence hash
   ↓
Deployment Adapter（manual-only）
   ├─ 生成 deployment intent
   └─ 接收 deployment result callback
   ↓
Release State Machine
   ├─ DEPLOYING
   ├─ DEPLOYED
   ├─ FAILED
   ├─ ROLLED_BACK
   └─ CANCELLED
   ↓
Release Audit Trail
```

## 4. 状态模型

### 4.1 Release Status

| 状态 | 含义 |
|---|---|
| DRAFT | 已创建 Release，但未做 preflight |
| VALIDATING | 正在校验 Gate / Approval / Artifact |
| BLOCKED | Gate / Approval / Artifact 不满足前置条件 |
| READY | 可发布，等待授权 |
| AUTHORIZED | 已授权，等待部署执行 |
| DEPLOYING | 部署进行中 |
| DEPLOYED | 部署成功 |
| FAILED | 部署失败 |
| ROLLING_BACK | 人工回滚进行中 |
| ROLLED_BACK | 人工回滚完成 |
| CANCELLED | 发布取消 |

### 4.2 Release Authorization

- 独立于 P2 Approval。
- 只能由具备 `release.deploy` 权限的 admin 执行。
- 必须引用：
  - gate_id
  - approval_id
  - artifact_id
  - environment
  - actor
  - reason
  - evidence_hash
- 不通过 Release Authorization 不得进入 DEPLOYING。

## 5. 数据模型（建议迁移 031）

### 5.1 `release_artifacts`

- `id`, `tenant_id`
- `release_id`
- `git_rev`, `image_digest`, `config_version`
- `artifact_hash`
- `source`, `created_by`, `created_at`
- 唯一键：`(tenant_id, release_id, artifact_hash)`

### 5.2 `releases`

- `id`, `tenant_id`
- `release_id`
- `artifact_id`
- `environment`
- `gate_id`, `approval_id`
- `status`, `status_reason`
- `requested_by`, `authorized_by`
- `created_at`, `authorized_at`, `finished_at`
- 唯一键：`(tenant_id, release_id, environment)`

### 5.3 `release_deployments`

- `id`, `tenant_id`, `release_id`
- `deployment_id`
- `kind`（DEPLOY / ROLLBACK / PROMOTE）
- `status`, `provider`, `environment`
- `image_digest`, `config_version`
- `started_at`, `finished_at`
- `result_detail JSONB`
- 唯一键：`(tenant_id, release_id, deployment_id)`

### 5.4 `release_audit_events`

- `id`, `tenant_id`, `release_id`
- `event_type`
- `actor`, `payload_hash`
- `created_at`
- 只允许 INSERT，不提供 UPDATE / DELETE API。

要求：

- 全部表使用 `(tenant_id, release_id)` 复合外键。
- `evidence_hash` 使用 P2 的规范化 JSON SHA-256 规则。
- 审计事件不可变。

## 6. 服务层

### 6.1 Release Service

- `create_release()`：幂等创建 Release。
- `validate_release()`：
  - 校验 Gate 状态与新鲜度。
  - 校验 Approval 状态。
  - 校验 artifact fingerprint。
  - 校验 environment / deployment identity。
  - 不满足时进入 BLOCKED。
- `authorize_release()`：
  - 服务端身份。
  - 独立权限。
  - 记录 Release Authorization。
- `start_deployment()`：
  - 生成 deployment intent。
  - 状态进入 DEPLOYING。
- `record_deployment_result()`：
  - 成功 → DEPLOYED。
  - 失败 → FAILED。
- `record_rollback_intent/result()`：
  - 人工回滚闭环。
- `list_audit_events()`。

### 6.2 Preflight 规则

Release 必须满足：

- P2 Gate decision = PASS 或 ACCEPTED_WITH_RISK 风险接受。
- P2 Approval state = APPROVED 或 ACCEPTED_WITH_RISK。
- Gate 与 Artifact 的 candidate fingerprint 一致。
- Gate evidence_status 完整。
- Gate 创建时间晚于 Artifact 生成时间。
- Deployment environment 与 P2 trusted deployment registry 一致。
- 不存在比当前 Artifact 更新的已验证 Release（可配置为 warning 或 block）。

## 7. API

- `POST /releases`
- `GET /releases`
- `GET /releases/{id}`
- `POST /releases/{id}/validate`
- `POST /releases/{id}/authorize`
- `POST /releases/{id}/deploy`
- `POST /releases/{id}/deployment-result`
- `POST /releases/{id}/rollback-intent`
- `POST /releases/{id}/rollback-result`
- `GET /releases/{id}/audit`

权限：

- 查看：`evaluation.view` 或新增 `release.view`
- 创建 / 验证 / 授权 / 部署：`release.deploy`
- 回滚：`release.rollback`

具体权限码需在 P3-0 冻结。

## 8. 前端

- Release 列表：
  - Release ID
  - Artifact
  - Environment
  - Gate 状态
  - Approval 状态
  - Release 状态
- Release 详情：
  - Gate / Approval 摘要
  - Evidence 链接
  - Preflight 结果
  - Deployment 状态
  - Audit Trail
- 操作：
  - Validate
  - Authorize
  - Start Deployment
  - Record Deployment Result
  - Manual Rollback
- 不允许前端直接改 Release 状态。

## 9. 验收矩阵

| 验收项 | 通过标准 |
|---|---|
| P2 依赖 | P2 Freeze Evidence 已完成 |
| Gate 消费 | Gate 非 PASS 且无风险接受时不得发布 |
| Artifact 漂移 | Artifact fingerprint 与 Gate candidate fingerprint 不一致时 BLOCKED |
| Approval | 无 P2 Approval 不得 AUTHORIZED |
| 部署事实 | deployment_id / image_digest / config / environment 与可信注册表一致 |
| 幂等 | 同 `(tenant_id, release_id, environment)` 重试返回同一 Release |
| 审计 | 所有状态变化都有 append-only audit event |
| 回滚 | v1 能记录人工回滚意图与结果，不自动执行 |
| 权限 | viewer / editor 不得 authorize / deploy / rollback |
| 租户 | 跨租户访问 Release / Audit 一律拒绝 |

## 10. 故障注入

| 场景 | 预期 |
|---|---|
| Gate=FAIL | BLOCKED，不得 authorize |
| Gate=INCONCLUSIVE | BLOCKED |
| Gate=ERROR | BLOCKED |
| Approval 缺失 | BLOCKED |
| Gate 过期 | BLOCKED |
| Artifact 与 Gate fingerprint 不一致 | BLOCKED |
| image_digest 不在可信注册表 | BLOCKED |
| 重复 create_release | 返回同一 Release |
| 重复 authorize | 幂等或 409，不产生重复授权事件 |
| 部署 callback 失败 | FAILED，审计记录完整 |
| 人工回滚结果缺失 | 状态保持 ROLLING_BACK |
| 跨租户访问 | 404 |
| 无权限 authorize | 403 |

## 11. 执行顺序

1. P3-0 决策冻结。
2. Spec 编写：`docs/specs/spec-release-management-2026-12-07.md`。
3. 迁移 031 + 服务层。
4. API + 权限矩阵。
5. 前端 Release 页面。
6. 故障注入测试。
7. 本地审核。
8. P2 Freeze 后一次性真环境验证。
9. P3 Freeze。

## 12. 明确不做

- 在线 Trace 采样与评测。
- 用户反馈、人工标注、专家仲裁。
- 自动回滚执行器。
- 自动灰度决策。
- 新评测器 / Judge 校准。
- 第二套评分或质量门禁。
- 语义化 Agent Version 树。
- 在 P2 未冻结前修改 P2 代码。

## 13. 实现记录（2026-12-08）

| 项 | 状态 |
|---|---|
| 迁移 031 | `release_artifacts` / `releases` / `release_deployments` / `release_audit_events` 已新增 |
| 服务层 | `release_service.py` 实现幂等创建、Gate 消费、Validate、Authorize、Deploy、人工回滚与 append-only 审计 |
| API | `/releases/*` 九个端点已注册，默认由 `RELEASE_MANAGEMENT_ENABLED=false` 关闭 |
| 权限 | 新增 `release.view` / `release.deploy` / `release.rollback`，权限矩阵已同步 |
| 前端 | 新增 `/releases` 页面，包含列表、创建、详情、Validate / Authorize / Deploy / Rollback、Deployment Result 与审计展示 |
| 本地审核 | P3 专项 40/40；全量 `1335 passed / 35 skipped / 5 skill_live 外网超时（已忽略）`；ruff / 架构 / 迁移静态 / 公开镜像 / 前端门禁全绿 |

**未做：** 未部署、未执行 031 真 PG up/down、未做 Release Management 端到端真环境验证。

## 14. 与后续在线质量闭环的关系

P3 v1 只回答：

> 当前版本是否允许发布？谁授权？部署结果是什么？是否完成人工回滚？证据在哪里？

下一步在线质量反馈阶段才回答：

> 发布后线上质量是否下降？哪些线上问题应进入下一轮评测集？

在线反馈不纳入本 Plan。

## 15. Final Audit Fix（2026-12-08）

| 优先级 | 问题 | 修复 |
|---|---|---|
| P0 | 031 复合外键无匹配唯一键 | `release_deployments` / `release_audit_events` 外键改为 `(tenant_id, release_id, environment)`，审计表补 environment 列 |
| P0 | 部署 ID 主键与业务 ID 错配 | 统一对外使用业务 `deployment_id`，结果回调按 `(tenant_id, release_id, deployment_id, kind)` 更新并检查 rowcount |
| P0 | 部署结果状态机不严谨 | 条件 UPDATE 限制 INTENTED / IN_PROGRESS；重复同结果幂等，重复不同结果 409；终态不可覆盖 |
| P1 | Release 幂等静默复用 | 同幂等键但 Artifact / Gate / Fingerprint 不一致时 409；一致时返回既有 Release，不创建孤立 Artifact |
| P1 | Approval 过期复用 | Validate 重算 Approval Hash，并要求 approval.created_at >= gate.decided_at |
| P1 | 回调权限不足 | 新增 `release.deployment_callback`，部署 / 回滚结果回调与普通业务写权限分离 |

本地审核：Final Audit 专项 44/44；全量 `1338 passed / 35 skipped / 5 skill_live 外网超时（已忽略）`；迁移静态门禁 0 违规；ruff / 架构 / 前端门禁全绿。真 PG 031 up/down 与 Release Management E2E 待授权验证。

## 16. 并发与时间绑定收口（2026-12-08）

| 问题 | 修复 |
|---|---|
| Release 创建并发幂等 | 创建事务加 `pg_advisory_xact_lock(hashtext(...))`，避免并发请求同时通过预检后触发唯一键异常 |
| Approval 时间绑定 | `approval.created_at` 与 `gate.decided_at` 改为 timezone-aware UTC datetime 比较，避免字符串比较在格式 / 时区下的误判 |
| 审计链增强 | P3 v1 仍为 append-only 业务审计；前序 Hash 链 / 外部不可变存储 / 受限 DB Role 记为后续企业审计增强，不在本版本范围 |

CI：`d0180c0a` 的 agent-platform-ci / ha / ha-assembly 三条工作流均成功。  
本地审核：专项 45/45；全量 `1339 passed / 35 skipped / 5 skill_live 外网超时（已忽略）`；ruff / 架构 / 前端门禁全绿。

## 17. 授权重验与错误映射收口（2026-12-08）

| 问题 | 修复 |
|---|---|
| POST /releases 错误映射 | `DataIntegrityError` 统一映射为 HTTP 409 |
| Authorize 证据新鲜度 | 授权时复用 Validate 的 Gate/Approval 绑定校验，并要求当前 Approval ID 与 READY 时一致 |
| 真 PG 031 回归 | HA 真 PG 测试新增 031 down/up 幂等用例 |

本地审核：专项 47/47；全量 `1341 passed / 36 skipped / 5 skill_live 外网超时（已忽略）`；ruff / 架构 / 迁移静态 / 前端门禁全绿。真 PG 031 down/up 与 Release Management E2E 仍待授权执行。

## 18. Final Hardening（2026-12-08）

| 优先级 | 问题 | 修复 |
|---|---|---|
| P1 | Authorize 与 Approval 写入未共享 Gate 行锁 | Validate / Authorize 统一按 Release → Gate 顺序 `FOR UPDATE` 读取 Gate，与 `record_approval()` 共享 Gate 行锁 |
| P1 | PENDING Gate 可被风险接受 | P2 `record_approval()` 只允许 FAIL / INCONCLUSIVE 风险接受；P3 状态判定同步收紧 |
| P1 | Gate 最终状态缺 decided_at | PASS / FAIL / INCONCLUSIVE 无有效 decided_at 时 fail-closed，拒绝 READY |
| P2 | 真 PG 并发创建未验证 | HA 真 PG 测试新增同幂等键并发创建，只产生一个 Release / Artifact |
| P2 | 031 Down/Up 验证不完整 | 四张表、唯一约束、复合外键、索引与插入路径全部纳入真 PG 回归 |
| P2 | 时间格式边界 | UTC、偏移时区、无时区、非法时间测试补齐 |

本地审核：专项 66/66；全量 `1343 passed / 37 skipped / 5 skill_live 外网超时（已忽略）`；ruff / 架构 / 迁移静态 / 前端门禁全绿。

### 18.1 HA 失败修复（2026-12-08）

`7e715b97` 的 HA #366 暴露 031 外键目标错配：子表写入的是 `releases.id`，但外键引用 `releases(release_id)`。修复为 `releases(tenant_id, id, environment)`，并增加对应唯一键；真 PG HA 测试插入路径已同步。`9e9169ab` 的 HA 再次暴露 `release_audit_events` 仍保留旧目标，后续提交修正第二个 FK，并把静态断言收紧为“两处 FK 都必须指向 id”。`7e548170` 的 E2E 又暴露 Validate 在事务内跨连接回读导致返回旧 `DRAFT`；修复为直接返回本地提交状态。

## 19. P3 Freeze Evidence（2026-12-08）

| 项 | 读数 |
|---|---|
| 冻结 rev | `67122812af58916542f1d3c47d7f29eae4f95293` |
| 镜像 digest | `sha256:393ccc435a25512c7b4dfb029a1f389159ae47dd29c8d829a99be42738f943aa` |
| Pod | `agent-platform-6b75b4f958-kw2d4` Running/Ready |
| CI | `67122812` 的 agent-platform-ci / ha-assembly 成功；未改迁移，HA 工作流未触发，上一个迁移版本 `7e548170` 的 HA 成功 |
| 现网 schema | 4 张 P3 表存在；两处子表外键均指向 `releases(tenant_id, id, environment)`；唯一键与索引完整 |
| 并发创建 | 同幂等键并发创建只产生一个 Release / Artifact |
| 幂等冲突 | 同 key 不同 Artifact 返回 409 |
| 状态机 | Deploy 成功 → DEPLOYED；Rollback 成功 → ROLLED_BACK；审计事件 7 条完整 |
| 授权重验 | Validate 后新增 Approval → Authorize 拒绝 |
| 风险接受 | FAIL Gate 风险接受后可 READY；PENDING / ERROR 禁止风险接受已由测试覆盖 |
| Validate 返回 | 返回提交后的 READY 状态，不再返回旧 DRAFT |
| 模型额度 | 未调用真实模型 |

**阶段性结论：** 当时完成冻结；后续审核发现 Validate 可重置终态，冻结作废。

## 20. Final Hardening 2（2026-12-08）

| 优先级 | 问题 | 修复 |
|---|---|---|
| P1 | Validate 可将 DEPLOYED / ROLLED_BACK 等终态重置为 READY | 限制只允许 `DRAFT` / `BLOCKED` / `READY` 重新 Validate；其他状态拒绝 |
| P2 | 真 PG 并发测试未调用真实 Service | HA 真 PG 测试改为并发调用 `service.create_release()`，校验单 Release / 单 Artifact / 单 Audit，并验证不同 Artifact 冲突 |
| P2 | 031 Down/Up 未覆盖 deployment 写入 | 补 DEPLOY / ROLLBACK 插入、错误 environment / release_id 外键拒绝 |
| P2 | 终态矩阵 | 补 AUTHORIZED / DEPLOYING / DEPLOYED / FAILED / ROLLING_BACK / ROLLED_BACK / CANCELLED 的 Validate 拒绝测试 |

本地审核：专项 18 passed / 7 skipped（HA 真 PG 由 CI 覆盖）；全量 `1350 passed / 37 skipped / 5 skill_live 外网超时（已忽略）`；ruff / 架构 / 迁移静态门禁全绿。等待新 CI 真 PG 验证后重新冻结。

## 21. P3 Re-Freeze Evidence（2026-12-08）

| 项 | 读数 |
|---|---|
| 冻结 rev | `01bd5919d2c380205bc70edd6e58789b3d75aa2f` |
| 镜像 digest | `sha256:a91ff2e5d7789568155fbc1c0933aefb0bf7b3522e33d6e6a5e04006dd1028fa` |
| Pod | `agent-platform-5f44b95586-wgcjl` Running/Ready |
| CI | agent-platform-ci / agent-platform-ha / agent-platform-ha-assembly 全部 success |
| 真 PG 覆盖 | HA 通过真实 `service.create_release()` 并发创建测试；031 Down/Up 四表、约束、索引、DEPLOY / ROLLBACK 写入与外键拒绝均通过 |
| 终态保护 E2E | DEPLOYED Release 再次 Validate 被拒绝，状态保持 DEPLOYED |
| 既有 E2E | Release 并发幂等、409 冲突、Authorize 重验、Deploy / Rollback 状态机、审计事件均通过 |
| 模型额度 | 未调用真实模型 |

**结论：P3 Release Management 重新冻结。** P4 仍未立项。
