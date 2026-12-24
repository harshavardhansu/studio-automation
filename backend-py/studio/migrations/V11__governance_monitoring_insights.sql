-- Governance (ADR-0017), monitoring and insights (ADR-0018)

INSERT INTO permission (code, description) VALUES
    ('release:request',   'Ask for the release of automation versions into environments'),
    ('release:approve',   'Approve, reject, withdraw and roll back releases'),
    ('monitor:read',      'View alerts, alert rules and service levels'),
    ('monitor:manage',    'Set alert rules and service levels, handle alerts'),
    ('insight:read',      'View insights: volumes, times, failures, costs and estimates'),
    ('insight:manage',    'Enter cost rates and business assumptions'),
    ('governance:read',   'View retention rules, holds and access reviews'),
    ('governance:manage', 'Set retention rules, place holds and run access reviews');

INSERT INTO role_permission (role_id, permission_code)
SELECT '00000000-0000-7000-8000-000000000001', code FROM permission     -- Tenant Administrator
 WHERE code IN ('release:request', 'release:approve', 'monitor:read', 'monitor:manage', 'insight:read',
                'insight:manage', 'governance:read', 'governance:manage');
INSERT INTO role_permission (role_id, permission_code) VALUES
    ('00000000-0000-7000-8000-000000000002', 'release:request'),         -- Automation Developer
    ('00000000-0000-7000-8000-000000000002', 'monitor:read'),
    ('00000000-0000-7000-8000-000000000002', 'monitor:manage'),
    ('00000000-0000-7000-8000-000000000002', 'insight:read'),
    ('00000000-0000-7000-8000-000000000003', 'monitor:read'),            -- Viewer
    ('00000000-0000-7000-8000-000000000003', 'insight:read'),
    ('00000000-0000-7000-8000-000000000004', 'monitor:read'),            -- Auditor
    ('00000000-0000-7000-8000-000000000004', 'insight:read'),
    ('00000000-0000-7000-8000-000000000004', 'governance:read');

-- ---------------------------------------------------------------------------------------------
-- Rules for environments, and releases
-- ---------------------------------------------------------------------------------------------
ALTER TABLE environment
    -- Only the released version of an automation may run here.
    ADD COLUMN release_required   boolean NOT NULL DEFAULT false,
    ADD COLUMN approvals_required integer NOT NULL DEFAULT 1 CHECK (approvals_required BETWEEN 1 AND 5),
    -- Only members with one of these roles may run automations here. Empty: whoever may run them at all.
    ADD COLUMN runner_role_ids    uuid[]  NOT NULL DEFAULT '{}',
    -- No new executions, for example during an incident.
    ADD COLUMN stopped            boolean NOT NULL DEFAULT false,
    ADD COLUMN stopped_reason     text    NOT NULL DEFAULT '';

CREATE TABLE execution_policy (
    tenant_id            uuid PRIMARY KEY REFERENCES tenant (id),
    -- Without it, an execution without an environment would escape the rules above.
    environment_required boolean     NOT NULL,
    updated_by           uuid        NOT NULL REFERENCES app_user (id),
    updated_at           timestamptz NOT NULL,
    version              bigint      NOT NULL DEFAULT 1
);

CREATE TABLE release (
    id                 uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id          uuid        NOT NULL,
    workspace_id       uuid        NOT NULL,
    automation_id      uuid        NOT NULL,
    version_number     integer     NOT NULL CHECK (version_number > 0),
    environment_id     uuid        NOT NULL,
    status             text        NOT NULL CHECK (status IN ('REQUESTED', 'ACTIVE', 'REPLACED', 'REJECTED',
                           'CANCELLED', 'WITHDRAWN')),
    notes              text        NOT NULL DEFAULT '',
    -- Triggers and queues of this automation in this environment change to the released version.
    move_triggers      boolean     NOT NULL,
    moved              jsonb       NOT NULL DEFAULT '[]',   -- what was changed, with its former version
    approvals_required integer     NOT NULL CHECK (approvals_required BETWEEN 0 AND 5),
    replaces_id        uuid,                                -- the release that was active before
    requested_by       uuid        NOT NULL REFERENCES app_user (id),
    requested_at       timestamptz NOT NULL,
    activated_at       timestamptz,
    ended_at           timestamptz,
    ended_by           uuid REFERENCES app_user (id),
    end_reason         text        NOT NULL DEFAULT '',
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id),
    FOREIGN KEY (tenant_id, replaces_id) REFERENCES release (tenant_id, id),
    CHECK ((status IN ('REQUESTED', 'ACTIVE')) = (ended_at IS NULL))
);
CREATE UNIQUE INDEX release_active_uq ON release (automation_id, environment_id) WHERE status = 'ACTIVE';
CREATE UNIQUE INDEX release_requested_uq ON release (automation_id, environment_id) WHERE status = 'REQUESTED';
CREATE INDEX release_list_idx ON release (tenant_id, requested_at DESC);

