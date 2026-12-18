-- v40 down: 撤销 Release 删除保护（明确是撤销数据保护，不作日常操作）
DO $$
DECLARE
    fk RECORD;
BEGIN
    FOR fk IN
        SELECT conname
        FROM pg_constraint
        WHERE contype = 'f'
          AND confdeltype = 'r'
          AND conrelid = 'public.releases'::regclass
          AND confrelid = 'public.release_artifacts'::regclass
    LOOP
        EXECUTE format('ALTER TABLE releases DROP CONSTRAINT %I', fk.conname);
        EXECUTE format(
            'ALTER TABLE releases ADD CONSTRAINT %I '
            || 'FOREIGN KEY (tenant_id, artifact_id) '
            || 'REFERENCES release_artifacts(tenant_id, id) ON DELETE CASCADE',
            fk.conname
        );
    END LOOP;
END $$;

DROP TRIGGER IF EXISTS trg_releases_no_delete ON releases;
DROP FUNCTION IF EXISTS agent_release_fact_no_delete();
