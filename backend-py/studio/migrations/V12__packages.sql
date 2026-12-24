-- Packages with workflow templates (ADR-0019), and connections that are given a rest while they fail (ADR-0020)

INSERT INTO permission (code, description) VALUES
    ('package:read',    'View templates, packages and what was installed from them'),
    ('package:manage',  'Upload, install and update packages, and decide which publishers to trust'),
    ('package:publish', 'Create signed packages from automations');

INSERT INTO role_permission (role_id, permission_code) VALUES
    ('00000000-0000-7000-8000-000000000001', 'package:read'),            -- Tenant Administrator
    ('00000000-0000-7000-8000-000000000001', 'package:manage'),
    ('00000000-0000-7000-8000-000000000001', 'package:publish'),
    ('00000000-0000-7000-8000-000000000002', 'package:read'),            -- Automation Developer
    ('00000000-0000-7000-8000-000000000004', 'package:read');            -- Auditor

CREATE TABLE trusted_publisher (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    fingerprint text        NOT NULL,
    added_by    uuid        NOT NULL REFERENCES app_user (id),
    added_at    timestamptz NOT NULL,
    UNIQUE (tenant_id, fingerprint)
);

-- The tenant's own key for signing. The private key is only in the secret store.
CREATE TABLE signing_key (
    tenant_id  uuid PRIMARY KEY REFERENCES tenant (id),
    id         uuid        NOT NULL,
    public_key text        NOT NULL,
    created_by uuid        NOT NULL REFERENCES app_user (id),
    created_at timestamptz NOT NULL
);

-- An uploaded package, exactly as it was signed. Its signature is checked again before every use.
CREATE TABLE package (
    id          uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id   uuid        NOT NULL REFERENCES tenant (id),
    package_id  text        NOT NULL,
    version     text        NOT NULL,
    manifest    jsonb       NOT NULL,
    fingerprint text        NOT NULL,
    sha256      text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    content     bytea       NOT NULL CHECK (octet_length(content) <= 20971520),
    uploaded_by uuid        NOT NULL REFERENCES app_user (id),
    uploaded_at timestamptz NOT NULL,
    UNIQUE (tenant_id, package_id, version)
);

CREATE TABLE package_installation (
    id           uuid PRIMARY KEY DEFAULT uuidv7(),
    tenant_id    uuid        NOT NULL,
    workspace_id uuid        NOT NULL,
    project_id   uuid        NOT NULL,
    package_id   text        NOT NULL,
    version      text        NOT NULL,
    prefix       text        NOT NULL,
    names        jsonb       NOT NULL,   -- how connections, credentials and settings are called here
    installed_by uuid        NOT NULL REFERENCES app_user (id),
    installed_at timestamptz NOT NULL,
    updated_at   timestamptz NOT NULL,
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, workspace_id, project_id) REFERENCES project (tenant_id, workspace_id, id)
);

-- Which automation came from which workflow of the package, and the draft as it was installed: an update must
-- not overwrite what somebody has changed since.
CREATE TABLE package_item (
    tenant_id       uuid NOT NULL,
    installation_id uuid NOT NULL,
    key             text NOT NULL,
    automation_id   uuid NOT NULL,
    installed_hash  text NOT NULL,
    PRIMARY KEY (installation_id, key),
    FOREIGN KEY (tenant_id, installation_id) REFERENCES package_installation (tenant_id, id),
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id)
);

-- Failures in a row of a connection. While it rests, workers get no tasks for it.
CREATE TABLE connection_rest (
    connection_id uuid PRIMARY KEY,
    tenant_id     uuid        NOT NULL,
    failures      integer     NOT NULL,
    rests_until   timestamptz,
    FOREIGN KEY (tenant_id, connection_id) REFERENCES connection (tenant_id, id) ON DELETE CASCADE
);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['trusted_publisher', 'signing_key', 'package', 'package_installation', 'package_item',
                             'connection_rest']
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_tenant_id()) '
                       'WITH CHECK (tenant_id = current_tenant_id())', t);
    END LOOP;
END $$;

GRANT SELECT, INSERT, DELETE ON trusted_publisher, package TO studio_app;
GRANT SELECT, INSERT ON signing_key TO studio_app;
GRANT SELECT, INSERT, UPDATE ON package_installation, package_item TO studio_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON connection_rest TO studio_app;