CREATE TABLE release_decision (
    id         uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id  uuid        NOT NULL,
    release_id uuid        NOT NULL,
    user_id    uuid        NOT NULL REFERENCES app_user (id),
    approved   boolean     NOT NULL,
    comment    text        NOT NULL DEFAULT '',
    decided_at timestamptz NOT NULL,
    UNIQUE (release_id, user_id),
    FOREIGN KEY (tenant_id, release_id) REFERENCES release (tenant_id, id)
);

-- ---------------------------------------------------------------------------------------------
-- Access reviews: is every role still needed?
-- ---------------------------------------------------------------------------------------------
CREATE TABLE access_review (
    id           uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id    uuid        NOT NULL REFERENCES tenant (id),
    name         text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    status       text        NOT NULL CHECK (status IN ('OPEN', 'COMPLETED', 'CANCELLED')),
    due_at       timestamptz NOT NULL,
    created_by   uuid        NOT NULL REFERENCES app_user (id),
    created_at   timestamptz NOT NULL,
    completed_by uuid REFERENCES app_user (id),
    completed_at timestamptz,
    UNIQUE (tenant_id, id),
    CHECK ((status = 'OPEN') = (completed_at IS NULL))
);
CREATE UNIQUE INDEX access_review_open_uq ON access_review (tenant_id) WHERE status = 'OPEN';

-- One role assignment as it was when the review began. It may be gone by now, so there is no foreign key.
CREATE TABLE access_review_item (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id       uuid        NOT NULL,
    review_id       uuid        NOT NULL,
    assignment_id   uuid        NOT NULL,
    user_id         uuid,
    group_id        uuid,
    subject         text        NOT NULL,
    role_name       text        NOT NULL,
    workspace_name  text,
    member_count    integer     NOT NULL,
    assigned_at     timestamptz NOT NULL,
    last_sign_in_at timestamptz,
    hints           text[]      NOT NULL,
    decision        text CHECK (decision IN ('KEEP', 'REVOKE')),
    comment         text        NOT NULL DEFAULT '',
    decided_by      uuid REFERENCES app_user (id),
    decided_at      timestamptz,
    result          text,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, review_id) REFERENCES access_review (tenant_id, id),
    CHECK ((decision IS NULL) = (decided_at IS NULL))
);
CREATE INDEX access_review_item_idx ON access_review_item (tenant_id, review_id);

-- ---------------------------------------------------------------------------------------------
-- Executions: tracing, holds, retention, start by an alert
-- ---------------------------------------------------------------------------------------------
ALTER TABLE execution
    ADD COLUMN trace_parent text,          -- W3C trace context of the request that created it
    ADD COLUMN hold_reason  text CHECK (length(btrim(hold_reason)) BETWEEN 1 AND 500),   -- its details are kept
    ADD COLUMN purged_at    timestamptz;   -- the retention rules deleted its details
ALTER TABLE execution DROP CONSTRAINT execution_trigger_type_check;
ALTER TABLE execution ADD CONSTRAINT execution_trigger_type_check
    CHECK (trigger_type IN ('MANUAL', 'RERUN', 'SCHEDULE', 'QUEUE', 'AUTOMATION_COMPLETED', 'ALERT'));
CREATE INDEX execution_ended_idx ON execution (tenant_id, ended_at) WHERE ended_at IS NOT NULL;

-- Days to keep things after an execution ended or a record was created. Null: forever.
CREATE TABLE retention_policy (
    tenant_id         uuid PRIMARY KEY REFERENCES tenant (id),
    evidence_days     integer CHECK (evidence_days BETWEEN 30 AND 3650),
    execution_days    integer CHECK (execution_days BETWEEN 30 AND 3650),
    document_days     integer CHECK (document_days BETWEEN 30 AND 3650),
    notification_days integer CHECK (notification_days BETWEEN 30 AND 3650),
    updated_by        uuid        NOT NULL REFERENCES app_user (id),
    updated_at        timestamptz NOT NULL,
    version           bigint      NOT NULL DEFAULT 1
);

