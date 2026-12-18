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
        SELECT conrelid::regclass AS child, conname,
               split_part(conrelid::regclass::text, '.', 2) AS child_name
        FROM pg_constraint
        WHERE contype = 'f'
          AND confdeltype = 'c'
          AND split_part(conrelid::regclass::text, '.', 2) IN (
              'release_deployments', 'release_audit_events',
              'quality_approvals', 'release_gate_evidence'
          )
    LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I', rec.child, rec.conname);
        -- 重建为 RESTRICT：按子表字段与父表引用重建（字段固定，见 028/031）
        IF rec.child_name = 'quality_approvals' THEN
            EXECUTE 'ALTER TABLE quality_approvals ADD CONSTRAINT quality_approvals_gate_fkey '
                 || 'FOREIGN KEY (tenant_id, gate_id) REFERENCES release_gates(tenant_id, id) ON DELETE RESTRICT';
        ELSIF rec.child_name = 'release_gate_evidence' THEN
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

-- 1c) 虚拟证据（policy/deployment）保存规范化 Payload 快照，支持后续复核与 replay。
ALTER TABLE release_gate_evidence
    ADD COLUMN IF NOT EXISTS evidence_snapshot JSONB;

-- 2) append-only 触发器：审计与判决事实禁止 UPDATE / DELETE。
--    注意：release_deployments 是有生命周期的业务对象（INTENTED→IN_PROGRESS→
--    SUCCEEDED/FAILED），必须允许受控 UPDATE；只禁止 DELETE 以防部署历史丢失。
CREATE OR REPLACE FUNCTION agent_release_fact_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'V1: % is append-only (UPDATE/DELETE forbidden)', TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION agent_release_no_delete() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'V1: % records must not be deleted', TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END;
$$ LANGUAGE plpgsql;

DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'release_audit_events', 'quality_approvals', 'release_gate_evidence'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_%I_immutable ON %I', t || '_immutable', t);
        EXECUTE format(
            'CREATE TRIGGER trg_%I_immutable BEFORE UPDATE OR DELETE ON %I '
            || 'FOR EACH ROW EXECUTE FUNCTION agent_release_fact_immutable()',
            t || '_immutable', t
        );
    END LOOP;

    -- 部署事实：只禁止删除，保留状态流转能力
    -- 两个名字都 DROP：旧名兼容历史，新名保证 up 重跑幂等（真 PG 实测曾因漏 drop 报 DuplicateObject）
    EXECUTE 'DROP TRIGGER IF EXISTS trg_release_deployments_immutable ON release_deployments';
    EXECUTE 'DROP TRIGGER IF EXISTS trg_release_deployments_no_delete ON release_deployments';
    EXECUTE 'CREATE TRIGGER trg_release_deployments_no_delete BEFORE DELETE ON release_deployments '
         || 'FOR EACH ROW EXECUTE FUNCTION agent_release_no_delete()';
END $$;

-- 3) Gate 终态不可变：PENDING Gate 可正常构建；一旦产生终态判决，
--    禁止任何 UPDATE/DELETE（含并发 upsert 与服务层重判的兜底）。
CREATE OR REPLACE FUNCTION agent_release_gate_terminal_immutable() RETURNS trigger AS $$
BEGIN
    IF OLD.decision IS NOT NULL AND OLD.decision <> 'PENDING' THEN
        RAISE EXCEPTION 'V1: terminal Gate % is immutable (decision=%)', OLD.id, OLD.decision
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_release_gates_terminal_immutable ON release_gates;
CREATE TRIGGER trg_release_gates_terminal_immutable
    BEFORE UPDATE OR DELETE ON release_gates
    FOR EACH ROW EXECUTE FUNCTION agent_release_gate_terminal_immutable();

-- 4) 完成态 Run 的 Case 集合是不可变评测事实：Coverage 复核依赖它，禁止完成后篡改。
CREATE OR REPLACE FUNCTION agent_eval_case_immutable() RETURNS trigger AS $$
DECLARE
    st text;
BEGIN
    SELECT run_status INTO st FROM evaluation_runs WHERE id = OLD.run_id;
    IF st IN ('COMPLETED','CANCELLED') THEN
        RAISE EXCEPTION 'V1: evaluation cases of % Run % are immutable', st, OLD.run_id
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_eval_case_immutable ON evaluation_cases;
CREATE TRIGGER trg_eval_case_immutable
    BEFORE UPDATE OR DELETE ON evaluation_cases
    FOR EACH ROW EXECUTE FUNCTION agent_eval_case_immutable();
