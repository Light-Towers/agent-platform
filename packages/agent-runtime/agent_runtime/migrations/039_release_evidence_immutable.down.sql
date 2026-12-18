-- v39 down: 撤销 append-only 保护与 RESTRICT（回到 028/031 的 CASCADE 形态）
ALTER TABLE release_audit_events DROP COLUMN IF EXISTS payload;
ALTER TABLE release_gate_evidence DROP COLUMN IF EXISTS evidence_snapshot;

DO $$
DECLARE
    rec RECORD;
    t text;
BEGIN
    FOR rec IN
        SELECT conrelid::regclass AS child, conname,
               split_part(conrelid::regclass::text, '.', 2) AS child_name
        FROM pg_constraint
        WHERE contype = 'f'
          AND confdeltype = 'r'
          AND split_part(conrelid::regclass::text, '.', 2) IN (
              'release_deployments', 'release_audit_events',
              'quality_approvals', 'release_gate_evidence'
          )
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', rec.child, rec.conname);
        IF rec.child_name = 'quality_approvals' THEN
            EXECUTE 'ALTER TABLE quality_approvals ADD CONSTRAINT quality_approvals_gate_fkey '
                 || 'FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE CASCADE';
        ELSIF rec.child_name = 'release_gate_evidence' THEN
            EXECUTE 'ALTER TABLE release_gate_evidence ADD CONSTRAINT release_gate_evidence_gate_fkey '
                 || 'FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE CASCADE';
        ELSE
            EXECUTE format(
                'ALTER TABLE %s ADD CONSTRAINT %I '
                || 'FOREIGN KEY (tenant_id, release_id, environment) '
                || 'REFERENCES releases(tenant_id, id, environment) ON DELETE CASCADE',
                rec.child, rec.conname
            );
        END IF;
    END LOOP;

    FOREACH t IN ARRAY ARRAY[
        'release_audit_events', 'quality_approvals', 'release_gate_evidence'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_%I_immutable ON %I', t || '_immutable', t);
    END LOOP;
    EXECUTE 'DROP TRIGGER IF EXISTS trg_release_deployments_no_delete ON release_deployments';
END $$;

DROP TRIGGER IF EXISTS trg_release_gates_terminal_immutable ON release_gates;
DROP FUNCTION IF EXISTS agent_release_gate_terminal_immutable();
DROP TRIGGER IF EXISTS trg_eval_case_immutable ON evaluation_cases;
DROP FUNCTION IF EXISTS agent_eval_case_immutable();
DROP TRIGGER IF EXISTS trg_eval_run_identity_immutable ON evaluation_runs;
DROP FUNCTION IF EXISTS agent_eval_run_identity_immutable();
DROP FUNCTION IF EXISTS agent_release_fact_immutable();
DROP FUNCTION IF EXISTS agent_release_no_delete();
