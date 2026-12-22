-- Phase 4: digital workforce (ADR-0007).
--
-- Platform table (no row-level security, no business data): worker_credential, because a worker
-- is authenticated before its tenant is known.
-- Tenant tables (row-level security, composite foreign keys): workers, their events, worker tasks
-- and execution evidence.

-- ---------------------------------------------------------------------------------------------
-- Permissions
-- ---------------------------------------------------------------------------------------------
INSERT INTO permission (code, description) VALUES
    ('worker:read',   'View workers, their status, tasks and events'),
    ('worker:manage', 'Create workers, issue registration keys, set maintenance, quarantine and revoke workers');

INSERT INTO role_permission (role_id, permission_code) VALUES
    -- Tenant Administrator: everything.
    ('00000000-0000-7000-8000-000000000001', 'worker:read'),
    ('00000000-0000-7000-8000-000000000001', 'worker:manage'),
    -- Automation Developer, Viewer and Auditor: read only.
    ('00000000-0000-7000-8000-000000000002', 'worker:read'),
    ('00000000-0000-7000-8000-000000000003', 'worker:read'),
    ('00000000-0000-7000-8000-000000000004', 'worker:read');

-- ---------------------------------------------------------------------------------------------
-- Workers
-- ---------------------------------------------------------------------------------------------
CREATE TABLE worker (
    id                   uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id            uuid        NOT NULL REFERENCES tenant (id),
    name                 text        NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
    description          text        NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
    pool                 text        NOT NULL DEFAULT 'default' CHECK (pool ~ '^[a-z0-9][a-z0-9-]{0,39}$'),
    status               text        NOT NULL CHECK (status IN ('PENDING_REGISTRATION', 'ACTIVE', 'REVOKED')),
    maintenance          boolean     NOT NULL DEFAULT false,
    quarantined          boolean     NOT NULL DEFAULT false,
    quarantine_reason    text,
    consecutive_failures integer     NOT NULL DEFAULT 0,
    -- Reported by the worker program.
    capabilities         text[]      NOT NULL DEFAULT '{}',
    agent_version        text,
    os                   text,
    host_name            text,
    session_type         text CHECK (session_type IN ('ATTENDED', 'UNATTENDED')),
    slots                integer     NOT NULL DEFAULT 1 CHECK (slots BETWEEN 1 AND 16),
    registered_at        timestamptz,
    heartbeat_at         timestamptz,
    created_by           uuid REFERENCES app_user (id),
    created_at           timestamptz NOT NULL,
    updated_at           timestamptz NOT NULL,
    version              bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, name)
);

-- Credentials, looked up before the tenant is known. Only hashes are stored.
CREATE TABLE worker_credential (
    worker_id               uuid PRIMARY KEY REFERENCES worker (id),
    tenant_id               uuid        NOT NULL REFERENCES tenant (id),
    registration_key_hash   text CHECK (registration_key_hash ~ '^[0-9a-f]{64}$'),
    registration_expires_at timestamptz,
    secret_hash             text CHECK (secret_hash ~ '^[0-9a-f]{64}$'),
    revoked_at              timestamptz,
    updated_at              timestamptz NOT NULL
);
CREATE UNIQUE INDEX worker_credential_key_idx ON worker_credential (registration_key_hash)
    WHERE registration_key_hash IS NOT NULL;

-- Worker history, append-only.
CREATE TABLE worker_event (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL,
    worker_id   uuid        NOT NULL,
    event       text        NOT NULL,
    message     text        NOT NULL DEFAULT '',
    details     jsonb       NOT NULL DEFAULT '{}',
    actor_label text        NOT NULL,
    occurred_at timestamptz NOT NULL,
    FOREIGN KEY (tenant_id, worker_id) REFERENCES worker (tenant_id, id)
);
CREATE INDEX worker_event_worker_idx ON worker_event (tenant_id, worker_id, occurred_at DESC);

-- ---------------------------------------------------------------------------------------------
-- Worker tasks: one per WORKER wait of an execution
-- ---------------------------------------------------------------------------------------------
ALTER TABLE execution_wait DROP CONSTRAINT execution_wait_kind_check;
ALTER TABLE execution_wait ADD CONSTRAINT execution_wait_kind_check
    CHECK (kind IN ('TIMER', 'APPROVAL', 'DEADLINE', 'WORKER'));

