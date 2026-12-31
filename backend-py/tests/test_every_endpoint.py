"""Authorization of every endpoint, taken from the API's own description. A new endpoint is tested without further
work, and it fails here until somebody has written down which permission it needs (data/permissions.json)."""

import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from studio.secrets.internal.vault import VaultSecretStore
from tests.conftest import AUTOMATION_DEVELOPER, PLATFORM_ADMIN, TENANT_ADMINISTRATOR, Api, Studio, Tenant, bearer
from tests.test_credentials import store, vault  # noqa: F401 - fixtures
from tests.test_documents import kind, upload
from tests.test_resilience import waiting
from tests.test_workforce import Worker, new_worker
from tests.wf import Wf

RECORDED = Path(__file__).parent / "data" / "permissions.json"
SAMPLES = Path(__file__).parent / "data" / "automation_anywhere"
TENANT = "/api/v1/tenants/{tenantId}"
# Texts with a certain form, by the name of the field.
TEXTS = {"fingerprint": "0000-" * 7 + "0000", "email": "someone@test.local", "slug": "some-slug", "cron": "0 5 * * *",
         "version": "1.0.0", "packageId": "acme/x", "dueTime": "08:00", "timeZone": "UTC", "key": "some-key",
         "initialAdminEmail": "someone@test.local", "itemArgument": "item", "argument": "item",
         "kind": "FAILED_EXECUTIONS", "currency": "EUR"}
# Fields that hold the id of something, by the name the paths use.
IDS = {"targetProjectId": "project_id", "assigneeRoleId": "role_id"}


def sample(schema: dict[str, Any], schemas: dict[str, Any], name: str = "") -> Any:
    """A small value that fits: only what is required."""
    if "$ref" in schema:
        return sample(schemas[schema["$ref"].rsplit("/", 1)[1]], schemas, name)
    if "enum" in schema:
        return schema["enum"][0]
    if "const" in schema:
        return schema["const"]
    if options := schema.get("anyOf") or schema.get("allOf") or schema.get("oneOf"):
        return sample(options[0], schemas, name)
    match schema.get("type"):
        case "object":
            required = schema.get("required", [])
            return {n: sample(p, schemas, n) for n, p in schema.get("properties", {}).items() if n in required}
        case "array":
            return [sample(schema["items"], schemas, name) for _ in range(schema.get("minItems", 0))]
        case "integer" | "number":
            return max(schema.get("minimum", 1), 1)
        case "boolean":
            return False
        case "string":
            if schema.get("format") == "uuid":
                return f"<{IDS.get(name) or re.sub('([A-Z])', lambda m: '_' + m[1].lower(), name)}>"
            if schema.get("format") == "date-time":
                return datetime.now(UTC).isoformat()
            if schema.get("format") == "date":
                return "2026-12-24"
            return TEXTS.get(name, "x" * max(schema.get("minLength", 1), 1))
    return {}


class Endpoint:
    def __init__(self, method: str, path: str, description: dict[str, Any], schemas: dict[str, Any]) -> None:
        self.method, self.path = method.upper(), path
        self.name = f"{self.method} {path.removeprefix(TENANT) if path.startswith(TENANT) else path}"
        content = description.get("requestBody", {}).get("content", {})
        self.body = sample(content["application/json"]["schema"], schemas) if "application/json" in content else None
        self.query = {p["name"]: sample(p["schema"], schemas, p["name"]) for p in description.get("parameters", [])
                      if p["in"] == "query" and p.get("required")}
        self.parameters = re.findall(r"\{(\w+)\}", path)

    def call(self, api: Api, ids: dict[str, str], headers: dict[str, str]) -> Any:
        # Two names are used for different things.
        if "/migration-projects/" in self.path:
            ids = {**ids, "project_id": ids.get("migration_id", "")}
        if "/reviews/" in self.path:
            ids = {**ids, "review_id": ""}
        url = re.sub(r"\{(\w+)\}", lambda m: ids.get(m.group(1)) or str(uuid.uuid4()), self.path)
        query, body = (re.sub(r"<(\w+)>", lambda m: ids.get(m.group(1)) or str(uuid.uuid4()), json.dumps(part))
                       for part in (self.query, self.body))
        return api.client.request(self.method, url, params=json.loads(query), **(
            {"content": body, "headers": {**headers, "Content-Type": "application/json"}} if self.body is not None
            else {"headers": headers}))

    def knows(self, ids: dict[str, str]) -> bool:
        """Whether there is an object for every id in the path."""
        return all(ids.get(p) for p in self.parameters) and "/reviews/" not in self.path


@pytest.fixture(scope="module")
def endpoints(api: Api) -> list[Endpoint]:
    description = api.client.get("/api/openapi.json").json()
    found = [Endpoint(method, path, details, description["components"]["schemas"])
             for path, methods in description["paths"].items() for method, details in methods.items()]
    assert len(found) > 200
    return found


