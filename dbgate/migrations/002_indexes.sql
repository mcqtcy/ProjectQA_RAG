-- 所有查询都带 tenant_id 等值条件，先建租户前缀索引
CREATE INDEX IF NOT EXISTS idx_items_tenant_title ON app_items(tenant_id, title);
CREATE INDEX IF NOT EXISTS idx_tasks_tenant_status ON agent_tasks(tenant_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_tenant_agent ON agent_tasks(tenant_id, agent);
CREATE INDEX IF NOT EXISTS idx_memory_tenant_agent ON agent_memory(tenant_id, agent);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
