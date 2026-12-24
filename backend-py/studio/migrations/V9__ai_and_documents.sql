-- Phase 6: language models, assistants, agents and documents (ADR-0014, ADR-0015).

INSERT INTO permission (code, description) VALUES
    ('assistant:use',   'Ask the AI assistants about automations and executions one may see'),
    ('document:read',   'View documents, what was read from them and their history'),
    ('document:manage', 'Add and delete documents'),
    ('document:design', 'Create and change document types');

INSERT INTO role_permission (role_id, permission_code)
SELECT role_id, code
  FROM unnest(ARRAY['00000000-0000-7000-8000-000000000001',              -- Tenant Administrator
                    '00000000-0000-7000-8000-000000000002']::uuid[]) role_id,  -- Automation Developer
       unnest(ARRAY['assistant:use', 'document:read', 'document:manage', 'document:design']) code;
INSERT INTO role_permission (role_id, permission_code) VALUES
    ('00000000-0000-7000-8000-000000000004', 'document:read');           -- Auditor

-- What language models were used for, with the cost at the prices of that time. Rows outlive the
-- connection, so there is no foreign key.
CREATE TABLE model_usage (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id       uuid        NOT NULL REFERENCES tenant (id),
    connection_id   uuid        NOT NULL,
    connection_name text        NOT NULL,
    model           text        NOT NULL,
    purpose         text        NOT NULL,
    -- The worker task or assistant request, and the position of the model's answer in it.
    source_id       uuid        NOT NULL,
    position        integer     NOT NULL,
    execution_id    uuid,
    input_tokens    bigint      NOT NULL CHECK (input_tokens >= 0),
    output_tokens   bigint      NOT NULL CHECK (output_tokens >= 0),
    cost            numeric(18, 6),   -- null: no price was configured
    created_at      timestamptz NOT NULL,
    UNIQUE (source_id, position)
);
CREATE INDEX model_usage_connection_idx ON model_usage (tenant_id, connection_id, created_at);
CREATE INDEX model_usage_time_idx ON model_usage (tenant_id, created_at);

-- Questions to the built-in assistants, answered by a worker.
CREATE TABLE assistant_request (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid        NOT NULL REFERENCES tenant (id),
    workspace_id  uuid        NOT NULL,
    assistant     text        NOT NULL,
    subject_id    uuid        NOT NULL,   -- the execution or automation
    connection_id uuid        NOT NULL,
    status        text        NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'DONE', 'FAILED')),
    round         integer     NOT NULL DEFAULT 1,
    question      jsonb       NOT NULL,   -- exactly what the model receives
    answer        jsonb,
    error         text,
    model         text,
    worker_id     uuid,
    requested_by  uuid        NOT NULL REFERENCES app_user (id),
    created_at    timestamptz NOT NULL,
    expires_at    timestamptz NOT NULL,
    finished_at   timestamptz,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    CHECK ((status IN ('DONE', 'FAILED')) = (finished_at IS NOT NULL))
);
CREATE INDEX assistant_request_open_idx ON assistant_request (tenant_id, created_at) WHERE status IN ('QUEUED', 'RUNNING');
CREATE INDEX assistant_request_subject_idx ON assistant_request (tenant_id, subject_id, created_at DESC);

-- What to look for in a kind of document.
CREATE TABLE document_type (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    key         text        NOT NULL CHECK (key ~ '^[a-z][a-z0-9-]{0,39}$'),
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    definition  jsonb       NOT NULL,
    updated_by  uuid        NOT NULL REFERENCES app_user (id),
    created_at  timestamptz NOT NULL,
    updated_at  timestamptz NOT NULL,
    version     integer     NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, key)
);

CREATE TABLE document (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid        NOT NULL,
    workspace_id  uuid        NOT NULL,
    name          text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
    media_type    text        NOT NULL CHECK (media_type IN ('application/pdf', 'image/png', 'image/jpeg', 'image/tiff')),
    size_bytes    integer     NOT NULL CHECK (size_bytes BETWEEN 1 AND 20971520),
    sha256        text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    content       bytea       NOT NULL,
    status        text        NOT NULL DEFAULT 'NEW'
                  CHECK (status IN ('NEW', 'NEEDS_REVIEW', 'ACCEPTED', 'REJECTED', 'UNRELIABLE')),
    type_key      text,
    execution_id  uuid,       -- the execution that processed it last
    created_by    text        NOT NULL,
    created_at    timestamptz NOT NULL,
    updated_at    timestamptz NOT NULL,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    CHECK (octet_length(content) = size_bytes)
);
CREATE INDEX document_list_idx ON document (tenant_id, workspace_id, created_at DESC);

-- What was read from a document. The application can only add rows: a correction by a person is a new row,
-- so the table is the history of corrections and the measure of how well documents are read.
CREATE TABLE document_reading (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid        NOT NULL,
    document_id   uuid        NOT NULL,
    number        integer     NOT NULL,
    source        text        NOT NULL CHECK (source IN ('MACHINE', 'PERSON')),
    execution_id  uuid        NOT NULL,
    worker_task_id uuid,      -- whose evidence shows the pages
    type_key      text        NOT NULL,
    type_version  integer     NOT NULL,
    data          jsonb       NOT NULL,   -- fields and tables with origin, position and confidence
    problems      jsonb       NOT NULL,
    changes       jsonb       NOT NULL DEFAULT '[]',
    decision      text CHECK (decision IN ('ACCEPTED', 'REJECTED')),
    comment       text        NOT NULL DEFAULT '',
    created_by    text        NOT NULL,
    created_at    timestamptz NOT NULL,
    UNIQUE (tenant_id, document_id, number),
    FOREIGN KEY (tenant_id, document_id) REFERENCES document (tenant_id, id) ON DELETE CASCADE
);
CREATE INDEX document_reading_type_idx ON document_reading (tenant_id, type_key, created_at DESC);

-- A review is a wait of an execution, like an approval.
ALTER TABLE execution_wait DROP CONSTRAINT execution_wait_kind_check;
ALTER TABLE execution_wait ADD CONSTRAINT execution_wait_kind_check
    CHECK (kind IN ('TIMER', 'APPROVAL', 'DEADLINE', 'WORKER', 'REVIEW'));

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['model_usage', 'assistant_request', 'document_type', 'document', 'document_reading']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
                       'WITH CHECK (tenant_id = current_tenant_id())', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT ON model_usage TO studio_app;
GRANT SELECT, INSERT, UPDATE ON assistant_request TO studio_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON document_type, document TO studio_app;
GRANT SELECT, INSERT ON document_reading TO studio_app;
