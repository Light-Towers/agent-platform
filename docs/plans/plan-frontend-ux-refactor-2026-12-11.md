# Plan：前端 UX 专项重构 — 2026-12-11

> 类型：Plan（先定义操作路径与交互规则，再分批开发）。
> 状态：**UX-1 核心链路与 UX-2 工作台改造已完成本地审核；待真环境浏览器复核**。
> 基准：静态代码审查 `30f5e400`；问题来自评测 / 质量治理 / 发布管理 / 工作台 / 健康页 / 知识库 / 对话工作台。
> 原则：**不推翻现有 P0～P3 架构；冻结功能扩张；只修操作路径、上下文传递和信息表达。**

## 0. 本轮目标

本轮不是新增能力，而是把已经存在的能力变成顺畅的产品体验：

1. 用户不再手工搬运 ID。
2. 按钮反映当前状态，不让用户先撞服务端 409 才知道不能做。
3. 详情展示业务语义，而不是原始 JSON。
4. 高风险动作有确认、理由、执行反馈。
5. 工作台从“目录页”变成“任务中心”。
6. 全局统一加载、空态、错误、禁用、成功、重试的表达方式。

## 1. 必须保留的现有能力

以下能力不推倒：

- 会话 URL 深链。
- 对话历史与流式回答统一。
- 知识库三级结构：知识库 → 文档 → 切片。
- 文档下线 / 永久删除 / 恢复分离。
- 评测状态机与终态管理。
- 评测证据与 Trace 关联。
- 服务端能力码驱动菜单显隐。
- 现有主题与响应式基础。

## 2. 阶段划分

### UX-1：质量与发布中心重构（最高优先）

目标：把 Evaluation → Quality Gate → Release 串成一条端到端路径。

### UX-2：全局交互规范

目标：统一状态、按钮、弹窗、表格、表单、错误提示、加载与恢复。

### UX-3：Agent 工作台与运行中心

目标：把聊天、任务执行、Trace、人工介入串起来；本轮先设计，不立即开发。

### UX-4：健康与知识库体验分层

目标：健康页概览 / 技术详情分层；知识库补并发保护与文案一致性。

## 3. UX-1：质量与发布中心重构

### 3.1 目标路径

```text
评估记录
  ├─ 查看 Run / Score / Compare
  └─ 对 PASS / 可发布候选点击「申请发布」
        ↓
质量治理
  ├─ 自动带入 Candidate Run / Compare Result / Evidence
  ├─ 用户选择环境
  ├─ 系统生成 Release ID / Gate ID
  └─ 展示预检结果与是否可提交
        ↓
发布管理
  ├─ 从 Gate 一键创建 Release
  ├─ 状态驱动操作：Validate → Authorize → Deploy
  ├─ 部署结果 / 回滚结果
  └─ Release Audit
```

### 3.2 消除手工 ID

| 当前字段 | 改造后 |
|---|---|
| Release ID | 系统生成，可复制，不作为主输入 |
| Gate ID | 从 Gate 列表 / Gate 详情带入 |
| Candidate Run ID | 从 Evaluation Run 带入 |
| Compare Result ID | 从 Compare 结果返回后带入 |
| Git Rev / Image Digest / Config Version | 从 Gate Candidate 自动带入，只读展示 |
| Environment | 用户选择；需与 Gate 候选一致 |

保留“高级模式”手工输入，但默认隐藏，供排障和脚本场景使用。

### 3.3 上游跳转

- Evaluation 详情：`PASS` 或 `COMPLETED + EVIDENCE COMPLETE` 的 Run 显示「申请发布」。
- Compare 结果：`COMPARABLE=true` 且决策 PASS 可显示「创建质量准入」。
- Quality Gate 详情：PASS + Approval 后可显示「创建 Release」。
- Release 详情：可跳回 Candidate Run、Gate、Approval、Audit。

跳转方式统一使用 query 或 route state 携带上下文，例如：

```text
/quality?candidate_run_id=...&compare_result_id=...
/releases?gate_id=...
```

### 3.4 状态驱动操作面板

