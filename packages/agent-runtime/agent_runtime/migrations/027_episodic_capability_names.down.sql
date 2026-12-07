-- v27 down: 只删除 capability_names，保留历史 skill_names
ALTER TABLE episodic_memories DROP COLUMN IF EXISTS capability_names;
