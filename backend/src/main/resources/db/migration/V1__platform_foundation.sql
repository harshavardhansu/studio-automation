-- STUDIO AUTOMATION — Phase 1 platform foundation schema.
--
-- Two kinds of tables:
--   * Platform tables (organization, tenant, app_user, tenant_membership, permission) are read by
--     platform-level code to resolve identity and tenant access. They carry no row-level security.
--   * Tenant tables carry tenant_id and a row-level security (RLS) policy that only exposes rows of
--     the tenant set in the session variable app.tenant_id. The application connects as a role
--     that is a member of studio_app, which is neither the owner nor a superuser, so RLS applies.
--
-- Composite foreign keys (tenant_id, x_id) guarantee a child row can never point at a parent
-- in another tenant, independent of application code.

-- ---------------------------------------------------------------------------------------------
-- Runtime role
-- ---------------------------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'studio_app') THEN
        CREATE ROLE studio_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
END
$$;

CREATE FUNCTION current_tenant_id() RETURNS uuid
    LANGUAGE sql STABLE
AS $$ SELECT nullif(current_setting('app.tenant_id', true), '')::uuid $$;

-- ---------------------------------------------------------------------------------------------
-- Platform tables
-- ---------------------------------------------------------------------------------------------
CREATE TABLE organization (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
    slug        text        NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    status      text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'SUSPENDED')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    version     bigint      NOT NULL DEFAULT 0
);

CREATE TABLE tenant (
    id              uuid PRIMARY KEY DEFAULT uuidv7(),
    organization_id uuid        NOT NULL REFERENCES organization (id),
    name            text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
    slug            text        NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'),
    status          text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'SUSPENDED')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    version         bigint      NOT NULL DEFAULT 0
);
CREATE INDEX tenant_organization_idx ON tenant (organization_id);

-- A platform user. Identity (authentication) lives in the OIDC provider; this row holds the
-- link to it (idp_issuer + idp_subject), set the first time the provisioned user signs in.
CREATE TABLE app_user (
    id               uuid PRIMARY KEY DEFAULT uuidv7(),
    email            text        NOT NULL UNIQUE CHECK (email = lower(email) AND email ~ '^[^@\s]+@[^@\s]+$'),
    display_name     text        NOT NULL CHECK (length(btrim(display_name)) BETWEEN 1 AND 200),
    status           text        NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'ACTIVE', 'DISABLED')),
    platform_admin   boolean     NOT NULL DEFAULT false,
    idp_issuer       text,
    idp_subject      text,
    last_session_id  text,
    last_sign_in_at  timestamptz,
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    version          bigint      NOT NULL DEFAULT 0,
    UNIQUE (idp_issuer, idp_subject),
    CHECK ((idp_issuer IS NULL) = (idp_subject IS NULL))
);

CREATE TABLE tenant_membership (
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    user_id     uuid        NOT NULL REFERENCES app_user (id),
    status      text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    created_by  uuid REFERENCES app_user (id),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, user_id)
);
CREATE INDEX tenant_membership_user_idx ON tenant_membership (user_id);

-- Permission catalog. Codes are referenced by application code and must only change via migration.
CREATE TABLE permission (
    code        text PRIMARY KEY CHECK (code ~ '^[a-z]+:[a-z]+$'),
    description text NOT NULL
);

INSERT INTO permission (code, description) VALUES
    ('workspace:read',      'View workspaces'),
    ('workspace:manage',    'Create, update and archive workspaces'),
    ('project:read',        'View projects'),
    ('project:manage',      'Create, update and archive projects'),
    ('automation:read',     'View automations and their versions'),
    ('automation:manage',   'Create, update and archive automations and register versions'),
    ('environment:read',    'View environments'),
    ('environment:manage',  'Create, update and archive environments'),
    ('user:read',           'View tenant members and groups'),
    ('user:manage',         'Provision and disable tenant members, manage groups'),
    ('role:read',           'View roles and role assignments'),
    ('role:manage',         'Create custom roles and assign roles'),
    ('audit:read',          'View and verify the audit history'),
    ('config:read',         'View configuration entries'),
    ('config:manage',       'Create, update and delete configuration entries');

-- ---------------------------------------------------------------------------------------------
-- Access control (tenant tables)
-- ---------------------------------------------------------------------------------------------

-- tenant_id NULL marks a built-in system role shared by all tenants (read-only to tenants).
CREATE TABLE role (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid REFERENCES tenant (id),
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    description text        NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    version     bigint      NOT NULL DEFAULT 0,
    UNIQUE NULLS NOT DISTINCT (tenant_id, name)
);

