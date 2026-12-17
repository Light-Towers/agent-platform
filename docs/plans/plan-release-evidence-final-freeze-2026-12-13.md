# Plan：发布证据最终冻结收口（2026-12-13）

## 目标

完成最终冻结审计提出的两项动作：

1. COMPARE 从 `gate.compare_result_id` 字段消费改为消费 `release_gate_evidence` 中绑定的 evidence_id；
2. 新增纯只读 replay，验证已存 PASS Gate 是否能从数据库证据链复算得到相同判决。

## 影响面

- `release_gate_service.py`：抽取纯计算判决逻辑、COMPARE evidence-bound；
- `release_gate_router.py`：可选只读 replay 端点；
- `scripts/release_gate_replay_check.py`：批量校验脚本；
- `tests/test_release_gate_service.py`：绑定与 replay 测试。

## 迁移策略

- `decide_release_gate()` 保留写回行为，内部调用纯计算函数；
- 纯计算函数不写 DB，不调用外部部署；
- 对历史 Gate：若 COMPARE 未绑定证据 ID，则 replay 明确 `INCONCLUSIVE/ERROR`，不猜测；
- 脚本按 tenant 批量找出 stored PASS 并校验，不修改数据库。

## 验收

- COMPARE 证据 ID 与 gate 字段不一致时 fail-closed；
- replay 不产生 SQL UPDATE / INSERT；
- stored PASS 重算非 PASS 时脚本非零退出；
- 全门禁与确定性测试通过。

## 不做

- 不实现 generation-counter fencing；
- 不修改 Scorecard 统计逻辑；
- 不自动部署。
