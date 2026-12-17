-- 任务队列与断点续跑：领取租约、尝试次数、续跑检查点、最后一次错误
ALTER TABLE agent_tasks ADD COLUMN worker TEXT;
ALTER TABLE agent_tasks ADD COLUMN leased_until REAL;
ALTER TABLE agent_tasks ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agent_tasks ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 3;
ALTER TABLE agent_tasks ADD COLUMN checkpoint TEXT;
ALTER TABLE agent_tasks ADD COLUMN last_error TEXT;

CREATE INDEX IF NOT EXISTS idx_task_queue ON agent_tasks(status, created_at);
