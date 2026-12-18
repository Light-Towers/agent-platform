# Spec：Agent Release Management — 2026-12-07

> 类型：Spec（P3 做什么 / 对外契约 / 不变量）。
> 对应 Plan：`docs/plans/plan-release-management-p3-2026-12-07.md`。
> 状态：Final Hardening 2 完成本地审核、CI 与真环境复核；P3 重新冻结。`RELEASE_MANAGEMENT_ENABLED` 默认 False。
> **V1 覆盖关系（2026-12-18）**：本 Spec 为历史冻结契约，其中"FAIL/INCONCLUSIVE 可风险接受后发布"属于历史设计。Agent Release Assurance V1 由 `docs/adr/0022-agent-release-eligibility-boundary.md` 覆盖：V1 只保留 Gate PASS + APPROVED 标准发布路径，风险接受分支不启用（代码层 `state_ok` 已删除）；Release 状态机、Validate/Authorize/Deploy 锁顺序与幂等不变量不变，历史风险接受验收用例不作为 V1 验收条件。

## 1. 职责

Release Management 消费 P2 Gate / Approval，记录发布授权、部署意图、部署结果、人工回滚和审计事件。P3 不重新评测、不重新评分、不重复建设 Approval、不直接执行真实部署。

## 2. 核心不变量

1. 无 P2 Gate 不得创建 Release。
2. 只有 FAIL / INCONCLUSIVE Gate 可风险接受；PENDING / ERROR / 未知状态不得 READY。PASS / FAIL / INCONCLUSIVE 必须有有效 `decided_at`，否则 READY fail-closed。
3. Gate `candidate_fingerprint` 必须与 Release 创建时绑定的指纹一致。
4. 只有 DRAFT / BLOCKED / READY 可 Validate；AUTHORIZED / DEPLOYING / DEPLOYED / FAILED / ROLLING_BACK / ROLLED_BACK / CANCELLED 为不可逆非验证态。只有 READY 可 Authorize；Authorize 时必须按 Release → Gate 顺序加锁，重新验证 Gate/Approval 绑定，且当前 Approval ID 必须与 READY 时一致。只有 AUTHORIZED 可 Deploy。
5. 部署与回滚只记录事实，不自动决策。
6. Audit Event 只追加，不提供 UPDATE / DELETE API。
7. 幂等键 `(tenant_id, release_id, environment)`。
8. 服务端身份缺失时，写操作返回 401。

## 3. 状态机

```text
DRAFT → VALIDATING → BLOCKED
                  ↘ READY → AUTHORIZED → DEPLOYING → DEPLOYED/FAILED
                                                      ↓
                                                 ROLLING_BACK → ROLLED_BACK/FAILED
CANCELLED 可由人工显式取消
```

## 4. 权限

- `release.view`：查看 Release 与 Audit。
- `release.deploy`：创建、Validate、Authorize、Deploy、发起部署意图。
- `release.deployment_callback`：部署 / 回滚结果回调，独立于普通业务写权限。
- `release.rollback`：人工回滚意图与结果。

结果回调只接受服务端身份，不接受请求体 actor；v1 为 manual-only callback，生产 CI/CD 签名回调与 nonce 防重放不在本版本范围。

## 5. API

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

## 6. 数据模型

- `release_artifacts`：发布对象指纹。
- `releases`：发布状态与 Gate / Approval 绑定。
- `release_deployments`：部署 / 回滚意图与结果。
- `release_audit_events`：append-only 审计。

全部使用 tenant 复合外键与唯一键；审计 hash 使用规范化 JSON SHA-256。P3 v1 的审计为 append-only 业务审计，不提供防篡改 Hash 链、外部不可变存储或受限 DB Role；这些属于后续企业审计增强。

## 7. 明确不做

- 自动发布与自动回滚。
- 自动灰度决策。
- 在线 Trace 采样与用户反馈闭环。
- 新评测器、Judge 校准或第二套质量门禁。
