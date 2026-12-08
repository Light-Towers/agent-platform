# CI 分层策略（2026-12-08）

## 目标

把 GitHub Actions 从“每次改动都跑全套”改成明确分层：

- 确定性门禁必须快、稳定、可重复。
- 外部依赖检查手动触发，不能因网络抖动卡 push。
- 真 PG / HA / 部署装配按变更类型和冻结需要触发。

## 分层

| 层 | Workflow / 目标 | 触发 | 是否阻断 |
|---|---|---|---|
| L1 本地内循环 | `make ci`、`make ci-web` | 每次本地改动 | 是（本地） |
| L2 主 CI | `agent-platform-ci` | push / PR，路径过滤 | 是 |
| L3A 真 PG / HA | `agent-platform-ha` | DB / migration / HA 测试窄路径，或手工 / freeze-check | 是（冻结时） |
| L3B 装配 | `agent-platform-ha-assembly` | Dockerfile / compose / deploy recipe，或手工 / freeze-check | 是（部署冻结时） |
| L3F 冻结总门禁 | `agent-platform-freeze-check` | 仅 `workflow_dispatch` | 是（手动冻结） |
| L4 外网 live | `agent-platform-ci-live` | 仅 `workflow_dispatch` | 否 |
| L4 LLM 评测 | `eval-llm` | 仅 `workflow_dispatch` | 否 |

## Makefile 入口

- `make test-core`：确定性测试，排除 `requires_pg` 与 `tests/skill_live_check`。
- `make test`：兼容别名，等同 `make test-core`。
- `make test-live`：只跑 `tests/skill_live_check`，由 `agent-platform-ci-live` 手动调用。
- `make ci`：`lint + test-core + eval`，主 CI 单一真相。

## 冻结判据

- 日常 push：只要求 L2 主 CI 绿。
- 代码冻结：在目标 rev 上跑 `agent-platform-freeze-check`，或确保 L2 + L3A 在同一 rev 绿。
- 部署冻结：在目标 rev 上跑 `agent-platform-freeze-check`，或确保 L2 + L3A + L3B 在同一 rev 绿。
- 同一 rev、同一 migration 集、同一部署装配，验证一次即可；旧 rev 证据不能继承给新 rev。
- 外网 live 与 LLM 雷达失败只记录，不阻断冻结；可在发布评审中作为补充信号。

## 已知边界

- `skill_live_check` 依赖外部内网服务，网络不可达时超时是环境事实，不代表平台回归。
- LLM 评测依赖模型额度与密钥，继续保留手动触发。
- HA workflow 是否有变更触发取决于路径过滤；文档-only 发布不应依赖 HA 新 run 作为证据。
