-- Browsers that stay open between activities, and the migration of Automation Anywhere bots (ADR-0016)

-- The name of the browser a task uses. All tasks of an execution with the same name go to one worker.
ALTER TABLE worker_task ADD COLUMN session text;
CREATE INDEX worker_task_session_idx ON worker_task (tenant_id, execution_id, session) WHERE session IS NOT NULL;

-- Until somebody has accepted a version of a migrated automation, it runs only outside production.
ALTER TABLE automation
    ADD COLUMN acceptance_required boolean NOT NULL DEFAULT false,
    ADD COLUMN accepted_version    integer;

INSERT INTO permission (code, description) VALUES
    ('migration:read',   'View migration projects with their bots, reports and tests'),
    ('migration:manage', 'Import and convert bots, define and run migration tests, plan batches'),
    ('migration:accept', 'Agree on expected results, accept migrated bots, and record cutover and rollback');

INSERT INTO role_permission (role_id, permission_code) VALUES
    ('00000000-0000-7000-8000-000000000001', 'migration:read'),          -- Tenant Administrator
    ('00000000-0000-7000-8000-000000000001', 'migration:manage'),
    ('00000000-0000-7000-8000-000000000001', 'migration:accept'),
    ('00000000-0000-7000-8000-000000000002', 'migration:read'),          -- Automation Developer
    ('00000000-0000-7000-8000-000000000002', 'migration:manage'),
    ('00000000-0000-7000-8000-000000000004', 'migration:read');          -- Auditor

-- ``mappings``: names chosen here for connections and credentials, by what the bots used.
CREATE TABLE migration_project (
    id                uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id         uuid        NOT NULL REFERENCES tenant (id),
    workspace_id      uuid        NOT NULL,
    target_project_id uuid        NOT NULL,   -- where the converted automations are created
    name              text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 150),
    description       text        NOT NULL DEFAULT '',
    time_zone         text        NOT NULL DEFAULT 'UTC',
    mappings          jsonb       NOT NULL DEFAULT '{}',
    status            text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'CLOSED')),
    created_by        text        NOT NULL,
    created_at        timestamptz NOT NULL,
    updated_at        timestamptz NOT NULL,
    version           bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id, target_project_id) REFERENCES project (tenant_id, workspace_id, id)
);
CREATE UNIQUE INDEX migration_project_name_uq ON migration_project (workspace_id, lower(name));

-- An uploaded export. The file itself is not kept, because bots can contain secrets as plain text.
CREATE TABLE migration_source (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL,
    project_id  uuid        NOT NULL,
    file_name   text        NOT NULL,
    size_bytes  bigint      NOT NULL,
    sha256      text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    packages    jsonb       NOT NULL,
    other_files jsonb       NOT NULL,
    problems    jsonb       NOT NULL,
    created_by  text        NOT NULL,
    created_at  timestamptz NOT NULL,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, project_id) REFERENCES migration_project (tenant_id, id)
);

CREATE TABLE migration_batch (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid        NOT NULL,
    project_id    uuid        NOT NULL,
    name          text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 150),
    planned_for   date,
    cutover_plan  text        NOT NULL DEFAULT '',
    rollback_plan text        NOT NULL DEFAULT '',
    created_at    timestamptz NOT NULL,
    updated_at    timestamptz NOT NULL,
    version       bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, project_id) REFERENCES migration_project (tenant_id, id)
);

