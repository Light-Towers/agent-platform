-- v31 down: 只删除 Release Management 新增对象
DROP TABLE IF EXISTS release_audit_events;
DROP TABLE IF EXISTS release_deployments;
DROP TABLE IF EXISTS releases;
DROP TABLE IF EXISTS release_artifacts;
