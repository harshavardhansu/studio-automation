"""Language models as a connector (ADR-0014): what they are used for, what it costs, and the budget."""

import uuid
from typing import Any

import pytest

from studio.connectors import CONNECTORS
from studio.secrets.internal.vault import VaultSecretStore
from studio.shared.context import TenantContext
from studio.workflow import validate
from tests.conftest import AUDITOR, VIEWER, Studio
from tests.test_credentials import store, vault  # noqa: F401 - fixtures
from tests.test_workforce import Worker, new_worker
from tests.wf import StubEnvironment, Wf

AI = "connector:ai:1"


def model_connection(studio: Studio, name: str = "model", **config: Any) -> dict[str, Any]:
    known = [c for c in studio.get("/credentials") if c["name"] == "model_key"]
    key = known[0] if known else studio.post("/credentials", {
        "name": "model_key", "type": "API_KEY", "allowedHosts": ["api.anthropic.com"], "headerName": "x-api-key",
        "values": {"key": "secret-model-key"}})
    created: dict[str, Any] = studio.post("/connections", {
        "name": name, "connector": "ai", "credentialId": key["id"], "config": config})
    return created


def usage(requested: str, input_tokens: int = 1000, output_tokens: int = 100) -> dict[str, Any]:
    return {"model": f"{requested}-exact", "requested": requested, "inputTokens": input_tokens,
            "outputTokens": output_tokens}


def report(w: Worker, task: str, *used: dict[str, Any], status: str = "SUCCEEDED", outputs: Any = None,
           code: str | None = None) -> Any:
    return w.post(f"/tasks/{task}/result", {"status": status, "outputs": outputs or {}, "errorCode": code,
                                            "usage": list(used)})


def classify(**config: Any) -> Wf:
    settings = {"connector": "ai", "connectorVersion": 1, "operation": "classify", "connection": "model",
                "inputs": {"text": "mail", "categories": "{'order': 'Wants to buy'}"}, "resultVariable": "r", **config}
    return (Wf().arg("mail", "STRING").out("category", "STRING").var("r", "OBJECT", "{}").node("start", "start")
            .node("sort", "connectorOperation", **settings).node("end", "end", outputs={"category": "r.category"})
            .link("start>sort", "sort>end"))


def test_defaults_and_prices() -> None:
    spec = CONNECTORS["ai"]
    assert spec.check_config({}) == {
        "provider": "anthropic", "host": "api.anthropic.com", "tls": "verify", "model": "claude-opus-5-6",
        "effort": "medium", "maxOutputTokens": 16000}
    assert spec.check_config({"inputPrice": "4.50"})["inputPrice"] == "4.50"
    for wrong in ("4,50", "-1", "free", "1e3"):
        with pytest.raises(ValueError, match="must be a number such as"):
            spec.check_config({"inputPrice": wrong})
    with pytest.raises(ValueError, match="only for the worker's own machine"):
        spec.check_config({"tls": "off"})


def test_the_platforms_own_operation_is_not_offered() -> None:
    issues = [i.code for i in validate(classify(operation="converse").build(), StubEnvironment()).errors]
    assert issues == ["unknown-operation"]


def test_use_is_recorded_with_its_cost(studio: Studio, store: VaultSecretStore) -> None:  # noqa: F811
    connection = model_connection(studio, inputPrice="4", outputPrice="20", fallbackModel="small")
    w = new_worker(studio, capabilities=[AI])
    e = studio.start(studio.published("Sort", classify().as_map()), mail="Hello")["id"]
    studio.run()
    task = w.claim()
    assert task["payload"]["timeoutSeconds"] == 120 and "secret-model-key" not in str(task)
    w.post(f"/tasks/{task['taskId']}/start")
    used = [usage("claude-opus-5-6", 1_000_000, 1000), usage("small")]
    assert report(w, task["taskId"], *used, outputs={"category": "order"})["accepted"]
    # A report that is repeated because the first answer was lost does not count twice.
    assert not report(w, task["taskId"], *used)["accepted"]
    studio.run()
    assert studio.execution(e)["outputs"] == {"category": "order"}
    rows = {r["model"]: r for r in studio.get("/model-usage")}
    main, small = rows["claude-opus-5-6-exact"], rows["small-exact"]
    assert (main["cost"], main["answers"], main["purpose"]) == ("4.020000", 1, "classify")
    assert (small["cost"], small["answersWithoutPrice"], small["inputTokens"]) == (None, 1, 1000)
    assert main["connectionId"] == connection["id"] and studio.get("/model-usage", user=studio.with_role(AUDITOR))
    studio.get("/model-usage", 403, studio.with_role(VIEWER))
    other = Studio(studio.api, studio.platform, studio.clock, studio.owner_url)
    assert other.get("/model-usage") == []
    with TenantContext.run_as(uuid.UUID(other.id)):
        assert studio.platform.db.scalar("select count(*) from model_usage") == 0


def test_a_failed_operation_is_billed_too_and_the_budget_ends_it(studio: Studio, store: VaultSecretStore  # noqa: F811
                                                                 ) -> None:
    model_connection(studio, inputPrice="4", outputPrice="20", monthlyBudget="1.00")
    w = new_worker(studio, capabilities=[AI])
    automation = studio.published("Sort", classify().as_map())
    studio.start(automation, mail="a")
    studio.run()
    task = w.begin()
    report(w, task, usage("claude-opus-5-6", 250_000, 0), status="FAILED", code="InvalidModelOutput")
    studio.run()
    assert studio.get("/model-usage")[0]["cost"] == "1.000000"
    # The next one is not even handed to a worker. Workflows can catch it, for example to ask a person.
    stopped = studio.start(automation, mail="b")["id"]
    studio.run()
    failed = studio.execution(stopped)
    assert (failed["status"], failed["error"]["code"]) == ("FAILED", "BudgetExceeded")
    assert "(1.00) is used up" in failed["error"]["message"] and w.claim() is None
