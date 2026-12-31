#!/usr/bin/env bash
# End-to-end API smoke test against the locally running stack (compose + backend on :8080),
# using real tokens from the local Keycloak dev realm.
#   STUDIO_DEV_PASSWORD=<dev realm password> scripts/api-smoke-test.sh
# Creates a fresh organization/tenant on every run. Local development only.
set -euo pipefail
: "${STUDIO_DEV_PASSWORD:?Set STUDIO_DEV_PASSWORD to the local dev realm password (docs/local-development.md)}"
KC=http://localhost:8180/realms/studio-automation/protocol/openid-connect/token
API=http://localhost:8080/api/v1
RUN=$(date +%s)
ANSWER=${TMPDIR:-/tmp}/smoke.$$
trap 'rm -f "$ANSWER"' EXIT
# On Windows, python3 can be a mere link to the Microsoft Store.
for PYTHON in python3 python py; do "$PYTHON" -c "" 2>/dev/null && break; done

token() {
  curl -sf -X POST "$KC" -d grant_type=password -d client_id=studio-dev-tester -d scope=openid \
       -d username="$1" --data-urlencode "password=$STUDIO_DEV_PASSWORD" | "$PYTHON" -c 'import json,sys; print(json.load(sys.stdin)["access_token"])'
}
call() { # method path token [json] -> prints "status body"
  local method=$1 path=$2 tok=$3 body=${4:-}
  if [ -n "$body" ]; then
    curl -s -o "$ANSWER" -w '%{http_code}' -X "$method" "$API$path" -H "Authorization: Bearer $tok" -H 'Content-Type: application/json' -d "$body"
  else
    curl -s -o "$ANSWER" -w '%{http_code}' -X "$method" "$API$path" -H "Authorization: Bearer $tok"
  fi
  printf ' '; cat "$ANSWER"; echo
}
expect() { # expected-status description -- command...
  local want=$1 what=$2; shift 2
  local out; out=$("$@"); local got=${out%% *}
  if [ "$got" = "$want" ]; then echo "PASS  $what ($got)"; else echo "FAIL  $what: expected $want, got $out"; exit 1; fi
  LAST=${out#* }
}
field() { "$PYTHON" -c "import json,sys; print(json.loads(sys.argv[1])$1)" "$LAST"; }

PA=$(token platform.admin); TA=$(token tenant.admin); DEV=$(token developer); OUT=$(token outsider)

expect 401 "request without token is rejected" curl -s -o /dev/null -w '%{http_code} ' "$API/me"
expect 403 "valid token of unprovisioned user is rejected" call GET /me "$OUT"
expect 200 "platform admin signs in (first sign-in links identity)" call GET /me "$PA"
expect 201 "platform admin creates organization" call POST /platform/organizations "$PA" "{\"name\":\"Smoke Org $RUN\",\"slug\":\"smoke-$RUN\"}"
ORG=$(field "['id']")
expect 201 "platform admin creates tenant with tenant.admin as administrator" call POST /platform/tenants "$PA" \
  "{\"organizationId\":\"$ORG\",\"name\":\"Smoke Tenant $RUN\",\"slug\":\"smoke-tenant-$RUN\",\"initialAdminEmail\":\"tenant.admin@studio.local\",\"initialAdminDisplayName\":\"Tenant Admin\"}"
T=$(field "['id']")
expect 404 "platform admin has no implicit access to tenant data" call GET "/tenants/$T/workspaces" "$PA"
expect 201 "tenant admin creates workspace" call POST "/tenants/$T/workspaces" "$TA" '{"name":"Finance"}'
WS=$(field "['id']")
expect 201 "tenant admin creates project" call POST "/tenants/$T/workspaces/$WS/projects" "$TA" '{"name":"Accounts Payable"}'
P=$(field "['id']")
expect 201 "tenant admin creates environment" call POST "/tenants/$T/environments" "$TA" '{"name":"Production","type":"PRODUCTION"}'
expect 201 "tenant admin registers automation" call POST "/tenants/$T/projects/$P/automations" "$TA" '{"name":"Invoice intake","criticality":"HIGH","tags":["sap"]}'
A=$(field "['id']")
expect 200 "tenant admin saves a workflow" call PUT "/tenants/$T/automations/$A/workflow" "$TA" \
  '{"definition":{"schemaVersion":"1.0","nodes":[{"id":"start","type":"start"},{"id":"end","type":"end"}],"connections":[{"source":"start","sourcePort":"next","target":"end"}]}}'
DRAFT=$(field "['version']")
expect 201 "tenant admin publishes automation version" call POST "/tenants/$T/automations/$A/versions" "$TA" "{\"changeNotes\":\"Initial\",\"draftVersion\":$DRAFT}"
expect 201 "tenant admin provisions developer" call POST "/tenants/$T/members" "$TA" '{"email":"developer@studio.local","displayName":"Dana Developer"}'
DEV_ID=$(field "['userId']")
expect 403 "developer without a role cannot list environments" call GET "/tenants/$T/environments" "$DEV"
expect 201 "tenant admin assigns Automation Developer for the workspace" call POST "/tenants/$T/role-assignments" "$TA" \
  "{\"roleId\":\"00000000-0000-7000-8000-000000000002\",\"userId\":\"$DEV_ID\",\"workspaceId\":\"$WS\"}"
expect 200 "developer lists automations in permitted workspace" call GET "/tenants/$T/automations" "$DEV"
[ "$(field "['totalItems']")" = "1" ] && echo "PASS  developer sees exactly 1 automation" || { echo "FAIL  automation count"; exit 1; }
expect 403 "developer cannot create workspaces" call POST "/tenants/$T/workspaces" "$DEV" '{"name":"Nope"}'
expect 200 "developer has role notification" call GET "/tenants/$T/notifications" "$DEV"
expect 200 "audit chain verifies" call GET "/tenants/$T/audit-events/verification" "$TA"
[ "$(field "['valid']")" = "True" ] && echo "PASS  audit chain valid ($(field "['eventsChecked']") events)" || { echo "FAIL  audit chain"; exit 1; }
echo "All smoke checks passed for tenant $T"
