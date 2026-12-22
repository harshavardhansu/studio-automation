-- Phase 3: orchestration engine (ADR-0006).
--
-- Platform tables (no row-level security, no business data): engine_node, engine_task.
-- Tenant tables (row-level security, composite foreign keys): executions and their history,
-- waits, queues, work items, triggers and idempotency keys.

-- ---------------------------------------------------------------------------------------------
-- Permissions
-- ---------------------------------------------------------------------------------------------
INSERT INTO permission (code, description) VALUES
    ('execution:read',   'View executions, their steps, logs and approvals'),
    ('execution:run',    'Start executions of published automation versions'),
    ('execution:manage', 'Cancel, pause, resume and re-run executions'),
    ('queue:read',       'View work queues and work items'),
    ('queue:manage',     'Create and change work queues, add, requeue and cancel work items'),
    ('trigger:manage',   'Create, change, enable and disable schedules and other triggers');

-- Tenant Administrator: everything.
INSERT INTO role_permission (role_id, permission_code)
SELECT '00000000-0000-7000-8000-000000000001', code FROM permission
 WHERE code IN ('execution:read', 'execution:run', 'execution:manage', 'queue:read', 'queue:manage', 'trigger:manage');
-- Automation Developer: builds and operates automations.
INSERT INTO role_permission (role_id, permission_code) VALUES
    ('00000000-0000-7000-8000-000000000002', 'execution:read'),
    ('00000000-0000-7000-8000-000000000002', 'execution:run'),
    ('00000000-0000-7000-8000-000000000002', 'execution:manage'),
    ('00000000-0000-7000-8000-000000000002', 'queue:read'),
    ('00000000-0000-7000-8000-000000000002', 'queue:manage'),
    ('00000000-0000-7000-8000-000000000002', 'trigger:manage'),
    -- Viewer and Auditor: read only.
    ('00000000-0000-7000-8000-000000000003', 'execution:read'),
    ('00000000-0000-7000-8000-000000000003', 'queue:read'),
    ('00000000-0000-7000-8000-000000000004', 'execution:read'),
    ('00000000-0000-7000-8000-000000000004', 'queue:read');

-- Executions reference versions with a composite key, like every other tenant relationship.
ALTER TABLE automation_version ADD CONSTRAINT automation_version_tenant_id_uq UNIQUE (tenant_id, id);

-- ---------------------------------------------------------------------------------------------
-- Engine (platform tables)
-- ---------------------------------------------------------------------------------------------
-- One row per running engine process. Heartbeats let other nodes release a dead node's leases.
CREATE TABLE engine_node (
    id           uuid PRIMARY KEY,
    host         text        NOT NULL,
    started_at   timestamptz NOT NULL,
    heartbeat_at timestamptz NOT NULL,
    stopped_at   timestamptz
);

-- Durable task queue: what to do, for which tenant and subject, and when. Holds no business data,
-- so it needs no row-level security; the engine processes each task inside its tenant's context.
CREATE TABLE engine_task (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    kind        text        NOT NULL CHECK (kind IN ('ADVANCE', 'TIMEOUT', 'FIRE_TRIGGER', 'DISPATCH_QUEUE')),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    subject_id  uuid        NOT NULL,
    due_at      timestamptz NOT NULL,
    priority    integer     NOT NULL DEFAULT 50,
    lease_owner uuid,
    lease_until timestamptz,
    attempts    integer     NOT NULL DEFAULT 0,
    last_error  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (kind, subject_id),
    CHECK ((lease_owner IS NULL) = (lease_until IS NULL))
);
CREATE INDEX engine_task_due_idx ON engine_task (due_at, priority DESC);
CREATE INDEX engine_task_lease_idx ON engine_task (lease_owner) WHERE lease_owner IS NOT NULL;