ALTER TABLE engine_task DROP CONSTRAINT engine_task_kind_check;
ALTER TABLE engine_task ADD CONSTRAINT engine_task_kind_check
    CHECK (kind IN ('ADVANCE', 'TIMEOUT', 'FIRE_TRIGGER', 'DISPATCH_QUEUE', 'WORKER_LEASE'));

CREATE TABLE worker_task (
    id               uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id        uuid        NOT NULL,
    execution_id     uuid        NOT NULL,
    wait_key         text        NOT NULL,
    node_id          text        NOT NULL,
    label            text        NOT NULL DEFAULT '',
    capability       text        NOT NULL,
    pool             text,
    interactive      boolean     NOT NULL DEFAULT false,
    priority         integer     NOT NULL DEFAULT 50,
    payload          jsonb       NOT NULL,
    status           text        NOT NULL CHECK (status IN ('QUEUED', 'ASSIGNED', 'RUNNING', 'SUCCEEDED', 'FAILED',
                         'UNKNOWN', 'CANCELLED')),
    worker_id        uuid,
    assignments      integer     NOT NULL DEFAULT 0,
    lease_until      timestamptz,
    cancel_requested boolean     NOT NULL DEFAULT false,
    result           jsonb,
    created_at       timestamptz NOT NULL,
    assigned_at      timestamptz,
    started_at       timestamptz,
    finished_at      timestamptz,
    UNIQUE (tenant_id, id),
    UNIQUE (execution_id, wait_key),
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id),
    FOREIGN KEY (tenant_id, worker_id) REFERENCES worker (tenant_id, id),
    CHECK ((status IN ('ASSIGNED', 'RUNNING')) = (lease_until IS NOT NULL)),
    CHECK ((status IN ('SUCCEEDED', 'FAILED', 'UNKNOWN', 'CANCELLED')) = (finished_at IS NOT NULL))
);
CREATE INDEX worker_task_queued_idx ON worker_task (tenant_id, capability, priority DESC, created_at)
    WHERE status = 'QUEUED';
CREATE INDEX worker_task_worker_idx ON worker_task (tenant_id, worker_id, created_at DESC);
CREATE INDEX worker_task_execution_idx ON worker_task (tenant_id, execution_id);

-- ---------------------------------------------------------------------------------------------
-- Evidence (screenshots, worker logs) attached to executions
-- ---------------------------------------------------------------------------------------------
CREATE TABLE execution_evidence (
    id             uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id      uuid        NOT NULL,
    execution_id   uuid        NOT NULL,
    worker_task_id uuid        NOT NULL,
    worker_id      uuid        NOT NULL,
    kind           text        NOT NULL CHECK (kind IN ('SCREENSHOT', 'LOG')),
    name           text        NOT NULL CHECK (length(name) BETWEEN 1 AND 200),
    content_type   text        NOT NULL CHECK (content_type IN ('image/png', 'text/plain')),
    size_bytes     integer     NOT NULL CHECK (size_bytes BETWEEN 1 AND 5242880),
    sha256         text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    content        bytea       NOT NULL,
    created_at     timestamptz NOT NULL,
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id),
    FOREIGN KEY (tenant_id, worker_task_id) REFERENCES worker_task (tenant_id, id),
    FOREIGN KEY (tenant_id, worker_id) REFERENCES worker (tenant_id, id),
    CHECK (octet_length(content) = size_bytes)
);
CREATE INDEX execution_evidence_execution_idx ON execution_evidence (tenant_id, execution_id, created_at);

-- Evidence is immutable once stored.
CREATE FUNCTION execution_evidence_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'execution evidence is immutable';
END
$$;
CREATE TRIGGER execution_evidence_no_update BEFORE UPDATE OR DELETE ON execution_evidence
    FOR EACH ROW EXECUTE FUNCTION execution_evidence_immutable();

-- ---------------------------------------------------------------------------------------------
-- Row-level security and grants
-- ---------------------------------------------------------------------------------------------
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['worker', 'worker_event', 'worker_task', 'execution_evidence']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
                       'WITH CHECK (tenant_id = current_tenant_id())', t);
    END LOOP;
END
$$;

GRANT SELECT, INSERT, UPDATE ON worker, worker_credential, worker_task TO studio_app;
GRANT SELECT, INSERT ON worker_event, execution_evidence TO studio_app;
