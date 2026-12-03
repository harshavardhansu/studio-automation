-- Mirrors infra/postgres/init: a restricted runtime login subject to row-level security.
CREATE ROLE studio_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE studio_app_user LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'test-app-password' IN ROLE studio_app;
