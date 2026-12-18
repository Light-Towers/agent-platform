# Agent Release Assurance V1 — 最终冻结记录（2026-12-18）

> 性质：dated 冻结证据件。声明 V1 **代码冻结**完成；**不**声称"所有验证全部通过"或"生产部署已就绪"——Assembly 镜像装配验证明确延期。
> 分支：`feat/agent-release-assurance-2026-12-17`。
> 审计结论：P0～P3 核心代码通过、整体有条件通过；无 P0/P1 级业务代码缺陷。

## 1. 冻结对象与版本

| 项 | 值 |
|---|---|
| 冻结声明提交 | `a51486113486a6d4ed7cccb99875e138b6abf993`（docs: record ha-assembly deferred decision） |
| 核心代码验证基准 | `3db58cb67124ac28c87bc0975d84aeb478953a7c`（fix(governance): align freeze-check test with actual workflow paths）——其后提交仅改文档 |
| 基准 main | `86b84d826024`（冻结审计起点） |
| 冻结范围 | V1 最小可信发布闭环：Candidate（视图）/ Run / Gate / Approval / Release / Deployment + 039/040 迁移 + 三检查点 + Replay 历史快照复算 |

## 2. 决策记录（ADR 全部 Accepted，2026-12-18 用户批准）

| ADR | 决策 |
|---|---|
| 0019 | Run 为评测事实权威；无 Attempt 实体；跨环境独立 Gate/Approval/Release；Candidate 仅产品视图 |
| 0020 | 单 Admin 审批；允许发起人与审批人同人；保留审批审计；无撤销状态机/双人审批 |
| 0021 | Coverage 从 Run/Case 直接复核；Artifact 三等级口径（Identity Complete + Deployment Registered VERIFIED 必需；Attested 不要求）；无 Registry/Merkle |
| 0022 | 只 Gate PASS 可发布；风险接受路径已删；DECIDE/VERIFY/REPLAY 三语义分离；P2/P3 边界冻结 |

## 3. 验证证据

### 3.1 通过项

| 验证 | Run ID | HEAD | 结果 |
|---|---|---|---|
| agent-platform-ci（Web gate / CI gate 10 sessions / eval / Valkey Search / Doc Sync） | `50256049518` | `a5148611` | SUCCESS |
| agent-platform-ci（治理测试修复后） | `50246177153` | `3db58cb6` | SUCCESS |
| agent-platform-ha（真 PG：039/040 迁移、Case/Snapshot 保护、kill -9 双进程接管、Federation PG） | `50246194825` | `3db58cb6` | SUCCESS（HA 42 passed + Federation 1 passed） |
| 本地单测（受影响集） | — | `3db58cb6` | 82 passed；ruff / doc sync / migration refs 全绿 |

### 3.2 延期项（不阻塞代码冻结）

| 验证 | Run ID | 状态 | 原因 | 决定 |
|---|---|---|---|---|
| agent-platform-ha-assembly（镜像构建 + 双副本 /health 冒烟） | `50246200170` | CANCELLED（45min job 上限） | 境外 GitHub Runner 拉 aliyun pip 源 70–80 kB/s，构建 2546s 仍在装 tokenizers；非功能失败 | 用户决定暂不处理、后续优化；未来改 Dockerfile/Compose/部署配方时须重跑 |

可选优化（仅记录、未实施）：workflow 的 build 传 `--build-arg PIP_INDEX_URL=https://pypi.org/simple/`，或按需调整 job 超时。

## 4. 生产部署门禁（不属代码冻结，见独立清单）

`docs/operations/release-assurance-predeploy-checks-2026-12-18.md`：
1. 旧 `|` join 算法 `expected_case_ids_hash` 的历史 Run 扫描；
2. 目标库是否执行过旧版 039（checksum / 触发器 / FK 状态）；
3. 3 个 Critical Dependabot 告警（cross-spawn dev、vite runtime/dev）可达性分析。

## 5. 冻结边界声明

- **声明**：V1 后端可信发布闭环代码冻结、可进入产品化（D0 工作台 UI）阶段。
- **不声明**：生产部署已就绪（§4 三项未做）；Assembly 装配验证已通过（延期）；所有验证 100% 通过（Assembly 被取消）。
- **不再扩张**：不为 V1 新增审批角色、Evidence Registry、Promotion、Event Bus、多 Run 分片判决；D2/D3/D4 按实际需求另行启动。