CREATE TABLE role_permission (
    role_id         uuid NOT NULL REFERENCES role (id) ON DELETE CASCADE,
    permission_code text NOT NULL REFERENCES permission (code),
    PRIMARY KEY (role_id, permission_code)
);

-- Built-in roles. Fixed UUIDs so application code and documentation can refer to them.
INSERT INTO role (id, tenant_id, name, description) VALUES
    ('00000000-0000-7000-8000-000000000001', NULL, 'Tenant Administrator', 'Full control of the tenant'),
    ('00000000-0000-7000-8000-000000000002', NULL, 'Automation Developer', 'Builds and maintains automations'),
    ('00000000-0000-7000-8000-000000000003', NULL, 'Viewer', 'Read-only access'),
    ('00000000-0000-7000-8000-000000000004', NULL, 'Auditor', 'Read-only access including audit history');

INSERT INTO role_permission (role_id, permission_code)
SELECT '00000000-0000-7000-8000-000000000001', code FROM permission;

INSERT INTO role_permission (role_id, permission_code) VALUES
    ('00000000-0000-7000-8000-000000000002', 'workspace:read'),
    ('00000000-0000-7000-8000-000000000002', 'project:read'),
    ('00000000-0000-7000-8000-000000000002', 'project:manage'),
    ('00000000-0000-7000-8000-000000000002', 'automation:read'),
    ('00000000-0000-7000-8000-000000000002', 'automation:manage'),
    ('00000000-0000-7000-8000-000000000002', 'environment:read'),
    ('00000000-0000-7000-8000-000000000002', 'config:read'),
    ('00000000-0000-7000-8000-000000000003', 'workspace:read'),
    ('00000000-0000-7000-8000-000000000003', 'project:read'),
    ('00000000-0000-7000-8000-000000000003', 'automation:read'),
    ('00000000-0000-7000-8000-000000000003', 'environment:read'),
    ('00000000-0000-7000-8000-000000000004', 'workspace:read'),
    ('00000000-0000-7000-8000-000000000004', 'project:read'),
    ('00000000-0000-7000-8000-000000000004', 'automation:read'),
    ('00000000-0000-7000-8000-000000000004', 'environment:read'),
    ('00000000-0000-7000-8000-000000000004', 'user:read'),
    ('00000000-0000-7000-8000-000000000004', 'role:read'),
    ('00000000-0000-7000-8000-000000000004', 'audit:read'),
    ('00000000-0000-7000-8000-000000000004', 'config:read');

CREATE TABLE user_group (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    description text        NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    version     bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id)
);
CREATE UNIQUE INDEX user_group_name_uq ON user_group (tenant_id, lower(name));

CREATE TABLE group_member (
    tenant_id  uuid        NOT NULL,
    group_id   uuid        NOT NULL,
    user_id    uuid        NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (group_id, user_id),
    FOREIGN KEY (tenant_id, group_id) REFERENCES user_group (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, user_id) REFERENCES tenant_membership (tenant_id, user_id)
);
CREATE INDEX group_member_user_idx ON group_member (tenant_id, user_id);

-- ---------------------------------------------------------------------------------------------
-- Control Center (tenant tables)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE workspace (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    description text        NOT NULL DEFAULT '',
    status      text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'ARCHIVED')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    created_by  uuid        NOT NULL REFERENCES app_user (id),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    version     bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id)
);
CREATE UNIQUE INDEX workspace_name_uq ON workspace (tenant_id, lower(name));

-- workspace_id NULL = assignment applies to the whole tenant.
CREATE TABLE role_assignment (
    id           uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id    uuid        NOT NULL REFERENCES tenant (id),
    role_id      uuid        NOT NULL REFERENCES role (id),
    user_id      uuid,
    group_id     uuid,
    workspace_id uuid,
    created_at   timestamptz NOT NULL DEFAULT now(),
    created_by   uuid REFERENCES app_user (id),
    CHECK ((user_id IS NULL) <> (group_id IS NULL)),
    FOREIGN KEY (tenant_id, user_id) REFERENCES tenant_membership (tenant_id, user_id),
    FOREIGN KEY (tenant_id, group_id) REFERENCES user_group (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id),
    UNIQUE NULLS NOT DISTINCT (tenant_id, role_id, user_id, group_id, workspace_id)
);
CREATE INDEX role_assignment_user_idx ON role_assignment (tenant_id, user_id);
CREATE INDEX role_assignment_group_idx ON role_assignment (tenant_id, group_id);