CREATE TABLE retention_run (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    deleted     jsonb       NOT NULL,
    finished_at timestamptz NOT NULL
);
CREATE INDEX retention_run_idx ON retention_run (tenant_id, finished_at DESC);

-- The application has no right to delete evidence and history. It can only call the functions below, which
-- never touch the last 30 days, other tenants, executions on hold or the audit history.
CREATE OR REPLACE FUNCTION execution_evidence_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' AND current_setting('app.retention', true) = 'on' THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'execution evidence is immutable';
END
$$;

CREATE FUNCTION retention_limit(days integer) RETURNS timestamptz LANGUAGE plpgsql STABLE AS $$
BEGIN
    IF current_tenant_id() IS NULL THEN
        RAISE EXCEPTION 'retention needs a tenant';
    END IF;
    IF days IS NULL OR days < 30 THEN
        RAISE EXCEPTION 'retention keeps at least the last 30 days';
    END IF;
    RETURN now() - make_interval(days => days);
END
$$;

-- Pictures and logs from workers.
CREATE FUNCTION retention_delete_evidence(days integer, most integer) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    older_than timestamptz := retention_limit(days);
    tenant     uuid := current_tenant_id();
    deleted    integer;
BEGIN
    PERFORM set_config('app.retention', 'on', true);
    DELETE FROM execution_evidence WHERE id IN (
        SELECT v.id FROM execution_evidence v JOIN execution e ON e.id = v.execution_id
         WHERE v.tenant_id = tenant AND e.ended_at < older_than AND e.hold_reason IS NULL
         ORDER BY v.id LIMIT most);
    GET DIAGNOSTICS deleted = ROW_COUNT;
    PERFORM set_config('app.retention', '', true);
    RETURN deleted;
END
$$;

-- Everything an execution worked with. What remains: which version ran where and when, its status, who
-- started it and its transitions, so that figures and the audit history stay complete.
CREATE FUNCTION retention_clear_executions(days integer, most integer) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    older_than timestamptz := retention_limit(days);
    tenant     uuid := current_tenant_id();
    ids        uuid[];
BEGIN
    ids := ARRAY(SELECT id FROM execution
                  WHERE tenant_id = tenant AND ended_at < older_than AND purged_at IS NULL AND hold_reason IS NULL
                  ORDER BY ended_at LIMIT most FOR UPDATE SKIP LOCKED);
    PERFORM set_config('app.retention', 'on', true);
    DELETE FROM execution_evidence WHERE tenant_id = tenant AND execution_id = ANY (ids);
    PERFORM set_config('app.retention', '', true);
    DELETE FROM execution_log WHERE tenant_id = tenant AND execution_id = ANY (ids);
    DELETE FROM execution_step WHERE tenant_id = tenant AND execution_id = ANY (ids);
    UPDATE execution_wait SET request = '{}', resolution = CASE WHEN resolution IS NOT NULL THEN '{}'::jsonb END
     WHERE tenant_id = tenant AND execution_id = ANY (ids);
    UPDATE worker_task SET payload = '{}', result = NULL WHERE tenant_id = tenant AND execution_id = ANY (ids);
    UPDATE work_item SET payload = '{}', result = NULL, last_error = NULL
     WHERE tenant_id = tenant AND execution_id = ANY (ids)
       AND status IN ('SUCCEEDED', 'FAILED', 'DEAD_LETTER', 'CANCELLED');
    UPDATE execution
       SET inputs = '{}', outputs = NULL, snapshot = '{}', purged_at = now(),
           error = CASE WHEN error IS NOT NULL THEN jsonb_build_object('code', error ->> 'code', 'message',
                            'The details were deleted by the retention rules.') END
     WHERE tenant_id = tenant AND id = ANY (ids);
    RETURN cardinality(ids);
END
$$;

-- Technical history that no figure needs.
CREATE FUNCTION retention_delete_history(days integer, most integer) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
    older_than timestamptz := retention_limit(days);
    tenant     uuid := current_tenant_id();
    deleted    integer := 0;
    n          integer;
