#!/bin/bash
# Creates the restricted application login used by the backend at runtime (row-level security
# applies to it). The schema owner (POSTGRES_USER) is used only for migrations.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v app_password="$STUDIO_DB_APP_PASSWORD" <<'EOSQL'
CREATE ROLE studio_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE studio_app_user LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD :'app_password' IN ROLE studio_app;
EOSQL
