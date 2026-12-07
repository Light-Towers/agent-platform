-- v27: episodic_memories 增加 capability_names，兼容 memory_pg 读写契约。
ALTER TABLE episodic_memories
    ADD COLUMN IF NOT EXISTS capability_names JSONB NOT NULL DEFAULT '[]'::jsonb;

UPDATE episodic_memories
SET capability_names = skill_names
WHERE capability_names = '[]'::jsonb AND skill_names <> '[]'::jsonb;
