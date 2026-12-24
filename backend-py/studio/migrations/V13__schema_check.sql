-- The servers check that the schema fits before they start (python -m studio.migrate brings it up to date), so they
-- may read which migrations were applied. They still cannot change that.
GRANT SELECT ON flyway_schema_history TO studio_app;