CREATE TABLE project (
    id           uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id    uuid        NOT NULL,
    workspace_id uuid        NOT NULL,
    name         text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    description  text        NOT NULL DEFAULT '',
    status       text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'ARCHIVED')),
    created_at   timestamptz NOT NULL DEFAULT now(),
    created_by   uuid        NOT NULL REFERENCES app_user (id),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    version      bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, workspace_id, id),
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspace (tenant_id, id)
);
CREATE UNIQUE INDEX project_name_uq ON project (workspace_id, lower(name));

CREATE TABLE environment (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    type        text        NOT NULL CHECK (type IN ('DEVELOPMENT', 'TEST', 'STAGING', 'PRODUCTION')),
    description text        NOT NULL DEFAULT '',
    status      text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'ARCHIVED')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    created_by  uuid        NOT NULL REFERENCES app_user (id),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    version     bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id)
);
CREATE UNIQUE INDEX environment_name_uq ON environment (tenant_id, lower(name));

CREATE TABLE automation (
    id               uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id        uuid        NOT NULL,
    workspace_id     uuid        NOT NULL,
    project_id       uuid        NOT NULL,
    name             text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 150),
    description      text        NOT NULL DEFAULT '',
    business_process text        NOT NULL DEFAULT '',
    criticality      text        NOT NULL DEFAULT 'MEDIUM' CHECK (criticality IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    owner_user_id    uuid,
    tags             text[]      NOT NULL DEFAULT '{}',
    status           text        NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'ARCHIVED')),
    created_at       timestamptz NOT NULL DEFAULT now(),
    created_by       uuid        NOT NULL REFERENCES app_user (id),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    version          bigint      NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id, project_id) REFERENCES project (tenant_id, workspace_id, id),
    FOREIGN KEY (tenant_id, owner_user_id) REFERENCES tenant_membership (tenant_id, user_id)
);
CREATE UNIQUE INDEX automation_name_uq ON automation (project_id, lower(name));
CREATE INDEX automation_workspace_idx ON automation (tenant_id, workspace_id, status);

-- Version registry. The executable definition is added in Phase 2; publishing is only allowed
-- once a version carries a validated definition.
CREATE TABLE automation_version (
    id             uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id      uuid        NOT NULL,
    automation_id  uuid        NOT NULL,
    version_number integer     NOT NULL CHECK (version_number > 0),
    status         text        NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'PUBLISHED', 'RETIRED')),
    change_notes   text        NOT NULL DEFAULT '',
    created_at     timestamptz NOT NULL DEFAULT now(),
    created_by     uuid        NOT NULL REFERENCES app_user (id),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (automation_id, version_number),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id)
);

-- ---------------------------------------------------------------------------------------------
-- Configuration and notifications (tenant tables)
-- ---------------------------------------------------------------------------------------------

-- Non-secret configuration only. Secrets are referenced through a secret store (later phase).
-- environment_id NULL = default value for all environments.
CREATE TABLE configuration_entry (
    id             uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id      uuid        NOT NULL REFERENCES tenant (id),
    environment_id uuid,
    key            text        NOT NULL CHECK (key ~ '^[a-z][a-z0-9_.-]{0,127}$'),
    value          jsonb       NOT NULL,
    description    text        NOT NULL DEFAULT '',
    updated_at     timestamptz NOT NULL DEFAULT now(),
    updated_by     uuid        NOT NULL REFERENCES app_user (id),
    version        bigint      NOT NULL DEFAULT 0,
    FOREIGN KEY (tenant_id, environment_id) REFERENCES environment (tenant_id, id),
    UNIQUE NULLS NOT DISTINCT (tenant_id, environment_id, key)
);

CREATE TABLE notification (
    id                uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id         uuid        NOT NULL,
    recipient_user_id uuid        NOT NULL,
    category          text        NOT NULL,
    severity          text        NOT NULL DEFAULT 'INFO' CHECK (severity IN ('INFO', 'WARNING', 'CRITICAL')),
    title             text        NOT NULL,
    body              text        NOT NULL DEFAULT '',
    resource_type     text,
    resource_id       text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    read_at           timestamptz,
    FOREIGN KEY (tenant_id, recipient_user_id) REFERENCES tenant_membership (tenant_id, user_id)
);
CREATE INDEX notification_recipient_idx ON notification (tenant_id, recipient_user_id, created_at DESC);

