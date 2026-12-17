# 代码规范执行覆盖率审计（2026-12-17）— 只登记、不修改

> 性质：带日期的**快照审计件**，按 `docs/README.md` §1 纪律留档、不作为活文档引用、不进 `docs/TODO.md` 开项计数。
> 分支：`feat/agent-release-assurance-2026-12-17`（HEAD `050a6341` 后工作区，审计过程未改任何产品代码）。
> 输入：一份"代码规范与整洁度评估"报告；本件只做**可复现的事实核查**，不评价风格偏好，不把配置声明当成执行证据。
> 用户决定（2026-12-17）：**发现的问题先记录，现在不改，后续有时间再改。**

## 1. 核查口径

四层对照：① Makefile 目标 → ② GitHub Actions workflow 实际调用 → ③ 各 `pyproject.toml` / `package.json` 配置 → ④ 实跑读数（`ruff check --statistics`、`--show-settings`、路径触发 `paths:`）。

## 2. 已核实属实（不是问题，留作基线）

| 项 | 证据 |
|---|---|
| 根 Ruff 规则显式固化 | `pyproject.toml:91-100`，`line-length=120` / `py311` / `select=["E4","E7","E9","F","I","BLE001","S110"]` |
| `lint` 除 Ruff 外串 6 个自建门禁 | `Makefile:9-16`（架构 / tokenizer 等价 / no-local-tokenizer / migration refs / public mirror / graph state boundary） |
| 测试分 10 个独立 session，`ci` 任一失败即中断 | `Makefile:59-69` + `:180`（`ci: lint test-core eval` + `uv lock --check`） |
| 前端门禁链完整 | `Makefile:193-201`（tokens / events / ui-consistency / eslint / vue-tsc / verify:sse / build）；`web/package.json:11-22` |
| 全根 lint 当前真绿 | 实跑 `uv run --with ruff ruff check . --statistics` ⇒ 退出码 0、无输出 |
| 子包配置确实有差异 | 9 份 `pyproject.toml`；根 / agent-runtime / agent_federation / exhibition-agent / knowledge-service 有独立 `[tool.ruff]`，kefu / nl2sql 无（依赖根配置） |
| 豁免基线有棘轮纪律 | 根 `pyproject.toml:116-124`、knowledge-service `:99-105` 逐文件 `BLE001`，注释写明只减不增并有收敛计划文档 |
| 架构门禁正则与 AST 混用 | `scripts/lint_architecture.py`：`_PATTERN`（83）、`_FASTAPI_PATTERN`（132）、FS（392-398）、tool monitor（575）为正则；FastAPI telemetry（182-217）为 AST |

## 3. 登记的缺口（按优先级；本轮均不修改）

### G1（高）`make type` 的失败回退会制造"假绿"

- 位置：`Makefile:37`
- 事实：`uv run --with ruff ruff check . --select ALL 2>/dev/null || uv run --with ruff ruff check .` —— `--select ALL` 失败后回退普通规则集并以 0 退出。
- 加重情节：`make type` / `--select ALL` 在 `.github/workflows/` 中**无任何调用**；根配置注释（`pyproject.toml:110-113`）自记 `--select ALL` 下 B008/B017/PERF102/RUF059 有存量 56 条。
- 结论：它既不是类型检查，也不是可靠的全量规则检查；开发者若把它当"全量通过"即为假绿。
- 后续处理方向（不定案）：去掉 `||` 回退，或改名/移出 `type` 目标；不要静默保留回退。

### G2（高）格式检查没有 CI 门禁

- 位置：`Makefile:18-19` 只有 `format`（会写文件），无 `format --check`；workflow 未调用。
- 事实反差：knowledge-service `pyproject.toml:68-69` 注释声称"`ruff format --check` 翻转为 CI 硬门禁（zhiku-ci.yml 不再 continue-on-error）"；但本仓 workflows 列表无 `zhiku-ci.yml`，`agent-platform-ci.yml` 也无该步。
- 结论：格式门禁目前只存在于注释中，CI 实际不检查格式漂移。
- 后续处理方向：在 `ci` 加只读的 `ruff format --check` 步骤，并订正 knowledge-service 的过时注释。

