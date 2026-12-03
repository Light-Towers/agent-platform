#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dockerfile 依赖层拆分守门（plan-nl2sql-docker-layer-split-2026-12-01）。

防止回归到"COPY 整包源码 → pip install → 改一行 .py 重下 100+ 包"的慢构建形状。
根 Dockerfile 已用骨架范式（line 102-123）；本门禁把同一纪律钉到 nl2sql 镜像。

判据（对 Dockerfile.nl2sql-service 的指令顺序）：
1. 存在骨架 COPY（pyproject.toml + nl2sql_service/__init__.py），且在 pip install 依赖之前；
2. 不存在"骨架之前就 COPY 整包 applications/nl2sql-service"（会打掉依赖层缓存）；
3. 真代码 COPY 之后有 `pip install --no-deps --force-reinstall`（只重装本体）；
4. extras 声明位未漂移（otel/huggingface 在 nl2sql 本包等）——防未知 extra 静默丢失。

自证：注入违规样本必须报红（证明判据能咬，不是空转门禁）。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = ROOT / "Dockerfile.nl2sql-service"


def _is_code_line(line: str) -> bool:
    s = line.strip()
    return bool(s) and not s.startswith("#")


def check(text: str) -> list[str]:
    """返回违规列表；空 = 通过。纯判定函数，自证与真面共用同一把尺。"""
    lines = [ln for ln in text.splitlines() if _is_code_line(ln)]
    violations: list[str] = []

    def idx(pred) -> int | None:
        for i, line in enumerate(lines):
            if pred(line):
                return i
        return None

    def is_full_copy(line: str) -> bool:
        return ("COPY applications/nl2sql-service " in line
                and "pyproject.toml" not in line and "__init__.py" not in line)

    i_pyproject = idx(lambda line: "applications/nl2sql-service/pyproject.toml" in line and "COPY" in line)
    i_init = idx(lambda line: "nl2sql_service/__init__.py" in line and "COPY" in line)
    i_full_copy = idx(is_full_copy)
    # 依赖层标志：nl2sql-service[otel,huggingface] 单独成行（pip install 跨行续行），不要求同行有 pip install
    i_pip_install = idx(lambda line: "nl2sql-service[otel,huggingface]" in line)
    i_reinstall = idx(lambda line: "--no-deps" in line and "--force-reinstall" in line and "pip install" in line)

    if i_pyproject is None or i_init is None:
        violations.append("缺骨架 COPY（pyproject.toml / nl2sql_service/__init__.py）——无法独立装依赖层")
    if i_pip_install is None:
        violations.append("缺 `./applications/nl2sql-service[otel,huggingface]`（依赖层安装）")
    if i_full_copy is None:
        violations.append("缺真代码 COPY applications/nl2sql-service（代码层）")
    if i_reinstall is None:
        violations.append("缺 `pip install --no-deps --force-reinstall`（代码层只重装本体）")

    # 顺序判据（仅在关键行都在时判，避免缺行时误报顺序）
    if None not in (i_pyproject, i_init, i_pip_install, i_full_copy, i_reinstall):
        if not (i_pyproject < i_pip_install and i_init < i_pip_install):
            violations.append("骨架 COPY 必须在依赖安装之前（否则依赖层拿不到清单）")
        if not (i_pip_install < i_full_copy < i_reinstall):
            violations.append("顺序必须为 骨架COPY → 装依赖 → 真代码COPY → --no-deps重装")
    if i_full_copy is not None and i_pip_install is not None and i_full_copy < i_pip_install:
        violations.append("真代码 COPY 在依赖安装之前——改 .py 会打掉依赖层缓存（构建慢根因）")
    # 重复整包 COPY 检查（代码层应在依赖层之后有且仅有一次）
    full_copies = [line for line in lines if is_full_copy(line)]
    if len(full_copies) > 1:
        violations.append("真代码 COPY 出现多次——层顺序可能被破坏")

    # extras 声明位：未知 extra 会被 pip 静默告警，构建绿但镜像缺包
    required_extras = [
        "nl2sql-service[otel,huggingface]",
        "agent-core[memory-embed-local,tracing]",
        "agent-runtime[identity]",
    ]
    for extra in required_extras:
        if extra not in text:
            violations.append(f"extras 声明位缺失/漂移：{extra}")

    return violations


