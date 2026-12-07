"""027 迁移静态守门：episodic_memories.capability_names 兼容 memory_pg 契约。"""

from pathlib import Path

import agent_runtime.migrations as migrations


def test_migration_adds_capability_names_and_removes_it_on_down():
    base = Path(migrations.__file__).parent
    up = (base / "027_episodic_capability_names.up.sql").read_text(encoding="utf-8")
    down = (base / "027_episodic_capability_names.down.sql").read_text(encoding="utf-8")

    assert "ADD COLUMN IF NOT EXISTS capability_names JSONB NOT NULL DEFAULT '[]'::jsonb" in up
    assert "SET capability_names = skill_names" in up
    assert "DROP COLUMN IF EXISTS capability_names" in down