### G3（高）CI 触发路径未覆盖门禁脚本自身变更

- 位置：`.github/workflows/agent-platform-ci.yml:10-27` 与 `:29-46` 两处 `paths:`
- 事实：`paths` 只点名 `scripts/ha_real_kill_verify.py`、`scripts/check_doc_sync.py` 两个脚本；而 `make lint` 还跑 `lint_architecture.py`、`check_tokenizer_equivalence.py`、`lint_no_local_tokenizer.py`、`lint_migration_refs.py`、`lint_public_mirror.py`、`lint_graph_state_boundary.py` 六个脚本。改这些脚本本身**不触发 CI**（除非同时改 packages/applications/docs 等路径）。
- 结论：门禁代码的改动绕过了门禁自己被执行的条件，与项目"量具必须能咬、判据必须进 rc"纪律同类。
- 后续处理方向：`paths` 补 `scripts/**`（或按门禁脚本清单补全），并在 workflow_call 侧同样覆盖。

### G4（中）报告提出的"子项目 Ruff 配置分叉"目前是风险、不是现症

- 核查：配置差异属实（见 §2），但全根 `ruff check . --statistics` 实跑 rc=0 且零违规；`--show-settings` 显示 knowledge-service 文件 `line_length=120` 生效。
- 结论：当前没有因配置差异造成的门禁红项或假绿；统一配置应作为后续收敛项，不列为本轮必修。

### G5（中）豁免台账与注释卫生

- 事实：逐文件豁免存在且注释标明"只减不增"，但没有统一字段化台账（reason / owner / 移除条件）；部分源码注释含长段历史演进（如 `scripts/lint_architecture.py` 的 P/L 编号背景）。
- 结论：属可维护性问题，不影响当前门禁正确性；与报告 P1/P2 判断一致。

### G6（中）架构门禁语义规则仍以正则为主

- 事实：`lint_architecture.py` 中函数调用边界、FS containment、tool monitor 等用正则，FastAPI telemetry 用 AST。
- 结论：报告"规则描述代码语义就不应长期依赖文本匹配"成立；建议后续按规则类型逐步迁 AST，不必一次全改。

## 4. 与报告判断的差异（订正口径）

- 报告把"子项目配置不统一"列为 P1 主问题；从 CI 实跑看，当前全根 lint 绿、子包差异未造成假绿 ⇒ 真正应排前面的是 G1/G2/G3 三个"CI 实际没覆盖或会返回假绿"的缺口。这与 `AGENTS.md`「不投票的读数不是门禁」「交付前回答不了遮好了吗就是量具瞎」是同一条纪律。
- 报告未点名 G3（CI `paths` 对门禁脚本覆盖不全），本件补登。

## 5. 本轮不改代码（用户决定）

- 不修改 `Makefile`、workflow、任何 `pyproject.toml` 或源码；不新增门禁脚本。
- 不新增 `docs/TODO.md` 开项（该文件有 `recount_todo_index.py` / `DECLARED_TOTAL` 计数纪律，新增开项会打破口径）；本件按 dated 快照留档即可。
- 后续动工时另立小方案（G1/G2/G3 均为小改，可本机验证），逐条翻状态不在此件内做。

## 6. 复现命令（本机 Windows）

```cmd
cd /d d:\Study\github\agent-platform
uv run --with ruff ruff check . --statistics
findstr /s /n "make type\|ruff check . --select ALL\|format --check" .github/workflows Makefile
```

`paths:` 覆盖直接读 `.github/workflows/agent-platform-ci.yml:10-27`；格式检查缺位直接读 `Makefile:18-19` 与 `:193-201`。