-- ---------------------------------------------------------------------------------------------
-- Executions
-- ---------------------------------------------------------------------------------------------
CREATE TABLE execution (
    id                    uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id             uuid        NOT NULL,
    workspace_id          uuid        NOT NULL,
    automation_id         uuid        NOT NULL,
    automation_version_id uuid        NOT NULL,
    version_number        integer     NOT NULL,
    definition_hash       text        NOT NULL CHECK (definition_hash ~ '^[0-9a-f]{64}$'),
    environment_id        uuid,
    status                text        NOT NULL CHECK (status IN ('CREATED', 'VALIDATING', 'QUEUED', 'DISPATCHED',
                              'RUNNING', 'WAITING_FOR_APPROVAL', 'RETRYING', 'COMPENSATING', 'SUCCEEDED', 'FAILED',
                              'CANCELLED', 'TIMED_OUT', 'UNKNOWN', 'NEEDS_REVIEW')),
    trigger_type          text        NOT NULL CHECK (trigger_type IN ('MANUAL', 'RERUN', 'SCHEDULE', 'QUEUE',
                              'AUTOMATION_COMPLETED')),
    trigger_id            uuid,
    trigger_key           text,
    work_item_id          uuid,
    rerun_of              uuid,
    chain_depth           integer     NOT NULL DEFAULT 0 CHECK (chain_depth BETWEEN 0 AND 10),
    priority              integer     NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),
    inputs                jsonb       NOT NULL DEFAULT '{}',
    outputs               jsonb,
    error                 jsonb,
    -- Memoized lookups (configuration values, sub-workflow versions) so replays stay deterministic.
    snapshot              jsonb       NOT NULL DEFAULT '{}',
    paused                boolean     NOT NULL DEFAULT false,
    run_as_user_id        uuid REFERENCES app_user (id),
    created_by            uuid REFERENCES app_user (id),
    created_at            timestamptz NOT NULL,
    queued_at             timestamptz,
    started_at            timestamptz,
    ended_at              timestamptz,
    deadline_at           timestamptz,
    updated_at            timestamptz NOT NULL,
    replays               integer     NOT NULL DEFAULT 0,
    engine_attempts       integer     NOT NULL DEFAULT 0,
    next_step_seq         integer     NOT NULL DEFAULT 1,
    version               bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, trigger_key),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_version_id) REFERENCES automation_version (tenant_id, id),
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id),
    FOREIGN KEY (tenant_id, rerun_of) REFERENCES execution (tenant_id, id),
    CHECK ((ended_at IS NULL) = (status NOT IN ('SUCCEEDED', 'FAILED', 'CANCELLED', 'TIMED_OUT', 'UNKNOWN',
                                                 'NEEDS_REVIEW')))
);
CREATE INDEX execution_tenant_time_idx ON execution (tenant_id, created_at DESC);
CREATE INDEX execution_automation_idx ON execution (tenant_id, automation_id, created_at DESC);
CREATE INDEX execution_active_idx ON execution (tenant_id, status) WHERE ended_at IS NULL;
CREATE INDEX execution_work_item_idx ON execution (tenant_id, work_item_id) WHERE work_item_id IS NOT NULL;

-- Every lifecycle transition, append-only.
CREATE TABLE execution_transition (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid        NOT NULL,
    execution_id  uuid        NOT NULL,
    from_status   text,
    to_status     text        NOT NULL,
    reason        text        NOT NULL DEFAULT '',
    actor_user_id uuid REFERENCES app_user (id),
    actor_label   text        NOT NULL,
    occurred_at   timestamptz NOT NULL,
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id)
);
CREATE INDEX execution_transition_idx ON execution_transition (tenant_id, execution_id, occurred_at, id);

-- Executed activities, keyed by their structural key (stable across replays).
CREATE TABLE execution_step (
    tenant_id       uuid        NOT NULL,
    execution_id    uuid        NOT NULL,
    step_key        text        NOT NULL,
    seq             integer     NOT NULL,
    depth           integer     NOT NULL,
    workflow        text        NOT NULL,
    node_id         text        NOT NULL,
    node_type       text        NOT NULL,
    label           text        NOT NULL,
    status          text        NOT NULL CHECK (status IN ('COMPLETED', 'FAILED', 'SKIPPED', 'RUNNING', 'WAITING')),
    context         text        NOT NULL DEFAULT '',
    port            text,
    detail          text,
    variables       jsonb       NOT NULL DEFAULT '{}',
    error           jsonb,
    duration_micros bigint      NOT NULL DEFAULT 0,
    started_at      timestamptz NOT NULL,
    updated_at      timestamptz NOT NULL,
    PRIMARY KEY (execution_id, step_key),
    UNIQUE (execution_id, seq),
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id)
);

CREATE TABLE execution_log (
    tenant_id    uuid        NOT NULL,
    execution_id uuid        NOT NULL,
    step_key     text        NOT NULL,
    seq          integer     NOT NULL,
    depth        integer     NOT NULL,
    node_id      text        NOT NULL,
    level        text        NOT NULL CHECK (level IN ('INFO', 'WARN', 'ERROR')),
    message      text        NOT NULL,
    logged_at    timestamptz NOT NULL,
    PRIMARY KEY (execution_id, step_key),
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id)
);