def test_the_description_names_every_part_of_an_address(api: Api) -> None:
    """Clients can be generated from the description only if it explains each {name} in a path."""
    for path, methods in api.client.get("/api/openapi.json").json()["paths"].items():
        for method, details in methods.items():
            described = {p["name"] for p in details.get("parameters", []) if p["in"] == "path"}
            assert described == set(re.findall(r"\{(\w+)\}", path)), f"{method} {path}"


def test_refusals_look_as_described(tenant: Tenant) -> None:
    description = tenant.api.client.get("/api/openapi.json").json()
    for path, methods in description["paths"].items():
        for method, details in methods.items():
            assert "4XX" in details["responses"] and "422" not in details["responses"], f"{method} {path}"
    problem = description["components"]["schemas"]["Refusal"]
    entry = problem["properties"]["errors"]["items"]["properties"]
    for path, body, status in (("/groups", {}, 400), ("/groups", {"name": "x" * 5000}, 400), ("/nothing", {}, 404),
                               ("/roles", {"name": "R", "permissions": ["no:such"]}, 400)):
        r = tenant.api.client.post(tenant.path(path), json=body, headers=bearer(tenant.admin))
        answer = r.json()
        assert (r.status_code, answer["status"], r.headers["content-type"]) == (
            status, status, "application/problem+json")
        assert set(problem["required"]) <= set(answer) <= set(problem["properties"])
        assert all(set(e) == set(entry) for e in answer.get("errors", []))


