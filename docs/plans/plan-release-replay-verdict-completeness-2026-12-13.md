# Plan：Release Gate Replay 分类完整性（2026-12-13）

## 目标

补齐工程冻结后保留的非阻断项：Replay 结果分类从 `MATCH / DECISION_MISMATCH / EVIDENCE_INVALID` 扩展为：

```text
MATCH
DECISION_MISMATCH
EVIDENCE_INVALID
POLICY_VERSION_MISMATCH
REPLAY_ERROR
```

## 影响面

- `release_gate_service.py`：策略 hash 不匹配抛出可分类异常；replay 捕获并生成结构化 verdict；
- `release_gate_router.py`：replay 端点返回结构化结果而非泛化 409；
- `scripts/release_gate_replay_check.py`：输出分类计数；
- `tests/test_release_gate_service.py`：策略不匹配与通用错误分类测试。

## 迁移策略

- 不修改 `decide_release_gate()` / `_compute_release_gate_decision()` 的正常判决语义；
- Replay 是只读辅助能力，分类失败不改变 stored decision；
- 错误详情固定码 / 固定文案，不回显原始异常。

## 验收

- 策略 hash 不匹配 → `POLICY_VERSION_MISMATCH`；
- 源证据 hash / 绑定不一致 → `EVIDENCE_INVALID`；
- 其他 replay 异常 → `REPLAY_ERROR`；
- 批量脚本输出 checked / failures / verdict counts；
- 全门禁与确定性测试通过。

## 不做

- 不连接实际部署数据库；
- 不部署；
- 不实现 generation-counter fencing。