-- Durable waits: timers, human approvals and deadlines, with their resolutions (the replay history).
CREATE TABLE execution_wait (
    id               uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id        uuid        NOT NULL,
    execution_id     uuid        NOT NULL,
    wait_key         text        NOT NULL,
    kind             text        NOT NULL CHECK (kind IN ('TIMER', 'APPROVAL', 'DEADLINE')),
    node_id          text        NOT NULL,
    label            text        NOT NULL DEFAULT '',
    status           text        NOT NULL CHECK (status IN ('PENDING', 'RESOLVED', 'CANCELLED')),
    due_at           timestamptz,
    request          jsonb       NOT NULL DEFAULT '{}',
    resolution       jsonb,
    created_at       timestamptz NOT NULL,
    resolved_at      timestamptz,
    resolved_by      uuid REFERENCES app_user (id),
    -- The approver role, for approval inboxes.
    assignee_role_id uuid REFERENCES role (id),
    UNIQUE (execution_id, wait_key),
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id),
    CHECK ((status = 'RESOLVED') = (resolution IS NOT NULL))
);
CREATE INDEX execution_wait_pending_idx ON execution_wait (tenant_id, kind, status) WHERE status = 'PENDING';

-- ---------------------------------------------------------------------------------------------
-- Queues and work items
-- ---------------------------------------------------------------------------------------------
CREATE TABLE work_queue (
    id                     uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id              uuid        NOT NULL,
    workspace_id           uuid        NOT NULL,
    name                   text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    description            text        NOT NULL DEFAULT '',
    automation_id          uuid        NOT NULL,
    version_number         integer     NOT NULL CHECK (version_number > 0),
    environment_id         uuid,
    item_argument          text        NOT NULL CHECK (item_argument ~ '^[A-Za-z_][A-Za-z0-9_]{0,63}$'),
    max_concurrency        integer     NOT NULL DEFAULT 1 CHECK (max_concurrency BETWEEN 1 AND 100),
    max_attempts           integer     NOT NULL DEFAULT 3 CHECK (max_attempts BETWEEN 1 AND 20),
    retry_initial_seconds  integer     NOT NULL DEFAULT 30 CHECK (retry_initial_seconds BETWEEN 0 AND 86400),
    retry_backoff          numeric(4,2) NOT NULL DEFAULT 2 CHECK (retry_backoff BETWEEN 1 AND 10),
    status                 text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'ARCHIVED')),
    owner_user_id          uuid        NOT NULL REFERENCES app_user (id),
    created_at             timestamptz NOT NULL DEFAULT now(),
    created_by             uuid        NOT NULL REFERENCES app_user (id),
    updated_at             timestamptz NOT NULL DEFAULT now(),
    version                bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id)
);
CREATE UNIQUE INDEX work_queue_name_uq ON work_queue (tenant_id, workspace_id, lower(name));

CREATE TABLE work_item (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id       uuid        NOT NULL,
    queue_id        uuid        NOT NULL,
    reference       text CHECK (length(reference) BETWEEN 1 AND 200),
    payload         jsonb       NOT NULL,
    priority        integer     NOT NULL DEFAULT 50 CHECK (priority BETWEEN 0 AND 100),
    status          text        NOT NULL DEFAULT 'NEW' CHECK (status IN ('NEW', 'IN_PROGRESS', 'RETRY_PENDING',
                        'SUCCEEDED', 'FAILED', 'DEAD_LETTER', 'CANCELLED')),
    attempts        integer     NOT NULL DEFAULT 0,
    next_attempt_at timestamptz,
    execution_id    uuid,
    result          jsonb,
    last_error      jsonb,
    created_at      timestamptz NOT NULL,
    created_by      uuid REFERENCES app_user (id),
    updated_at      timestamptz NOT NULL,
    version         bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, queue_id) REFERENCES work_queue (tenant_id, id),
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id)
);
-- Duplicate detection: a business reference can be added to a queue only once.
CREATE UNIQUE INDEX work_item_reference_uq ON work_item (queue_id, reference) WHERE reference IS NOT NULL;
CREATE INDEX work_item_ready_idx ON work_item (queue_id, priority DESC, created_at)
    WHERE status IN ('NEW', 'RETRY_PENDING');
CREATE INDEX work_item_queue_status_idx ON work_item (tenant_id, queue_id, status);

ALTER TABLE execution
    ADD FOREIGN KEY (tenant_id, work_item_id) REFERENCES work_item (tenant_id, id);

-- Transaction history of each work item, append-only.
CREATE TABLE work_item_event (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid        NOT NULL,
    work_item_id  uuid        NOT NULL,
    event         text        NOT NULL,
    from_status   text,
    to_status     text        NOT NULL,
    execution_id  uuid,
    detail        text        NOT NULL DEFAULT '',
    actor_user_id uuid REFERENCES app_user (id),
    actor_label   text        NOT NULL,
    occurred_at   timestamptz NOT NULL,
    FOREIGN KEY (tenant_id, work_item_id) REFERENCES work_item (tenant_id, id)
);
CREATE INDEX work_item_event_idx ON work_item_event (tenant_id, work_item_id, occurred_at, id);

