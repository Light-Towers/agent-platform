-- v40: Release 主表删除保护（审查 A2）
--
-- 031 中 releases.artifact_id → release_artifacts 仍是 ON DELETE CASCADE；039
-- 只保护了四张子表，未覆盖 releases 自身。正常创建的 Release 因有审计子记录
-- 会被 RESTRICT 间接挡住，但无审计的历史/导入 Release 仍可能被 Artifact 删除级联清除。
--
-- 本迁移只做两件事：
--   1) releases.artifact_id FK 改为 RESTRICT（Artifact 不得级联删 Release）
--   2) releases 禁止 DELETE（状态流转 UPDATE 仍允许）
-- 不新增实体、不改任何状态机与判决语义。

DO $$
DECLARE
    fk RECORD;
BEGIN
    FOR fk IN
        SELECT conname
        FROM pg_constraint
        WHERE contype = 'f'
          AND confdeltype = 'c'
          AND conrelid = 'public.releases'::regclass
          AND confrelid = 'public.release_artifacts'::regclass
    LOOP
        EXECUTE format('ALTER TABLE releases DROP CONSTRAINT %I', fk.conname);
        EXECUTE format(
            'ALTER TABLE releases ADD CONSTRAINT %I '
            || 'FOREIGN KEY (tenant_id, artifact_id) '
            || 'REFERENCES release_artifacts(tenant_id, id) ON DELETE RESTRICT',
            fk.conname
        );
    END LOOP;
END $$;

-- 独立函数：不复用 039 的 agent_release_no_delete()，否则 039 down 的
-- DROP FUNCTION 会因 040 触发器依赖而失败（真 PG CI 50235122367 实测）。
CREATE OR REPLACE FUNCTION agent_release_fact_no_delete() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'V1: % records must not be deleted', TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_releases_no_delete ON releases;
CREATE TRIGGER trg_releases_no_delete
    BEFORE DELETE ON releases
    FOR EACH ROW EXECUTE FUNCTION agent_release_fact_no_delete();