-- ---------------------------------------------------------------------------------------------
-- Audit (append-only, hash-chained)
-- ---------------------------------------------------------------------------------------------

-- Each chain (one per tenant, plus 'platform') is a sequence where every event's hash covers its
-- content and the previous event's hash, so any later modification or deletion is detectable.
CREATE TABLE audit_event (
    id            uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id     uuid REFERENCES tenant (id),
    chain_key     text        NOT NULL,
    chain_seq     bigint      NOT NULL CHECK (chain_seq > 0),
    occurred_at   timestamptz NOT NULL,
    actor_user_id uuid REFERENCES app_user (id),
    actor_label   text        NOT NULL,
    action        text        NOT NULL,
    resource_type text        NOT NULL,
    resource_id   text,
    outcome       text        NOT NULL CHECK (outcome IN ('SUCCESS', 'DENIED', 'FAILURE')),
    details       text        NOT NULL DEFAULT '{}',
    client_ip     text,
    prev_hash     text        NOT NULL,
    hash          text        NOT NULL,
    UNIQUE (chain_key, chain_seq),
    CHECK ((tenant_id IS NULL AND chain_key = 'platform') OR chain_key = tenant_id::text)
);
CREATE INDEX audit_event_tenant_time_idx ON audit_event (tenant_id, occurred_at DESC);
CREATE INDEX audit_event_resource_idx ON audit_event (tenant_id, resource_type, resource_id);

CREATE FUNCTION audit_event_immutable() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'audit_event is append-only';
END
$$;

CREATE TRIGGER audit_event_no_update_delete
    BEFORE UPDATE OR DELETE ON audit_event
    FOR EACH ROW EXECUTE FUNCTION audit_event_immutable();

CREATE TRIGGER audit_event_no_truncate
    BEFORE TRUNCATE ON audit_event
    FOR EACH STATEMENT EXECUTE FUNCTION audit_event_immutable();

-- ---------------------------------------------------------------------------------------------
-- Row-level security
-- ---------------------------------------------------------------------------------------------
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['user_group', 'group_member', 'workspace', 'role_assignment', 'project',
                             'environment', 'automation', 'automation_version', 'configuration_entry',
                             'notification']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
                       'WITH CHECK (tenant_id = current_tenant_id())', t);
    END LOOP;
END
$$;

-- Roles: tenants see their own roles plus the shared system roles, but may only write their own.
ALTER TABLE role ENABLE ROW LEVEL SECURITY;
CREATE POLICY role_read ON role FOR SELECT USING (tenant_id IS NULL OR tenant_id = current_tenant_id());
CREATE POLICY role_write ON role FOR INSERT WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY role_update ON role FOR UPDATE USING (tenant_id = current_tenant_id())
    WITH CHECK (tenant_id = current_tenant_id());
CREATE POLICY role_delete ON role FOR DELETE USING (tenant_id = current_tenant_id());

ALTER TABLE role_permission ENABLE ROW LEVEL SECURITY;
CREATE POLICY role_permission_read ON role_permission FOR SELECT
    USING (EXISTS (SELECT 1 FROM role r WHERE r.id = role_id));
CREATE POLICY role_permission_insert ON role_permission FOR INSERT
    WITH CHECK (EXISTS (SELECT 1 FROM role r WHERE r.id = role_id AND r.tenant_id = current_tenant_id()));
CREATE POLICY role_permission_delete ON role_permission FOR DELETE
    USING (EXISTS (SELECT 1 FROM role r WHERE r.id = role_id AND r.tenant_id = current_tenant_id()));

-- Audit: tenant sessions see their tenant's chain; sessions without a tenant see the platform chain.
ALTER TABLE audit_event ENABLE ROW LEVEL SECURITY;
CREATE POLICY audit_isolation ON audit_event
    USING ((tenant_id IS NULL AND current_tenant_id() IS NULL) OR tenant_id = current_tenant_id())
    WITH CHECK ((tenant_id IS NULL AND current_tenant_id() IS NULL) OR tenant_id = current_tenant_id());

-- ---------------------------------------------------------------------------------------------
-- Grants for the runtime role
-- ---------------------------------------------------------------------------------------------
GRANT USAGE ON SCHEMA public TO studio_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO studio_app;
REVOKE ALL ON flyway_schema_history FROM studio_app;
REVOKE INSERT, UPDATE, DELETE ON permission FROM studio_app;
REVOKE UPDATE, DELETE, TRUNCATE ON audit_event FROM studio_app;
GRANT EXECUTE ON FUNCTION current_tenant_id() TO studio_app;