BEGIN
    DELETE FROM worker_event WHERE id IN (
        SELECT id FROM worker_event WHERE tenant_id = tenant AND occurred_at < older_than LIMIT most);
    GET DIAGNOSTICS n = ROW_COUNT;
    deleted := deleted + n;
    DELETE FROM trigger_event WHERE id IN (
        SELECT id FROM trigger_event WHERE tenant_id = tenant AND occurred_at < older_than LIMIT most);
    GET DIAGNOSTICS n = ROW_COUNT;
    deleted := deleted + n;
    DELETE FROM connection_check WHERE id IN (
        SELECT id FROM connection_check WHERE tenant_id = tenant AND finished_at < older_than LIMIT most);
    GET DIAGNOSTICS n = ROW_COUNT;
    deleted := deleted + n;
    DELETE FROM assistant_request WHERE id IN (
        SELECT id FROM assistant_request WHERE tenant_id = tenant AND finished_at < older_than LIMIT most);
    GET DIAGNOSTICS n = ROW_COUNT;
    deleted := deleted + n;
    DELETE FROM idempotency_key WHERE ctid IN (
        SELECT ctid FROM idempotency_key WHERE tenant_id = tenant AND created_at < older_than LIMIT most);
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN deleted + n;
END
$$;

REVOKE ALL ON FUNCTION retention_delete_evidence(integer, integer), retention_clear_executions(integer, integer),
    retention_delete_history(integer, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION retention_limit(integer), retention_delete_evidence(integer, integer),
    retention_clear_executions(integer, integer), retention_delete_history(integer, integer) TO studio_app;

-- ---------------------------------------------------------------------------------------------
-- Monitoring
-- ---------------------------------------------------------------------------------------------
ALTER TABLE engine_task DROP CONSTRAINT engine_task_kind_check;
ALTER TABLE engine_task ADD CONSTRAINT engine_task_kind_check
    CHECK (kind IN ('ADVANCE', 'TIMEOUT', 'FIRE_TRIGGER', 'DISPATCH_QUEUE', 'WORKER_LEASE', 'MONITOR', 'RETENTION'));

-- What the worker program last reported about its machine: processor, memory, disk.
ALTER TABLE worker ADD COLUMN machine jsonb NOT NULL DEFAULT '{}';

-- How far the audit history was verified, and its end at that time.
CREATE TABLE audit_checkpoint (
    tenant_id    uuid PRIMARY KEY REFERENCES tenant (id),
    checked_seq  bigint NOT NULL,
    checked_hash text   NOT NULL,
    head_seq     bigint NOT NULL,
    head_hash    text   NOT NULL
);

-- How long a worker was available and at work, by hour, counted from its heartbeats.
CREATE TABLE worker_usage (
    tenant_id    uuid        NOT NULL,
    worker_id    uuid        NOT NULL,
    hour         timestamptz NOT NULL,
    slot_seconds bigint      NOT NULL,   -- online time multiplied by the number of slots
    busy_seconds bigint      NOT NULL,   -- time of the slots with a task
    PRIMARY KEY (tenant_id, worker_id, hour),
    FOREIGN KEY (tenant_id, worker_id) REFERENCES worker (tenant_id, id)
);

-- What was promised for an automation: how long it may take, and until when it has to be done every day.
CREATE TABLE service_level (
    id             uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id      uuid        NOT NULL,
    workspace_id   uuid        NOT NULL,
    automation_id  uuid        NOT NULL,
    environment_id uuid,
    max_minutes    integer     NOT NULL CHECK (max_minutes BETWEEN 1 AND 43200),
    target_percent numeric(5, 2) NOT NULL CHECK (target_percent BETWEEN 1 AND 100),
    due_time       time,
    due_weekdays   integer[]   NOT NULL DEFAULT '{}',   -- 1 Monday to 7 Sunday
    time_zone      text        NOT NULL DEFAULT 'UTC',
    updated_by     uuid        NOT NULL REFERENCES app_user (id),
    created_at     timestamptz NOT NULL,
    updated_at     timestamptz NOT NULL,
    version        bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    UNIQUE NULLS NOT DISTINCT (tenant_id, automation_id, environment_id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id),
    CHECK ((due_time IS NULL) = (cardinality(due_weekdays) = 0))
);

CREATE TABLE alert_rule (
    id                 uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id          uuid        NOT NULL REFERENCES tenant (id),
    workspace_id       uuid,      -- null: the whole tenant
    automation_id      uuid,
    name               text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    kind               text        NOT NULL CHECK (kind ~ '^[A-Z_]{3,40}$'),
    threshold          numeric,
    minutes            integer CHECK (minutes BETWEEN 1 AND 43200),
    severity           text        NOT NULL CHECK (severity IN ('INFO', 'WARNING', 'CRITICAL')),
    recipient_role_ids uuid[]      NOT NULL,
    enabled            boolean     NOT NULL DEFAULT true,
    -- An automation to start when an alert opens, for example to send a mail. It runs as the owner.
    action             jsonb,
    owner_user_id      uuid        NOT NULL,
    last_checked_at    timestamptz,
    last_error         text,
    created_at         timestamptz NOT NULL,
    updated_at         timestamptz NOT NULL,
    version            bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, owner_user_id) REFERENCES tenant_membership (tenant_id, user_id)
);
CREATE UNIQUE INDEX alert_rule_name_uq ON alert_rule (tenant_id, lower(name));

