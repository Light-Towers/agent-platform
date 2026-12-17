-- v39: Release Assurance V1 — 事实表不可变与审计 append-only 保护
--
-- 修复 CFG-4：031/028 中 release_deployments / release_audit_events /
-- quality_approvals / release_gate_evidence 对父表使用 ON DELETE CASCADE，
-- 删除 Release / Gate / Artifact 会连带删除部署事实、审批与判决证据。
-- V1 要求这些事实不可因父记录删除而消失，且审计不得被 UPDATE/DELETE 改写。
--
-- 采用前向迁移而非改写 031/028（已部署数据库不会重放旧文件）。

-- 1) 把所有引用父表的 FK 级联改为 RESTRICT（动态查找约束名，兼容自动命名）。
DO $$
DECLARE
    rec RECORD;
BEGIN
    FOR rec IN
        SELECT conrelid::regclass AS child, conname
        FROM pg_constraint
        WHERE contype = 'f'
          AND confdeltype = 'c'
          AND conrelid::regclass::text IN (
              'release_deployments', 'release_audit_events',
              'quality_approvals', 'release_gate_evidence'
          )
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', rec.child, rec.conname);
        -- 重建为 RESTRICT：按子表字段与父表引用重建（字段固定，见 028/031）
        IF rec.child::text = 'quality_approvals' THEN
            EXECUTE 'ALTER TABLE quality_approvals ADD CONSTRAINT quality_approvals_gate_fkey '
                 || 'FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE RESTRICT';
        ELSIF rec.child::text = 'release_gate_evidence' THEN
            EXECUTE 'ALTER TABLE release_gate_evidence ADD CONSTRAINT release_gate_evidence_gate_fkey '
                 || 'FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE RESTRICT';
        ELSE
            EXECUTE format(
                'ALTER TABLE %s ADD CONSTRAINT %I '
                || 'FOREIGN KEY (tenant_id, release_id, environment) '
                || 'REFERENCES releases(tenant_id, id, environment) ON DELETE RESTRICT',
                rec.child, rec.conname
            );
        END IF;
    END LOOP;
END $$;

-- 1b) 审计事件保留结构化 payload（与 payload_hash 同时落库），便于还原审批理由、
--     使用的 approval_id、部署结果细节与证据变化原因。不复制大型原始证据。
ALTER TABLE release_audit_events
    ADD COLUMN IF NOT EXISTS payload JSONB NOT NULL DEFAULT '{}'::jsonb;

-- 2) append-only 触发器：审计与判决事实禁止 UPDATE / DELETE。
CREATE OR REPLACE FUNCTION agent_release_fact_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'V1: % is append-only (UPDATE/DELETE forbidden)', TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'release_audit_events', 'release_deployments',
        'quality_approvals', 'release_gate_evidence'
    ] LOOP
        EXECUTE format(
            'DROP TRIGGER IF EXISTS trg_%I_immutable ON %I', t || '_immutable', t
        );
        EXECUTE format(
            'CREATE TRIGGER trg_%I_immutable BEFORE UPDATE OR DELETE ON %I '
            || 'FOR EACH ROW EXECUTE FUNCTION agent_release_fact_immutable()',
            t || '_immutable', t
        );
    END LOOP;
END $$;
