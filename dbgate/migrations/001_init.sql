-- 租户
CREATE TABLE IF NOT EXISTS tenants (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at REAL NOT NULL
);

-- 访问令牌（只存 SHA-256，不存明文）
CREATE TABLE IF NOT EXISTS tokens (
    token_hash TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES tenants(id),
    role TEXT NOT NULL,
    created_at REAL NOT NULL
);

-- 示例业务表：应用数据
CREATE TABLE IF NOT EXISTS app_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id TEXT NOT NULL,
    title TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- Agent 任务状态
CREATE TABLE IF NOT EXISTS agent_tasks (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    payload TEXT,
    result TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- Agent 记忆（带版本号与过期时间）
CREATE TABLE IF NOT EXISTS agent_memory (
    tenant_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    expires_at REAL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (tenant_id, agent, key)
);

-- 审计日志（成功与拒绝都记）
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    tenant_id TEXT,
    role TEXT,
    op TEXT NOT NULL,
    table_name TEXT NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT,
    ms REAL NOT NULL
);