-- ``content`` is the bot without its secrets and pictures; ``sha256`` is that of the original.
CREATE TABLE migration_bot (
    id               uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id        uuid        NOT NULL,
    project_id       uuid        NOT NULL,
    source_id        uuid        NOT NULL,
    batch_id         uuid,
    path             text        NOT NULL,
    name             text        NOT NULL,
    sha256           text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    content          jsonb       NOT NULL,
    declared         jsonb       NOT NULL,
    secrets          jsonb       NOT NULL,
    inventory        jsonb       NOT NULL,
    report           jsonb       NOT NULL,
    needs            jsonb       NOT NULL,
    interface        jsonb       NOT NULL,
    status           text        NOT NULL DEFAULT 'IMPORTED' CHECK (status IN ('IMPORTED', 'CONVERTED', 'ACCEPTED',
                         'LIVE', 'ROLLED_BACK', 'EXCLUDED')),
    automation_id    uuid,
    converted_hash   text,
    accepted_version integer,
    created_at       timestamptz NOT NULL,
    updated_at       timestamptz NOT NULL,
    version          bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, project_id, path),
    FOREIGN KEY (tenant_id, project_id) REFERENCES migration_project (tenant_id, id),
    FOREIGN KEY (tenant_id, source_id) REFERENCES migration_source (tenant_id, id),
    FOREIGN KEY (tenant_id, batch_id) REFERENCES migration_batch (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id)
);
CREATE UNIQUE INDEX migration_bot_automation_uq ON migration_bot (automation_id) WHERE automation_id IS NOT NULL;

-- What the bot does for certain inputs. It counts for acceptance once somebody responsible has agreed.
CREATE TABLE migration_case (
    id         uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id  uuid        NOT NULL,
    bot_id     uuid        NOT NULL,
    name       text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
    origin     text        NOT NULL CHECK (origin IN ('ORIGINAL_RUN', 'SPECIFICATION', 'GENERATED')),
    inputs     jsonb       NOT NULL,
    expected   jsonb,
    active     boolean     NOT NULL DEFAULT true,
    agreed_by  text,
    agreed_at  timestamptz,
    created_by text        NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    version    bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, bot_id) REFERENCES migration_bot (tenant_id, id),
    CHECK ((agreed_by IS NULL) = (agreed_at IS NULL) AND (agreed_by IS NULL OR expected IS NOT NULL))
);

-- One execution of a case. ``expected`` is what was expected at that time.
CREATE TABLE migration_run (
    id             uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id      uuid        NOT NULL,
    bot_id         uuid        NOT NULL,
    case_id        uuid        NOT NULL,
    version_number integer     NOT NULL,
    execution_id   uuid        NOT NULL,
    agreed         boolean     NOT NULL,
    expected       jsonb,
    outcome        jsonb,
    differences    jsonb,
    passed         boolean,
    created_by     text        NOT NULL,
    created_at     timestamptz NOT NULL,
    finished_at    timestamptz,
    UNIQUE (tenant_id, execution_id),
    FOREIGN KEY (tenant_id, bot_id) REFERENCES migration_bot (tenant_id, id),
    FOREIGN KEY (tenant_id, case_id) REFERENCES migration_case (tenant_id, id),
    FOREIGN KEY (tenant_id, execution_id) REFERENCES execution (tenant_id, id),
    CHECK ((passed IS NULL) = (finished_at IS NULL))
);
CREATE INDEX migration_run_bot_idx ON migration_run (tenant_id, bot_id, created_at DESC);

-- The history of a migration. Never changed.
CREATE TABLE migration_event (
    id         uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id  uuid        NOT NULL,
    project_id uuid        NOT NULL,
    bot_id     uuid,
    event      text        NOT NULL,
    message    text        NOT NULL,
    actor      text        NOT NULL,
    created_at timestamptz NOT NULL,
    FOREIGN KEY (tenant_id, project_id) REFERENCES migration_project (tenant_id, id)
);
CREATE INDEX migration_event_idx ON migration_event (tenant_id, project_id, created_at DESC);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['migration_project', 'migration_source', 'migration_batch', 'migration_bot',
                             'migration_case', 'migration_run', 'migration_event']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
                       'WITH CHECK (tenant_id = current_tenant_id())', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, UPDATE ON migration_project, migration_bot, migration_run TO studio_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON migration_batch, migration_case TO studio_app;
GRANT SELECT, INSERT ON migration_source, migration_event TO studio_app;