def check_root_packages(text: str) -> list[str]:
    """根 Dockerfile 的 packages 层判据（plan-root-docker-layer-split-2026-12-02）：
    骨架 COPY（pyproject + __init__）在依赖 pip install 之前，真 packages COPY 在之后 + --no-deps 重装。"""
    lines = [ln for ln in text.splitlines() if _is_code_line(ln)]
    violations: list[str] = []

    def idx(pred) -> int | None:
        for i, line in enumerate(lines):
            if pred(line):
                return i
        return None

    # 骨架：三个包的 pyproject + __init__ COPY
    skeleton = all(
        idx(lambda line: f"COPY packages/{p}/{f}" in line.strip()) is not None
        for p, f in [
            ("agent-core", "pyproject.toml"), ("agent-core", "agent_core/__init__.py"),
            ("shared-schemas", "shared_schemas/__init__.py"),
            ("agent-runtime", "pyproject.toml"), ("agent-runtime", "agent_runtime/__init__.py"),
        ]
    )
    if not skeleton:
        violations.append("根 Dockerfile 缺 packages 骨架 COPY（pyproject + __init__）——改 packages 代码会打掉 pip 层")
    # pip install 与包路径跨行（RUN pip install \ 换行后才是路径），只找路径所在行
    i_pip = idx(lambda line: "packages/agent-core[memory-embed-local]" in line)
    i_full = idx(lambda line: line.strip().startswith("COPY packages/agent-core ./packages/agent-core"))
    # 真代码重装层是跨行 RUN：先找 --no-deps --force-reinstall 的 RUN 行，再看其后 3 行内有无 packages 路径
    i_reinstall = idx(lambda line: "--no-deps" in line and "--force-reinstall" in line and "pip install" in line)
    if i_reinstall is not None and not any(
        "packages/agent-core" in line for line in lines[i_reinstall:i_reinstall + 3]
    ):
        i_reinstall = None
    if i_pip is None or i_full is None or i_reinstall is None:
        violations.append("根 Dockerfile 缺 packages 真代码重装层（COPY 全包 + pip install --no-deps --force-reinstall）")
    elif not (i_pip < i_full < i_reinstall):
        violations.append("根 Dockerfile 顺序错误：必须 骨架COPY → pip装依赖 → 真packagesCOPY → --no-deps重装")
    return violations


def main() -> int:
    if not DOCKERFILE.is_file():
        print(f"FAIL: 缺 {DOCKERFILE}")
        return 1

    text = DOCKERFILE.read_text(encoding="utf-8")

    # 自证：注入违规样本必须报红（同一把尺）。样本故意把真代码 COPY 放在 pip 之前。
    bad = "\n".join([
        "COPY applications/nl2sql-service/pyproject.toml ./applications/nl2sql-service/",
        "COPY applications/nl2sql-service/nl2sql_service/__init__.py ./applications/nl2sql-service/nl2sql_service/",
        "COPY applications/nl2sql-service ./applications/nl2sql-service",
        "RUN pip install ./applications/nl2sql-service[otel,huggingface]",
        "RUN pip install --no-deps --force-reinstall ./applications/nl2sql-service",
        "RUN pip install ./packages/agent-core[memory-embed-local,tracing]",
        "RUN pip install ./packages/agent-runtime[identity]",
    ])
    selftest = check(bad)
    if not selftest:
        print("FAIL: 自证未报红——门禁是瞎的，不可信")
        return 1
    print(f"  自证：注入违规样本被判据咬住（{len(selftest)} 条），非瞎门禁")

    violations = check(text)
    if violations:
        print("Dockerfile 依赖层拆分违反：")
        for v in violations:
            print(f"  - {v}")
        return 1
    print("Dockerfile.nl2sql-service 依赖层拆分通过：骨架装依赖 / 真代码 --no-deps 重装，层顺序正确")

    # 根 Dockerfile 的 packages 层拆分（同款判据）
    root_df = ROOT / "Dockerfile"
    if not root_df.is_file():
        print(f"FAIL: 缺 {root_df}")
        return 1
    root_text = root_df.read_text(encoding="utf-8")
    # 自证：把真 packages COPY 放在 pip 之前的违规样本必须报红
    bad_root = "\n".join([
        "COPY packages/agent-core/pyproject.toml ./packages/agent-core/",
        "COPY packages/agent-core/agent_core/__init__.py ./packages/agent-core/agent_core/",
        "COPY packages/agent-core ./packages/agent-core",
        "RUN pip install ./packages/agent-core[memory-embed-local]",
    ])
    if not check_root_packages(bad_root):
        print("FAIL: 根 Dockerfile 自证未报红——判据是瞎的")
        return 1
    root_violations = check_root_packages(root_text)
    if root_violations:
        print("根 Dockerfile packages 层拆分违反：")
        for v in root_violations:
            print(f"  - {v}")
        return 1
    print("根 Dockerfile packages 层拆分通过：骨架装依赖 / 真代码 --no-deps 重装，层顺序正确")
    return 0


if __name__ == "__main__":
    sys.exit(main())
