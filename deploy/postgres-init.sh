#!/bin/bash
# Runs once, when the database is created: the restricted login of the platform, and Keycloak's own database.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app="$(cat /run/secrets/db_app)" -v keycloak="$(cat /run/secrets/db_keycloak)" <<'EOSQL'
CREATE ROLE studio_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE studio_app_user LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD :'app' IN ROLE studio_app;
CREATE ROLE keycloak LOGIN NOSUPERUSER PASSWORD :'keycloak';
CREATE DATABASE keycloak OWNER keycloak;
REVOKE CONNECT ON DATABASE keycloak FROM PUBLIC;
REVOKE CONNECT ON DATABASE studio_automation FROM PUBLIC;
GRANT CONNECT ON DATABASE studio_automation TO studio_app_user;
EOSQL
