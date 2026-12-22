-- Phase 2: workflow definitions.
--
-- Each automation has at most one working draft (workflow_draft). Publishing copies the draft's
-- canonical definition into a new automation_version row, where it can never change again.

-- ---------------------------------------------------------------------------------------------
-- Published definitions on versions
-- ---------------------------------------------------------------------------------------------
ALTER TABLE automation_version
    ADD COLUMN schema_version  text,
    ADD COLUMN definition      jsonb,
    ADD COLUMN definition_hash text CHECK (definition_hash ~ '^[0-9a-f]{64}$'),
    ADD CONSTRAINT automation_version_definition_complete
        CHECK ((definition IS NULL) = (definition_hash IS NULL) AND (definition IS NULL) = (schema_version IS NULL)),
    -- Phase 1 registry-only versions (no definition) can never become PUBLISHED.
    ADD CONSTRAINT automation_version_published_has_definition
        CHECK (status <> 'PUBLISHED' OR definition IS NOT NULL);

COMMENT ON COLUMN automation_version.definition IS
    'Canonical workflow definition (see schema_version); immutable once set.';

-- Once a version carries a definition, the definition and the version's identity are frozen.
-- Status may still move PUBLISHED -> RETIRED. A retired version is never revived.
CREATE FUNCTION automation_version_guard() RETURNS trigger
    LANGUAGE plpgsql AS
$$
BEGIN
    IF OLD.definition IS NOT NULL AND (
            NEW.definition IS DISTINCT FROM OLD.definition
            OR NEW.definition_hash IS DISTINCT FROM OLD.definition_hash
            OR NEW.schema_version IS DISTINCT FROM OLD.schema_version) THEN
        RAISE EXCEPTION 'published workflow definitions are immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.version_number <> OLD.version_number OR NEW.automation_id <> OLD.automation_id
            OR NEW.tenant_id <> OLD.tenant_id OR NEW.created_by <> OLD.created_by
            OR NEW.created_at <> OLD.created_at THEN
        RAISE EXCEPTION 'automation version identity is immutable' USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.status = 'RETIRED' AND NEW.status <> 'RETIRED' THEN
        RAISE EXCEPTION 'a retired version cannot be reactivated' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$;

CREATE TRIGGER automation_version_guard
    BEFORE UPDATE ON automation_version
    FOR EACH ROW EXECUTE FUNCTION automation_version_guard();

-- Versions are history: the application may not delete them.
REVOKE DELETE ON automation_version FROM studio_app;

-- ---------------------------------------------------------------------------------------------
-- Working drafts
-- ---------------------------------------------------------------------------------------------
CREATE TABLE workflow_draft (
    automation_id   uuid PRIMARY KEY,
    tenant_id       uuid        NOT NULL,
    schema_version  text        NOT NULL,
    definition      jsonb       NOT NULL,
    definition_hash text        NOT NULL CHECK (definition_hash ~ '^[0-9a-f]{64}$'),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    updated_by      uuid        NOT NULL REFERENCES app_user (id),
    version         bigint      NOT NULL DEFAULT 0,
    FOREIGN KEY (tenant_id, automation_id) REFERENCES automation (tenant_id, id)
);

ALTER TABLE workflow_draft ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON workflow_draft
    USING (tenant_id = current_tenant_id()) WITH CHECK (tenant_id = current_tenant_id());

-- V1's "GRANT ... ON ALL TABLES" only covered tables that existed then.
GRANT SELECT, INSERT, UPDATE ON workflow_draft TO studio_app;
