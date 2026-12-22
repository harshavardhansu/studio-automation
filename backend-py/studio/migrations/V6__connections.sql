-- Phase 5: connections to external systems (ADR-0011). Settings only; secrets stay in the secret store.

INSERT INTO permission (code, description) VALUES
    ('connection:read',   'View connections to external systems, their settings and health'),
    ('connection:manage', 'Create, change, test and delete connections');

INSERT INTO role_permission (role_id, permission_code) VALUES
    -- Tenant Administrator: everything.
    ('00000000-0000-7000-8000-000000000001', 'connection:read'),
    ('00000000-0000-7000-8000-000000000001', 'connection:manage'),
    -- Automation Developer and Auditor: read only.
    ('00000000-0000-7000-8000-000000000002', 'connection:read'),
    ('00000000-0000-7000-8000-000000000004', 'connection:read');

CREATE TABLE connection (
    id                     uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id              uuid        NOT NULL REFERENCES tenant (id),
    name                   text        NOT NULL CHECK (name ~ '^[A-Za-z_][A-Za-z0-9_]{0,63}$'),
    description            text        NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
    connector              text        NOT NULL CHECK (connector ~ '^[a-z][a-z0-9-]{0,24}$'),
    connector_version      integer     NOT NULL CHECK (connector_version >= 1),
    -- Null: tenant-wide. Otherwise used in that environment, before a tenant-wide one.
    environment_id         uuid,
    config                 jsonb       NOT NULL,
    credential_id          uuid,
    -- Only workers of this pool can reach the system. Null: any pool.
    pool                   text CHECK (pool ~ '^[a-z0-9][a-z0-9-]{0,39}$'),
    operations_per_minute  integer CHECK (operations_per_minute BETWEEN 1 AND 10000),
    -- Regular checks. Null: only when somebody asks for one.
    check_interval_minutes integer CHECK (check_interval_minutes BETWEEN 5 AND 1440),
    enabled                boolean     NOT NULL DEFAULT true,
    health                 text        NOT NULL DEFAULT 'UNKNOWN' CHECK (health IN ('UNKNOWN', 'OK', 'FAILED')),
    health_message         text        NOT NULL DEFAULT '',
    health_at              timestamptz,
    updated_by             uuid REFERENCES app_user (id),
    created_at             timestamptz NOT NULL,
    updated_at             timestamptz NOT NULL,
    version                bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    UNIQUE NULLS NOT DISTINCT (tenant_id, name, environment_id),
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id),
    FOREIGN KEY (tenant_id, credential_id) REFERENCES credential (tenant_id, id)
);

-- Connection tests, run by workers. The newest rows are the connection's history.
CREATE TABLE connection_check (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid        NOT NULL,
    connection_id uuid        NOT NULL,
    status        text        NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'OK', 'FAILED')),
    requested_by  text        NOT NULL,
    worker_id     uuid,
    message       text        NOT NULL DEFAULT '',
    duration_ms   integer,
    created_at    timestamptz NOT NULL,
    expires_at    timestamptz NOT NULL,
    finished_at   timestamptz,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, connection_id) REFERENCES connection (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, worker_id) REFERENCES worker (tenant_id, id),
    CHECK ((status IN ('OK', 'FAILED')) = (finished_at IS NOT NULL))
);
CREATE INDEX connection_check_connection_idx ON connection_check (tenant_id, connection_id, created_at DESC);
CREATE UNIQUE INDEX connection_check_open_idx ON connection_check (connection_id) WHERE status IN ('QUEUED', 'RUNNING');

-- Rate limits per connection, applied when tasks are handed out. No foreign key: history outlives connections.
ALTER TABLE worker_task ADD COLUMN connection_id uuid;
ALTER TABLE worker_task ADD COLUMN operations_per_minute integer;
CREATE INDEX worker_task_connection_idx ON worker_task (tenant_id, connection_id, assigned_at)
    WHERE connection_id IS NOT NULL;

ALTER TABLE connection ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON connection USING (tenant_id = current_tenant_id())
    WITH CHECK (tenant_id = current_tenant_id());
ALTER TABLE connection_check ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON connection_check USING (tenant_id = current_tenant_id())
    WITH CHECK (tenant_id = current_tenant_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON connection, connection_check TO studio_app;
