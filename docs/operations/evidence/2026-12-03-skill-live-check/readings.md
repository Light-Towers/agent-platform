# skill_live_check 取证（2026-12-03）

## 1. live（真网）— 被环境挡住，非代码失败
- `SKILL_BASE_URL` 来自仓库根 `.env`（gitignored）：`http://<internal-ip>:80`；`jwt_env=company_JWT`；
  单用例 `[PASS] A.鉴权 JWT 已解析且非空 (len=88)`、`[PASS] Base 地址已配置` ⇒ 令牌/配置链路正常。
- 真实失败：`requests.exceptions.ConnectTimeout: HTTPConnectionPool(host='<internal-ip>', port=80)`
  `Connection ... timed out. (connect timeout=25)`，URL `/company-builder/api/builder/home/contractor/page`。
- 连通性复核（curl connect-timeout=5）：本机 `False`、125 `000FAIL`、126 `000FAIL`、241 `000FAIL`
  ⇒ 目标 `<internal-ip>:80` 从所有可达机器均不可达。**live 断言无法取证（不编造）**。

## 2. replay（气隙回放）— 绿
- `SKILL_HTTP_MODE=replay uv run pytest tests/skill_live_check -q` → **RC=0**，`5 passed, 1 skipped`（HITL/写操作任务不自主执行）。
- cassette 80 份在位；manifest 声明/断言/schema 逻辑离线验通。
- replay 不能替代 live：只证明声明+断言逻辑，不证明真端点可达/响应新鲜度。

## 3. 结论
- 该套 live 测试**不是本批改动引入的红**；红因是外部服务 `<internal-ip>:80` 不可达。
- 不做"把 base 改到别的 host 跑绿"——会测错服务、制造假绿（AGENTS.md 硬规矩 #7/#10）。
- 待该 host 恢复后原命令直跑：`uv run pytest tests/skill_live_check -q`。