Release 操作按钮必须由后端状态码驱动：

| Release 状态 | 允许动作 | 前端展示 |
|---|---|---|
| DRAFT | Validate | 只展示 Validate |
| BLOCKED | Validate | 展示失败原因 + 重新验证 |
| READY | Authorize | 只展示 Authorize |
| AUTHORIZED | Deploy | 只展示 Deploy |
| DEPLOYING | 无写操作 | 展示进行中状态 + 审计 |
| DEPLOYED | 查看详情 / 按策略回滚 | 展示回滚入口 |
| FAILED | 查看详情 / 按策略回滚 | 展示失败原因 |
| ROLLING_BACK | 无写操作 | 展示回滚进行中 |
| ROLLED_BACK | 查看详情 | 展示已回滚 |
| CANCELLED | 查看详情 | 展示已取消 |

规则：

- 不允许的动作不渲染，或渲染为禁用并给出可见原因。
- 不允许“用户点了才被服务端 409 拒绝”作为常规交互。
- 后端仍是最终状态机裁判，前端只做能力映射。

### 3.5 高风险动作确认

以下动作必须二次确认：

- Authorize
- Deploy
- Rollback
- Accept Risk
- Approve Gate

确认弹窗必须包含：

- 操作对象（Release / Gate）
- 环境
- Artifact 身份
- 操作影响
- 是否可逆
- 操作理由输入

理由要求：

| 动作 | 理由 |
|---|---|
| Validate | 可选 |
| Authorize | 必填 |
| Deploy | 必填 |
| Rollback | 必填 |
| Approve | 必填 |
| Accept Risk | 必填 |

### 3.6 业务化详情视图

Gate 详情不再以 JSON 为主：

```text
准入结果：PASS
候选版本：run-xxx / commit / image / config
质量指标：完整性、阈值、回归结论
证据状态：完整 / 缺失项
审批记录：审批人、时间、意见
风险接受：理由、接受人、影响范围
技术详情（折叠）：原始 JSON
```

Release 详情同理：

```text
当前状态、状态原因
Artifact 身份
Gate / Approval 引用
部署意图与结果
回滚意图与结果
审计事件时间线
技术详情（折叠）：原始 JSON
```

Scorecard / 趋势表格抽取关键列，原始 snapshot 折叠。

## 4. UX-2：全局交互规范

### 4.1 列表

每个列表必须有：

- 加载中状态
- 空状态
- 错误状态 + 重试
- 关键字段列
- 行操作不超过 3 个
- 长文本截断 + title
- 表格横向滚动容器

空状态必须给下一步动作，例如：

```text
暂无评测记录。创建第一次评测。
暂无 Gate。可从未评定级的 Run 创建。
暂无 Release。可从已批准 Gate 创建。
```

### 4.2 表单

- 必填字段显式标注。
- 错误显示在字段旁，不只在页面顶部。
- 提交中按钮禁用并显示“提交中…”。
- `aria-disabled` 一律带可见原因。
- 高风险提交不允许重复点击。

### 4.3 状态与文案

统一中文主文案，英文作为技术副标题：

| 英文状态 | 中文展示 |
|---|---|
| DRAFT | 草稿 |
| READY | 待授权 |
| AUTHORIZED | 已授权 |
| DEPLOYING | 部署中 |
| DEPLOYED | 已部署 |
| FAILED | 失败 |
| ROLLING_BACK | 回滚中 |
| ROLLED_BACK | 已回滚 |
| CANCELLED | 已取消 |
| PASS | 通过 |
| FAIL | 未通过 |
| INCONCLUSIVE | 证据不足 |
| PENDING | 待判定 |

布尔统一显示“是 / 否”，不直接显示 `yes / no`。

### 4.4 按钮

- 危险动作：确认弹窗 + 明确影响。
- 禁用态：`cursor: not-allowed`。
- 加载态：单独 `is-loading`。
- 不允许只有 `title` 才能看到禁用原因。

## 5. UX-3：工作台任务中心

`QualityWorkbench.vue` 从目录页升级为任务中心，至少四区：

