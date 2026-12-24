"""A tenant as it could look after some months: automations, members, and a history of executions."""

from dataclasses import dataclass, field
from typing import Any

from benchmarks.stack import Stack
from tests.conftest import AUTOMATION_DEVELOPER, Api, Tenant
from tests.wf import Wf, assign


@dataclass
class World:
    tenant: Tenant
    project: str
    automations: dict[str, str] = field(default_factory=dict)
    members: list[str] = field(default_factory=list)

    def publish(self, name: str, definition: Wf) -> str:
        t = self.tenant
        a: str = t.post(f"/projects/{self.project}/automations", {"name": name, "criticality": "MEDIUM"})["id"]
        saved = t.put(f"/automations/{a}/workflow", {"definition": definition.as_map()})
        assert not [i for i in saved["issues"] if i["severity"] == "ERROR"], saved["issues"]
        t.post(f"/automations/{a}/versions", {"draftVersion": saved["version"]})
        self.automations[name] = a
        return a


def calculation() -> Wf:
    """Ten activities: some assignments, a decision, and a loop over five items. No worker is needed."""
    return (Wf().arg("n", "INTEGER").out("total", "INTEGER").var("sum", "INTEGER", "0").var("label", "STRING", "''")
            .node("start", "start").node("a", "assign", assignments=assign(label="'Invoice ' + string(n)"))
            .node("if", "if", condition="n % 2 == 0").node("even", "assign", assignments=assign(sum="n"))
            .node("odd", "assign", assignments=assign(sum="n + 1"))
            .node("each", "forEach", items="[1, 2, 3, 4, 5]", itemVariable="i", itemType="INTEGER")
            .node("add", "assign", assignments=assign(sum="sum + i"))
            .node("log", "log", level="INFO", message="label + ': ' + string(sum)")
            .node("end", "end", outputs={"total": "sum"})
            .link("start>a", "a>if", "if:true>even", "if:false>odd", "even>each", "odd>each", "each:body>add",
                  "each:done>log", "log>end"))


def request() -> Wf:
    """One task for a worker."""
    return (
        Wf()
        .arg("n", "INTEGER")
        .out("status", "INTEGER")
        .var("r", "OBJECT", "{}")
        .node("start", "start")
        .node(
            "call",
            "httpRequest",
            method="GET",
            url="'https://erp.example.test/orders/' + string(n)",
            responseVariable="r",
        )
        .node("end", "end", outputs={"status": "int(r.status)"})
        .link("start>call", "call>end")
    )


def item() -> Wf:
    return (Wf().arg("item", "ANY").out("n", "INTEGER").node("start", "start")
            .node("end", "end", outputs={"n": "int(item.n)"}).link("start>end"))


def build(stack: Stack, automations: int = 200, members: int = 50, history: int = 50_000) -> World:
    api = Api(stack.client())  # type: ignore[arg-type]
    tenant = Tenant(api)
    workspace = tenant.post("/workspaces", {"name": "Finance"})["id"]
    world = World(tenant, tenant.post(f"/workspaces/{workspace}/projects", {"name": "Accounts"})["id"])
    for name, wf in (("Calculation", calculation()), ("Request", request()), ("Item", item())):
        world.publish(name, wf)
    for n in range(members):
        email, user_id = tenant.member(f"member{n}")
        tenant.assign(AUTOMATION_DEVELOPER, userId=user_id)
        world.members.append(email)
    first = tenant.post("/executions", {"automationId": world.automations["Calculation"], "inputs": {"n": 7}})["id"]
    _wait(tenant, first)
    _multiply(stack, tenant.id, world.automations["Calculation"], automations, first, history)
    return world


def _wait(tenant: Tenant, execution: str) -> dict[str, Any]:
    import time
    for _ in range(200):
        found: dict[str, Any] = tenant.get(f"/executions/{execution}")["execution"]
        if found["endedAt"]:
            assert found["status"] == "SUCCEEDED", found["error"]
            return found
        time.sleep(0.05)
    raise TimeoutError(execution)


def _columns(stack: Stack, table: str, *without: str) -> str:
    return ", ".join(c for (c,) in stack.sql(
        "select column_name from information_schema.columns where table_name = %s and is_generated = 'NEVER' "
        "order by ordinal_position", table) if c not in without)


def _multiply(stack: Stack, tenant: str, automation: str, automations: int, execution: str, history: int) -> None:
    """Copies of a real automation and a real execution, spread over the last 180 days."""
    a = _columns(stack, "automation", "id", "name")
    stack.sql(f"insert into automation (id, name, {a}) select uuidv7(), 'Automation ' || n, {a} from automation, "
              "generate_series(1, %s) n where id = %s", automations, automation)
    stack.sql("create table copies as select uuidv7() as id, n, random() * interval '180 days' as ago "
              "from generate_series(1, %s) n", history)
    times = "created_at", "queued_at", "started_at", "ended_at", "updated_at"
    e = _columns(stack, "execution", "id", "trigger_key", *times)
    shifted = ", ".join(f"{t} - c.ago" for t in times)
    stack.sql(f"insert into execution (id, {', '.join(times)}, {e}) select c.id, {shifted}, {e} "
              "from (select * from execution where id = %s) x, copies c", execution)
    for table, moments in (("execution_step", ("started_at", "updated_at")), ("execution_transition", ("occurred_at",)),
                           ("execution_log", ("logged_at",))):
        kept = _columns(stack, table, "id", "execution_id", *moments)
        stack.sql(f"insert into {table} (execution_id, {', '.join(moments)}, {kept}) select c.id, "
                  f"{', '.join(f'{m} - c.ago' for m in moments)}, {kept} from (select * from {table} "
                  "where execution_id = %s) x, copies c", execution)
    stack.sql("drop table copies")
    stack.sql("vacuum analyze")
