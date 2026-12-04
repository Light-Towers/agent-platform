# 评估数据保留期清理 SOP（3 个月）

> 状态：人工流程，未实现自动删除。删除属不可逆操作（D3），**每次执行前必须单人复核 + 显式批准**。
> 适用范围：平台侧 `evaluation_runs` / `evaluation_cases` / `evaluation_scores` / `evaluation_gate_results` 四表，以及 Langfuse 项目 `agent-platform-126` 中对应的 Experiment / Trace / Score。
> 不适用范围：业务会话、知识库、Trace 以外的观测数据、任何生产配置。

## 1. 判据

- 保留期：**创建后 3 个自然月**。
- 到期判定字段：平台侧 `evaluation_runs.created_at`；Langfuse 侧以 Experiment 的 `created_at` / `timestamp` 对齐。
- 同一 run 的 case / score / gate 记录随 run 一起到期，不单独保留。
- Langfuse OSS 无自动 retention policy（项目 `retention_days=None`），本 SOP 是唯一清理依据。

## 2. 执行步骤

1. **只读盘点**：按 `created_at < now() - interval '3 months'` 列出待清理 run id、git_commit、数据集摘要、case 数。
2. **核对**：抽查至少 2 条 run，确认其 score metadata 中的 `evaluation_run_id` 与平台行一致，避免误删仍在引用的实验。
3. **申请批准**：把清单（run id 列表 + 数量 + 时间范围）提交给平台管理员，获得明确书面批准后进入下一步。
4. **先备份**：导出待清理 run 的 JSON（四表行 + score 摘要）到受控位置，保留备份路径与 hash。
5. **平台侧清理**：按 run id 删除四表行（外键级联即可，仍逐表核对行数）。
6. **Langfuse 侧清理**：按 run 对应的 Experiment id / trace id 删除；删除前后各查一次数量，差值必须等于清单数量。
7. **复核**：清理后重新跑第 1 步盘点，结果必须为空；记录执行人、时间、批准依据、备份路径与 hash。

## 3. 失败与回退

- 任一步数量不符：立即停止，不继续删；用备份恢复平台侧行，Langfuse 侧未删部分保持原样。
- 清理后发现仍被引用：从备份恢复数据并重新评估保留期。
- 本 SOP 不授权自动任务；任何定时清理脚本都需另立方案并通过 D3 审批。
