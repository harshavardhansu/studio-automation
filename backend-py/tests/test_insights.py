"""Insights: measured figures, calculated costs and estimates (ADR-0018)."""

import csv
import io
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from tests.conftest import AUTOMATION_DEVELOPER, VIEWER, Api, Studio, bearer
from tests.test_operations import failing
from tests.test_orchestration import doubler, item_processor, sleeper
from tests.test_workforce import new_worker, register_vendor, start


def today(studio: Studio) -> date:
    return studio.clock().astimezone(UTC).date()


def insights(studio: Studio, days: int = 7, user: str | None = None, expected: int = 200, **more: str) -> Any:
    last = today(studio)
    query = {"from": str(last - timedelta(days=days - 1)), "to": str(last), **more}
    return studio.get("/insights?" + "&".join(f"{k}={v}" for k, v in query.items()), expected, user)


def move(studio: Studio, execution_id: str, days: int) -> None:
    """Makes an execution older, with everything about it."""
    studio.owner("""update execution set created_at = created_at - make_interval(days => %s),
                    started_at = started_at - make_interval(days => %s), ended_at = ended_at - make_interval(days => %s)
                     where id = %s""", days, days, days, execution_id)


def test_figures_are_counted_from_real_executions(studio: Studio) -> None:
    s = studio
    pay, count = s.published("Payments", failing()), s.published("Counter", doubler())
    good = [s.start(pay, fail=False)["id"] for _ in range(3)]
    bad = s.start(pay, fail=True)["id"]
    s.start(count, x=2)
    s.run()
    waiting = s.start(s.published("Slow", sleeper(3600)))["id"]
    s.run()
    cancelled = s.start(count, x=2)["id"]
    s.post(f"/executions/{cancelled}/cancel", None, 200)
    before = s.start(pay, fail=True)["id"]
    s.run()
    move(s, good[0], 1)
    move(s, before, 8)

    found = insights(s)
    t = found["totals"]
    assert {k: t[k] for k in ("executions", "succeeded", "failed", "unclear", "cancelled", "open")} == {
        "executions": 7, "succeeded": 4, "failed": 1, "unclear": 0, "cancelled": 1, "open": 1}
    assert t["successRate"] == 80.0 and t["runMedian"] >= 0 and t["waitP95"] >= t["waitMedian"]
    assert (found["before"]["executions"], found["before"]["successRate"]) == (1, 0.0)
    assert len(found["days"]) == 7
    assert [d["succeeded"] for d in found["days"]][-2:] == [1, 3] and sum(d["failed"] for d in found["days"]) == 1
    rows = {a["name"]: a for a in found["automations"]}
    assert found["automations"][0]["name"] == "Payments"
    assert (rows["Payments"]["executions"], rows["Payments"]["successRate"]) == (4, 75.0)
    assert rows["Slow"]["open"] == 1 and rows["Slow"]["successRate"] is None and waiting
    [failure] = found["failures"]
    assert (failure["automationName"], failure["code"], failure["activity"], failure["count"], failure["before"],
            failure["exampleId"]) == ("Payments", "Broken", "stop", 1, 1, bad)
    # Nothing is known about costs and savings, so nothing is claimed.
    assert (found["cost"], found["rates"], found["estimates"], rows["Payments"]["cost"]) == (None, None, [], None)

    assert insights(s, automationId=count)["totals"]["executions"] == 2
    insights(s, 401, expected=400)
    insights(s, timeZone="Nowhere/Town", expected=400)
    insights(s, user=s.member("stranger")[0], expected=403)


def test_costs_come_from_measured_time_and_entered_rates(studio: Studio) -> None:
    s = studio
    robot = new_worker(s)
    a = s.published("Register vendor", register_vendor())
    e = start(s, a)
    task = robot.begin()
    s.clock.advance(timedelta(seconds=36))
    robot.result(task, outputs={"extracted": {"reference": "V"}})
    s.run()
    s.owner("""insert into model_usage (tenant_id, connection_id, connection_name, model, purpose, source_id, position,
                                        execution_id, input_tokens, output_tokens, cost, created_at)
               values (%s, uuidv7(), 'ai', 'm', 'agent', uuidv7(), 1, %s, 10, 10, 0.5, now()),
                      (%s, uuidv7(), 'ai', 'm', 'agent', uuidv7(), 1, %s, 10, 10, null, now())""", s.id, e, s.id, e)
    viewer = s.with_role(VIEWER)
    rates = {"currency": "EUR", "workerHour": 100, "platformMonth": 304.375, "source": "Controlling, December 2026"}
    s.put("/insights/rates", rates, 403, viewer)
    s.put("/insights/rates", {**rates, "currency": "Euro"}, 400)
    s.put("/insights/rates", {**rates, "source": " "}, 400)
    saved = s.put("/insights/rates", rates)
    assert (saved["version"], saved["updatedBy"]) == (1, s.admin)
    s.put("/insights/rates", rates, 409)

    found = insights(s, 1)
    [row] = found["automations"]
    assert 36 <= row["workerSeconds"] <= 37 and (row["aiCost"], row["aiAnswersWithoutPrice"]) == (0.5, 1)
    # 36 s at 100 an hour, one day of the platform, and the priced answers of the model.
    assert found["cost"] == {"worker": 1.0, "ai": 0.5, "platform": 10.0, "total": pytest.approx(11.5, abs=0.03),
                             "perExecution": pytest.approx(11.5, abs=0.03), "perItem": None}
    assert row["cost"] == found["cost"]
    [w] = found["workers"]
    assert (w["name"], w["tasks"], w["failedTasks"]) == ("Robot", 1, 0)
    assert insights(s, 1, viewer)["workers"]  # a viewer may see workers