def objects(studio: Studio) -> dict[str, str]:
    """One of everything, by the names the paths use."""
    t = studio
    automation = t.published("Payments", waiting())
    version = t.get(f"/automations/{automation}/versions")[0]["id"]
    environment = t.post("/environments", {"name": "Production", "type": "PRODUCTION", "releaseRequired": False})["id"]
    execution = t.start(automation)["id"]
    queue = t.post("/queues", {
        "name": "Q", "automationId": automation, "versionNumber": 1, "itemArgument": "item", "maxConcurrency": 1,
        "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1})["id"]
    trigger = t.post("/triggers", {"name": "T", "automationId": automation, "versionNumber": 1, "kind": "SCHEDULE",
                                   "scheduleType": "CRON", "cron": "0 5 * * *", "timeZone": "UTC"})["id"]
    credential = t.post("/credentials", {"name": "erp", "type": "BASIC", "allowedHosts": ["db.example.com"],
                                         "values": {"username": "u", "password": "p"}})["id"]
    connection = t.post("/connections", {"name": "folder", "connector": "files", "config": {"folder": "x"}})["id"]
    group = t.post("/groups", {"name": "Team"})["id"]
    email, user = t.member("somebody")
    assignment = t.assign(AUTOMATION_DEVELOPER, userId=user)["id"]
    role = t.post("/roles", {"name": "Own", "permissions": ["automation:read"]})["id"]
    installation = t.post("/packages/studio/approval-by-amount/1.0.0/installations", {"projectId": t.project})["id"]
    document_type = kind(t)["id"]
    rule = t.post("/alert-rules", {"name": "R", "kind": "FAILED_EXECUTIONS", "minutes": 60, "threshold": 1,
                                   "severity": "INFO", "recipientRoleIds": [TENANT_ADMINISTRATOR]})["id"]
    level = t.post("/service-levels", {"automationId": automation, "maxMinutes": 5, "targetPercent": 95})["id"]
    publisher = t.post("/trusted-publishers", {"name": "A", "fingerprint": TEXTS["fingerprint"]})[0]["id"]
    released = t.post("/environments", {"name": "Released only", "type": "PRODUCTION"})["id"]
    release = t.post("/releases", {"automationId": automation, "versionNumber": 1, "environmentId": released})["id"]
    ask = (Wf().node("start", "start").node("yes", "end").node("no", "end")
           .node("ask", "humanApproval", title="'Pay?'", assigneeRoleId=TENANT_ADMINISTRATOR)
           .link("start>ask", "ask:approved>yes", "ask:rejected>no"))
    t.start(t.published("Ask", ask.as_map()))
    t.run()
    migration = t.post("/migration-projects", {"name": "M", "targetProjectId": t.project})["id"]
    r = t.api.client.post(t.path(f"/migration-projects/{migration}/exports?name=x"),
                          headers={**bearer(t.admin), "Content-Type": "application/octet-stream"},
                          content=(SAMPLES / "DateResolver.json").read_bytes())
    assert r.status_code == 201, r.text
    bot = t.get(f"/migration-projects/{migration}")["bots"][0]["id"]
    t.post(f"/migration-bots/{bot}/tests", {"name": "x", "inputs": {}})
    return {
        "tenantId": t.id, "workspace_id": t.workspace, "project_id": t.project, "automation_id": automation,
        "version_id": version, "environment_id": environment, "execution_id": execution, "queue_id": queue,
        "item_id": t.post(f"/queues/{queue}/items", {"payload": {}})["id"], "trigger_id": trigger,
        "release_id": release, "approval_id": t.get("/approvals")[0]["id"], "credential_id": credential,
        "connection_id": connection, "worker_id": new_worker(t).id, "document_id": upload(t)["id"],
        "kind_id": document_type, "migration_id": migration, "bot_id": bot,
        "case_id": t.get(f"/migration-bots/{bot}/tests")[0]["id"], "group_id": group, "user_id": user,
        "assignment_id": assignment, "role_id": role, "rule_id": rule, "level_id": level,
        "review_id": t.post("/access-reviews", {"name": "R", "dueAt": "2027-01-31T00:00:00Z"})["review"]["id"],
        "installation_id": installation, "publisher_id": publisher,
        "publisher": "studio", "name": "approval-by-amount", "version": "1.0.0", "email": email}


def test_nothing_answers_without_a_sign_in(endpoints: list[Endpoint], api: Api) -> None:
    """Not even the registration of a worker, which needs a key."""
    for headers in ({}, {"Authorization": "Bearer nonsense"}, {"Authorization": "Basic YTpi"}):
        assert {e.name for e in endpoints if e.call(api, {}, headers).status_code != 401} == set()


def test_members_of_other_tenants_learn_nothing(endpoints: list[Endpoint], studio: Studio, api: Api) -> None:
    stranger = bearer(Studio(api, studio.platform, studio.clock, studio.owner_url).admin)
    found = {e.name: e.call(api, {"tenantId": studio.id}, stranger).status_code
             for e in endpoints if e.path.startswith(TENANT)}
    assert set(found.values()) == {404}, {n: s for n, s in found.items() if s != 404}


def test_workers_and_people_cannot_take_each_others_place(endpoints: list[Endpoint], studio: Studio, api: Api) -> None:
    worker: Worker = new_worker(studio)
    for e in endpoints:
        if e.path.startswith("/api/v1/worker/"):
            if not e.path.endswith("/register"):
                assert e.call(api, {}, bearer(studio.admin)).status_code == 401, e.name
        else:
            assert e.call(api, {"tenantId": studio.id}, worker.headers).status_code == 401, e.name


def test_platform_administration_is_closed_to_tenants(endpoints: list[Endpoint], studio: Studio, api: Api) -> None:
    found = {e.name: e.call(api, {}, bearer(studio.admin)).status_code for e in endpoints
             if e.path.startswith("/api/v1/platform")}
    assert len(found) >= 8 and set(found.values()) == {403}, found


def test_every_endpoint_asks_for_the_recorded_permission(endpoints: list[Endpoint], studio: Studio, api: Api,
                                                         store: VaultSecretStore) -> None:  # noqa: F811
    """A member without any role gets nowhere, except where every member may go."""
    ids, (nobody, _) = objects(studio), studio.member("nobody")
    found = {}
    for e in endpoints:
        if not e.path.startswith(TENANT):
            continue
        if e.method == "GET" and e.knows(ids):  # so that "not found" below really means "not for you"
            assert e.call(api, ids, bearer(studio.admin)).status_code != 404, e.name
        r = e.call(api, ids, bearer(nobody))
        detail = str(r.json().get("detail", "")) if r.status_code >= 400 and r.content else ""
        permission = re.search(r"'([a-z]+:[a-z]+)' permission", detail)
        if r.status_code < 300:  # open to every member, so it may not show anything that belongs to somebody
            shown = {n for n, i in ids.items() if len(i) > 30 and n != "tenantId" and i in r.text}
            # Kinds of documents describe forms, not contents: every member may see them.
            assert shown <= ({"kind_id"} if "/document-types" in e.path else set()), e.name
        found[e.name] = permission.group(1) if permission else f"{r.status_code} {detail}".strip()
    if not RECORDED.exists():
        RECORDED.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    assert found == json.loads(RECORDED.read_text(encoding="utf-8"))


def test_ids_of_another_tenant_are_of_no_use(endpoints: list[Endpoint], studio: Studio, api: Api,
                                             store: VaultSecretStore) -> None:  # noqa: F811
    """An administrator of one tenant asks for the objects of another, in the own tenant's address."""
    theirs = objects(studio)
    mine = Studio(api, studio.platform, studio.clock, studio.owner_url)
    before = {table: studio.owner(f"select count(*) from {table} where tenant_id = %s", studio.id) for table in (
        "automation", "execution", "connection", "credential", "work_queue", "worker", "document", "role_assignment")}
    tried = 0
    for e in endpoints:
        if not e.path.startswith(TENANT) or not set(e.parameters) - {"tenantId", "publisher", "name", "version"}:
            continue
        r = e.call(api, {**theirs, "tenantId": mine.id}, bearer(mine.admin))
        # 400: something else in the request is wrong. It must not work, and must not say that the object exists.
        assert r.status_code in (400, 404), f"{e.name}: {r.status_code} {r.text[:300]}"
        tried += 1
    assert tried > 80
    for table, count in before.items():
        assert studio.owner(f"select count(*) from {table} where tenant_id = %s", studio.id) == count, table


def test_the_operator_has_no_way_into_a_tenant(endpoints: list[Endpoint], studio: Studio, api: Api) -> None:
    found = {e.name: e.call(api, {"tenantId": studio.id}, bearer(PLATFORM_ADMIN)).status_code
             for e in endpoints if e.path.startswith(TENANT)}
    assert set(found.values()) == {404}
