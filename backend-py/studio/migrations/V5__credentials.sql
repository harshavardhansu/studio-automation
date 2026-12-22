-- Phase 4: credentials (ADR-0008). Values live only in HashiCorp Vault; this table holds the
-- metadata and the reference. Nothing in it is secret.

INSERT INTO permission (code, description) VALUES
    ('credential:read',   'View credentials (names, types, allowed hosts; never their values)'),
    ('credential:manage', 'Create credentials, rotate their values and delete them');

INSERT INTO role_permission (role_id, permission_code) VALUES
    -- Tenant Administrator: everything.
    ('00000000-0000-7000-8000-000000000001', 'credential:read'),
    ('00000000-0000-7000-8000-000000000001', 'credential:manage'),
    -- Automation Developer and Auditor: read metadata.
    ('00000000-0000-7000-8000-000000000002', 'credential:read'),
    ('00000000-0000-7000-8000-000000000004', 'credential:read');

CREATE TABLE credential (
    id             uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id      uuid        NOT NULL REFERENCES tenant (id),
    name           text        NOT NULL CHECK (name ~ '^[A-Za-z_][A-Za-z0-9_]{0,63}$'),
    description    text        NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
    type           text        NOT NULL CHECK (type IN ('BEARER_TOKEN', 'API_KEY', 'BASIC')),
    -- API_KEY only: the header that carries the key.
    header_name    text CHECK (header_name ~ '^[A-Za-z0-9-]{1,100}$'),
    -- Null: tenant-wide. Otherwise this credential is used in that environment, before a tenant-wide one.
    environment_id uuid,
    -- The credential is only ever sent to these hosts.
    allowed_hosts  text[]      NOT NULL CHECK (cardinality(allowed_hosts) BETWEEN 1 AND 20),
    -- Where the value is: the KV v2 path under the platform's mount, and its current version.
    secret_path    text        NOT NULL,
    secret_version integer     NOT NULL CHECK (secret_version >= 1),
    created_by     uuid REFERENCES app_user (id),
    created_at     timestamptz NOT NULL,
    updated_at     timestamptz NOT NULL,
    rotated_at     timestamptz NOT NULL,
    last_used_at   timestamptz,
    version        bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    UNIQUE NULLS NOT DISTINCT (tenant_id, name, environment_id),
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id),
    CHECK ((type = 'API_KEY') = (header_name IS NOT NULL))
);

ALTER TABLE credential ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON credential USING (tenant_id = current_tenant_id())
    WITH CHECK (tenant_id = current_tenant_id());

GRANT SELECT, INSERT, UPDATE, DELETE ON credential TO studio_app;