CREATE TABLE alert (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id       uuid        NOT NULL,
    workspace_id    uuid,
    rule_id         uuid        NOT NULL,
    subject_type    text        NOT NULL,
    subject_id      text        NOT NULL,
    subject_name    text        NOT NULL,
    severity        text        NOT NULL CHECK (severity IN ('INFO', 'WARNING', 'CRITICAL')),
    message         text        NOT NULL,
    status          text        NOT NULL CHECK (status IN ('OPEN', 'ACKNOWLEDGED', 'RESOLVED')),
    opened_at       timestamptz NOT NULL,
    seen_at         timestamptz NOT NULL,   -- when the problem was last found
    acknowledged_by uuid REFERENCES app_user (id),
    acknowledged_at timestamptz,
    comment         text        NOT NULL DEFAULT '',
    resolved_by     uuid REFERENCES app_user (id),   -- null: the problem was gone
    resolved_at     timestamptz,
    action_result   text,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, rule_id) REFERENCES alert_rule (tenant_id, id) ON DELETE CASCADE,
    CHECK ((status = 'RESOLVED') = (resolved_at IS NOT NULL))
);
-- A problem that lasts is one alert.
CREATE UNIQUE INDEX alert_open_uq ON alert (rule_id, subject_type, subject_id) WHERE status <> 'RESOLVED';
CREATE INDEX alert_list_idx ON alert (tenant_id, opened_at DESC);

-- ---------------------------------------------------------------------------------------------
-- Insights: what people entered. Everything else is measured.
-- ---------------------------------------------------------------------------------------------
CREATE TABLE cost_rates (
    tenant_id      uuid PRIMARY KEY REFERENCES tenant (id),
    currency       text          NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    worker_hour    numeric(12, 4) CHECK (worker_hour >= 0),
    platform_month numeric(14, 2) CHECK (platform_month >= 0),
    source         text          NOT NULL,
    updated_by     uuid          NOT NULL REFERENCES app_user (id),
    updated_at     timestamptz   NOT NULL,
    version        bigint        NOT NULL DEFAULT 1
);

CREATE TABLE business_case (
    automation_id    uuid PRIMARY KEY,
    tenant_id        uuid          NOT NULL,
    workspace_id     uuid          NOT NULL,
    -- What is counted: successful executions or finished work items.
    unit             text          NOT NULL CHECK (unit IN ('EXECUTION', 'WORK_ITEM')),
    minutes_per_unit numeric(10, 2) NOT NULL CHECK (minutes_per_unit >= 0),
    person_hour      numeric(12, 2) NOT NULL CHECK (person_hour >= 0),
    build_cost       numeric(14, 2) NOT NULL DEFAULT 0 CHECK (build_cost >= 0),
    month_cost       numeric(14, 2) NOT NULL DEFAULT 0 CHECK (month_cost >= 0),
    -- Where the numbers come from; without it they would be made up.
    source           text          NOT NULL CHECK (length(btrim(source)) BETWEEN 1 AND 1000),
    updated_by       uuid          NOT NULL REFERENCES app_user (id),
    updated_at       timestamptz   NOT NULL,
    version          bigint        NOT NULL DEFAULT 1,
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id)
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['execution_policy', 'release', 'release_decision', 'access_review', 'access_review_item',
                             'retention_policy', 'retention_run', 'audit_checkpoint', 'worker_usage', 'service_level', 'alert_rule',
                             'alert', 'cost_rates', 'business_case']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
                       'WITH CHECK (tenant_id = current_tenant_id())', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON execution_policy, release, access_review, access_review_item, retention_policy,
    audit_checkpoint, worker_usage, alert, cost_rates TO studio_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON service_level, alert_rule, business_case TO studio_app;
GRANT SELECT, INSERT ON release_decision, retention_run TO studio_app;

-- Every tenant is watched from now on. New tenants get their tasks when they are created.
INSERT INTO engine_task (kind, tenant_id, subject_id, due_at, priority)
SELECT k.kind, t.id, t.id, now(), 10 FROM tenant t CROSS JOIN (VALUES ('MONITOR'), ('RETENTION')) AS k (kind);