def test_estimates_need_an_assumption_with_a_source(studio: Studio) -> None:
    s = studio
    a = s.published("Items", item_processor())
    queue = s.post("/queues", {"name": "Invoices", "automationId": a, "versionNumber": 1, "itemArgument": "item",
                               "maxConcurrency": 2, "maxAttempts": 1, "retryInitialSeconds": 0, "retryBackoff": 1})
    for mode in ("good", "good", "good", "business"):
        s.post(f"/queues/{queue['id']}/items", {"payload": {"seconds": 0, "mode": mode, "ref": "x"}})
    for _ in range(4):
        s.run(1)
    case = {"unit": "WORK_ITEM", "minutesPerUnit": 10, "personHour": 30, "buildCost": 100, "monthCost": 5,
            "source": "Measured by the accounts team in week 50"}
    developer = s.with_role(AUTOMATION_DEVELOPER)
    s.put(f"/automations/{a}/business-case", case, 403, developer)
    s.put(f"/automations/{a}/business-case", {**case, "source": ""}, 400)
    s.put(f"/automations/{a}/business-case", case)
    s.put(f"/automations/{a}/business-case", case, 409)
    found = insights(s, 1, developer)
    [q] = found["queues"]
    assert (q["added"], q["done"], q["failed"], q["waiting"]) == (4, 3, 1, 0) and q["waitP95"] >= q["waitMedian"] >= 0
    assert found["itemsDone"] == 3 and found["automations"][0]["itemsDone"] == 3
    [e] = found["estimates"]
    # 3 items of 10 minutes at 30 an hour are 15 a day.
    assert (e["units"], e["hoursSaved"], e["saved"]) == (3, 0.5, 15.0)
    month = 15 * 30.4375
    assert e["monthSaved"] == pytest.approx(month, abs=0.01) and e["monthCost"] == 5
    assert e["paybackMonths"] == round(100 / (month - 5), 1)
    assert e["yearCost"] == 160 and e["yearRoi"] == round(100 * (12 * month - 160) / 160, 1)
    assert e["assumption"]["source"].startswith("Measured by") and e["assumption"]["updatedBy"] == s.admin
    s.delete(f"/automations/{a}/business-case")
    assert insights(s, 1)["estimates"] == []
    assert {"BUSINESS_CASE_CHANGED", "BUSINESS_CASE_DELETED"} <= set(s.audited())


def test_members_only_see_the_figures_of_their_workspaces(studio: Studio, api: Api) -> None:
    s = studio
    s.start(s.published("Finance job", doubler()), x=1)
    hr = s.post("/workspaces", {"name": "HR"})["id"]
    project = s.post(f"/workspaces/{hr}/projects", {"name": "People"})["id"]
    a = s.post(f"/projects/{project}/automations", {"name": "HR job", "criticality": "LOW"})["id"]
    s.put(f"/automations/{a}/workflow", {"definition": doubler()})
    s.post(f"/automations/{a}/versions", {"draftVersion": 0})
    s.start(a, x=1)
    s.run()
    email, user_id = s.member("hr")
    s.assign(VIEWER, userId=user_id, workspaceId=hr)
    assert insights(s, 1)["totals"]["executions"] == 2
    seen = insights(s, 1, email)
    assert [r["name"] for r in seen["automations"]] == ["HR job"] and seen["totals"]["executions"] == 1
    assert seen["workers"] is None and seen["migration"] is None
    other = Studio(api, s.platform, s.clock, s.owner_url)
    assert insights(other, 1)["totals"]["executions"] == 0
    assert insights(other, 1, automationId=a)["totals"]["executions"] == 0


def test_days_follow_the_time_zone_and_tables_can_be_exported(studio: Studio) -> None:
    s = studio
    a = s.published("=cmd()", doubler())
    e = s.start(a, x=1)["id"]
    s.run()
    # 20:30 UTC on the 1st is the 2nd in India.
    s.owner("update execution set created_at = %s where id = %s", datetime(2026, 11, 1, 20, 30, tzinfo=UTC), e)

    def days(zone: str) -> dict[str, int]:
        found = s.get(f"/insights?from=2026-11-01&to=2026-11-03&timeZone={zone}")
        return {d["day"]: d["succeeded"] for d in found["days"] if d["succeeded"]}

    assert days("UTC") == {"2026-11-01": 1}
    # Browsers still use this old name, and not every database knows it.
    assert days("Asia/Calcutta") == {"2026-11-02": 1}
    assert days("America/New_York") == {"2026-11-01": 1}  # a day of 25 hours
    for unknown in ("Mars/Base", "America", "x" * 300, "a%0Ab"):  # the second is a folder of the time zone database
        s.get(f"/insights?from=2026-11-01&to=2026-11-03&timeZone={unknown}", 400)
    r = s.api.client.get(s.path("/insights/export?what=automations&from=2026-11-01&to=2026-11-03"),
                         headers=bearer(s.admin))
    assert 'filename="automations-2026-11-01-2026-11-03.csv"' in r.headers["content-disposition"]
    [row] = csv.DictReader(io.StringIO(r.text.removeprefix("\ufeff")))
    assert (row["name"], row["executions"], row["successRate"], row["cost"]) == ("'=cmd()", "1", "100.0", "")