-- ---------------------------------------------------------------------------------------------
-- Triggers (schedules and completion triggers)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE automation_trigger (
    id                   uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id            uuid        NOT NULL,
    workspace_id         uuid        NOT NULL,
    automation_id        uuid        NOT NULL,
    version_number       integer     NOT NULL CHECK (version_number > 0),
    environment_id       uuid,
    name                 text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    kind                 text        NOT NULL CHECK (kind IN ('SCHEDULE', 'COMPLETION')),
    enabled              boolean     NOT NULL DEFAULT true,
    inputs               jsonb       NOT NULL DEFAULT '{}',
    -- Runs with this member's authority, re-checked on every fire.
    owner_user_id        uuid        NOT NULL,
    -- SCHEDULE
    schedule_type        text CHECK (schedule_type IN ('ONCE', 'CRON')),
    run_at               timestamptz,
    cron                 text,
    time_zone            text,
    start_at             timestamptz,
    end_at               timestamptz,
    excluded_dates       date[]      NOT NULL DEFAULT '{}',
    misfire_policy       text        NOT NULL DEFAULT 'SKIP' CHECK (misfire_policy IN ('SKIP', 'RUN_ONCE')),
    next_fire_at         timestamptz,
    last_fired_at        timestamptz,
    -- COMPLETION
    source_automation_id uuid,
    source_statuses      text[]      NOT NULL DEFAULT '{}',
    upstream_argument    text CHECK (upstream_argument ~ '^[A-Za-z_][A-Za-z0-9_]{0,63}$'),
    created_at           timestamptz NOT NULL DEFAULT now(),
    created_by           uuid        NOT NULL REFERENCES app_user (id),
    updated_at           timestamptz NOT NULL DEFAULT now(),
    version              bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id),
    FOREIGN KEY (tenant_id, source_automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, owner_user_id) REFERENCES tenant_membership (tenant_id, user_id),
    CHECK (kind <> 'SCHEDULE' OR (schedule_type IS NOT NULL AND
           ((schedule_type = 'ONCE' AND run_at IS NOT NULL AND cron IS NULL) OR
            (schedule_type = 'CRON' AND cron IS NOT NULL AND time_zone IS NOT NULL)))),
    CHECK (kind <> 'COMPLETION' OR (source_automation_id IS NOT NULL AND cardinality(source_statuses) > 0))
);
CREATE INDEX automation_trigger_automation_idx ON automation_trigger (tenant_id, automation_id);
CREATE INDEX automation_trigger_source_idx ON automation_trigger (tenant_id, source_automation_id)
    WHERE kind = 'COMPLETION' AND enabled;

-- Fire history of each trigger, append-only.
CREATE TABLE trigger_event (
    id           uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id    uuid        NOT NULL,
    trigger_id   uuid        NOT NULL,
    event        text        NOT NULL CHECK (event IN ('FIRED', 'MISSED', 'SKIPPED_CALENDAR', 'FAILED', 'ENABLED',
                     'DISABLED', 'CREATED', 'UPDATED')),
    fire_time    timestamptz,
    execution_id uuid,
    detail       text        NOT NULL DEFAULT '',
    occurred_at  timestamptz NOT NULL,
    FOREIGN KEY (tenant_id, trigger_id) REFERENCES automation_trigger (tenant_id, id),
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id)
);
CREATE INDEX trigger_event_idx ON trigger_event (tenant_id, trigger_id, occurred_at DESC);

ALTER TABLE execution
    ADD FOREIGN KEY (tenant_id, trigger_id) REFERENCES automation_trigger (tenant_id, id);

-- ---------------------------------------------------------------------------------------------
-- Idempotency keys for requests that create resources
-- ---------------------------------------------------------------------------------------------
CREATE TABLE idempotency_key (
    tenant_id    uuid        NOT NULL REFERENCES tenant (id),
    scope        text        NOT NULL,
    key          text        NOT NULL CHECK (length(key) BETWEEN 1 AND 200),
    request_hash text        NOT NULL,
    resource_id  uuid        NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, scope, key)
);

-- ---------------------------------------------------------------------------------------------
-- Row-level security and grants
-- ---------------------------------------------------------------------------------------------
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['execution', 'execution_transition', 'execution_step', 'execution_log',
                             'execution_wait', 'work_queue', 'work_item', 'work_item_event',
                             'automation_trigger', 'trigger_event', 'idempotency_key']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
                       'WITH CHECK (tenant_id = current_tenant_id())', t);
    END LOOP;
END
$$;

GRANT SELECT, INSERT, UPDATE, DELETE ON engine_node, engine_task TO studio_app;
GRANT SELECT, INSERT, UPDATE ON execution, execution_step, execution_wait, work_queue, work_item,
    automation_trigger TO studio_app;
GRANT SELECT, INSERT ON execution_transition, execution_log, work_item_event, trigger_event,
    idempotency_key TO studio_app;