| 区域 | 内容 |
|---|---|
| 待处理 | 待审批 Gate、待发布 Release、待处理异常 |
| 最近评测 | 最近 Run、失败数、质量变化 |
| 发布状态 | 各环境当前 Release / Artifact / 状态 |
| 质量趋势 | 最近 Scorecard 趋势入口 |

原三个入口卡片保留，但退居次要位置。

工作台不展示 P4 未实施路线图说明；这类内容移入开发文档。

## 6. UX-4：健康与知识库

### 6.1 健康页

两层视图：

- 概览模式：平台整体可用 / 受影响能力 / 异常服务。
- 技术详情：原始字段、依赖组件、探针结果、错误信息。

底层健康灯阵保留，但默认折叠或置于技术详情。

### 6.2 知识库

- 切分方式说明必须与当前策略动态一致。
- 上传按钮使用原生 `disabled` 或严格并发锁。
- 上传方法入口检查 busy，防重复请求。
- 保留下线、恢复、永久删除分离。

### 6.3 对话工作台

- 768～1100px 默认折叠会话列表，提供抽屉按钮。
- 当前会话标题始终可见。
- 发送按钮统一语义，避免 `aria-disabled` 无反馈。

## 7. 不做的范围

- 不新增业务能力。
- 不改 P0～P3 后端状态机。
- 不引入新菜单层。
- 不把 P4 页面提前做出来。
- 不重写 Agent 编排系统。
- 不为“完美 IA”重命名现有所有路由。

## 8. 验收标准

| 场景 | 通过标准 |
|---|---|
| 从评测申请发布 | 不需要手输 Run / Compare ID |
| 从 Gate 创建 Release | 不需要手输 Gate / Artifact 身份 |
| Release 详情页 | 只显示当前状态允许的动作 |
| 部署 / 回滚 / 审批 | 必须确认且理由必填 |
| Gate 详情 | 业务信息在前，JSON 折叠 |
| 空列表 | 有空态和下一步入口 |
| 表单失败 | 错误就近显示，可重试 |
| 禁用按钮 | 原因可见，不再像加载中 |
| 健康页 | 概览与技术详情分层 |
| 中等屏 | 会话列表可通过抽屉访问 |

## 9. 建议实施顺序

1. UX-1 质量与发布中心（P0）
   - 状态驱动操作面板
   - 上游上下文传递
   - ID 选择 / 自动生成
   - 业务化详情
2. UX-2 全局交互规范（P1）
   - 空态 / 错误 / 加载 / 禁用 / 确认
3. UX-3 工作台任务中心（P1）
4. UX-4 健康 / 知识库 / 对话细节（P1）

## 10. 工期估算

| 阶段 | 时间 |
|---|---|
| UX-1 | 3～4 天 |
| UX-2 | 1～2 天 |
| UX-3 | 1～2 天 |
| UX-4 | 1～2 天 |

建议先做 UX-1 + UX-2，约 4～6 天；完成后做一轮浏览器实测和真环境回归。

## 11. 本轮已实施

| 范围 | 已落地 |
|---|---|
| Evaluation | 对比只通过复选框选择；超过 2 个有提示；详情 / 对比页可返回；PASS Run 可“申请发布”并带 `candidate_run_id`；Compare PASS 可“创建质量准入”并带 `compare_result_id` |
| Quality | Release ID 自动生成；Candidate Run 改为选择器；Gate 详情业务化展示，原始 JSON 折叠；审批 / 风险接受理由必填且二次确认；Gate 可跳转创建 Release；Scorecard / 趋势改为摘要展示；列表空态 |
| Release | Gate 选择器；Artifact 身份从 Gate Candidate 自动带入且只读；状态驱动操作面板；动作中文标签；理由必填与二次确认；业务详情 + JSON 折叠；列表 / 审计空态 |
| Workbench | 从目录页改为任务中心：待处理、最近评测、发布状态、质量趋势、功能入口 |
| 全局 | 状态中文化；加载 / 空态 / 错误反馈增强；移除开发阶段说明 |

本地审核：前端 lint / typecheck / token / UI consistency / events / SSE 行为契约全部通过。
