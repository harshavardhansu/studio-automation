"""Definitions: canonical form, validation and comparison. Ports WorkflowValidatorTests and DefinitionDiffTests."""

import json
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from studio.workflow import (
    ACTIVITIES_JSON,
    EmptyEnvironment,
    InvalidDefinition,
    ValidationIssue,
    WorkflowDefinition,
    compare,
    content_hash,
    pretty,
    read_definition,
    storage_json,
    validate,
)
from studio.workflow.definition import canonical
from tests.wf import StubEnvironment, Wf, assign

DATA = Path(__file__).parent / "data"
EMPTY = EmptyEnvironment()
RECORDED = json.loads((DATA / "definitions_java_results.json").read_text(encoding="utf-8"))


def errors(wf: Wf) -> list[ValidationIssue]:
    return validate(wf.build(), EMPTY).errors


def codes(wf: Wf) -> list[str]:
    return [i.code for i in errors(wf)]


# Compared with the Java backend

@pytest.mark.parametrize("recorded", RECORDED, ids=range(len(RECORDED)))
def test_same_canonical_form_hash_and_issues_as_java(recorded: dict[str, Any]) -> None:
    text = json.dumps(recorded["input"])
    if "error" in recorded:
        with pytest.raises(InvalidDefinition):
            read_definition(text)
        return
    definition = read_definition(text)
    assert canonical(definition) == recorded["canonical"]
    assert pretty(definition) == recorded["pretty"]
    assert content_hash(definition) == recorded["hash"]
    # Added after the migration: GET requests with a body are refused.
    issues = [(i.severity, i.code, i.node_id, i.field, i.message) for i in validate(definition, EMPTY).issues
              if "a GET request cannot have a body" not in i.message]
    expected = [(i["severity"], i["code"], i["nodeId"], i["field"], i["message"]) for i in recorded["issues"]]
    # Different wording only: syntax errors; the refused headers and browser steps, which are more now.
    reworded = re.compile("mismatched input|not an Authorization header|step [0-9]+: action must be one of")
    assert [i[:4] if reworded.search(e[4]) else i for i, e in zip(issues, expected, strict=True)] == [
        e[:4] if reworded.search(e[4]) else e for e in expected]


def test_catalog_matches_java() -> None:
    java = json.loads((DATA / "catalog_java.json").read_text(encoding="utf-8"))
    ours = {a["type"]: a for a in ACTIVITIES_JSON}
    # API requests and desktop actions were built after the migration, and browser actions gained credentials.
    assert set(ours) - {a["type"] for a in java} == {
        "desktopActions", "connectorOperation", "processDocument", "aiAgent", "exitLoop", "nextItem", "openPoint"}
    for theirs in java:
        if theirs["type"] not in ("httpRequest", "browserActions"):
            assert ours[theirs["type"]] == theirs


# Canonical form

def test_starter_workflow_is_valid_and_canonical_form_is_stable() -> None:
    starter = WorkflowDefinition.starter()
    assert validate(starter, EMPTY).valid
    reread = read_definition(pretty(starter))
    assert canonical(reread) == canonical(starter)
    assert content_hash(reread) == content_hash(starter)
    assert len(content_hash(starter)) == 64


def test_canonical_form_ignores_order_of_nodes_connections_and_keys() -> None:
    a = (Wf().var("x", "INTEGER", "1").node("start", "start")
         .node("set", "assign", assignments=[{"variable": "x", "value": "2"}]).node("end", "end")
         .link("start>set", "set>end"))
    b = (Wf().var("x", "INTEGER", "1").node("end", "end")
         .node("set", "assign", assignments=[{"value": "2", "variable": "x"}]).node("start", "start")
         .link("set>end", "start>set"))
    assert content_hash(a.build()) == content_hash(b.build())


def test_storage_form_keeps_large_decimals_decimal() -> None:
    wf = Wf().node("start", "start").as_map()
    wf["arguments"] = [{"name": "x", "type": "ANY", "required": False, "defaultValue": 12345678.0}]
    definition = read_definition(wf)
    assert '"defaultValue":12345678.0' in storage_json(definition)
    assert content_hash(read_definition(storage_json(definition))) == content_hash(definition)


def test_codec_rejects_unknown_fields_and_unsupported_schema_versions() -> None:
    for text, message in (
            ('{"schemaVersion":"1.0","nodez":[]}', "nodez"), ('{"schemaVersion":"1.0","nodez":null}', "nodez"),
            ('{"schemaVersion":"1.0","source_port":1}', "source_port"),
            ('{"schemaVersion":"9.0"}', "Unsupported schemaVersion"), ("not json", "not valid JSON"), ("[]", "object"),
            ("", "empty"), ("[" * 100_000, "not valid JSON"),
            ('{"schemaVersion":"1.0","nodes":[{"id":"a","type":"log","config":{"x":NaN}}]}', "out of range"),
            ('{"schemaVersion":"1.0","nodes":[{"id":"a","type":"log","config":{"x":9223372036854775808}}]}', "range"),
            ('{"schemaVersion":"1.0","description":"\\ud800"}', "Unicode"),
            ('{"schemaVersion":"1.0","nodes":[{"id":null,"type":"start"}]}', "needs an id"),
            ('{"schemaVersion":"1.0","nodes":[{"id":"a"},{"type":"end"}]}', "needs an id"),
            ('{"schemaVersion":"1.0","connections":[{"source":"a","target":"b"}]}', "needs source"),
            (json.dumps({"schemaVersion": "1.0", "description": "x" * 1_000_001}), "1 MB")):
        with pytest.raises(InvalidDefinition, match=message):
            read_definition(text)


# Validation

def test_expressions_are_type_checked_against_declared_variables() -> None:
    found = errors(Wf().var("total", "NUMBER", "0.0").node("start", "start")
                   .node("check", "if", condition="totl > 10").node("log", "log", level="INFO", message="total")
                   .node("end", "end").link("start>check", "check:true>log", "check:false>end", "log>end"))
    by_code = {i.code: i for i in found}
    assert set(by_code) == {"invalid-expression", "type-mismatch"} and len(found) == 2
    assert by_code["invalid-expression"].node_id == "check"
    assert "undeclared reference to 'totl'" in by_code["invalid-expression"].message
    assert "must produce a string but produces double" in by_code["type-mismatch"].message


@pytest.mark.parametrize(("written", "hint"), [
    ("Hello world", "'Hello world'"), ("Hello", "'Hello'"), ("3 days left!", "'3 days left!'"),
    ("report.xlsx", "'report.xlsx'"), ("Don't worry", '"Don\'t worry"'), ("Order in Berlin", "'Order in Berlin'"),
    ("Grüße an Zoë", "'Grüße an Zoë'"), ("x" * 90, f"'{'x' * 57}...'"),
    # These are formulas with another mistake.
    ("totl + 1", None), ("size(totl)", None), ("'Hello' world", None), ("params.limit", None),
    ("totl > 3 ? 'a' : 'b'", None)])
def test_text_without_quotation_marks_is_explained(written: str, hint: str | None) -> None:
    def message(kind: str, *links: str, **config: str) -> str:
        found = errors(Wf().node("start", "start").node("step", kind, **config).node("end", "end")
                       .link("start>step", *links))
        return next(i.message for i in found if i.code == "invalid-expression")

    asked = "If this is meant as text, it needs quotation marks: "
    shown = message("log", "step>end", level="INFO", message=written)
    assert shown.endswith(f" {asked}{hint}") if hint else asked not in shown
    assert asked not in message("if", "step:true>end", "step:false>end", condition=written)  # that is never a text


def test_structure_rules_are_enforced() -> None:
    cycle = (Wf().node("start", "start").node("a", "log", message="'a'").node("b", "log", message="'b'")
             .link("start>a", "a>b", "b>a"))
    assert "cycle" in codes(cycle)
    unreachable = Wf().node("start", "start").node("end", "end").node("lost", "log", message="'x'").link("start>end")
    assert codes(unreachable) == ["unreachable"]
    open_branch = (Wf().node("start", "start").node("check", "if", condition="true").node("end", "end")
                   .link("start>check", "check:true>end"))
    assert any("Output 'False' of 'check' is not connected" in i.message for i in errors(open_branch))
    assert "missing-start" in codes(Wf().node("end", "end"))


def test_connections_cannot_leave_a_loop_body() -> None:
    wf = (Wf().arg("items", "LIST").node("start", "start").node("loop", "forEach", items="items", itemVariable="item")
          .node("inside", "log", message="string(item)").node("end", "end")
          .link("start>loop", "loop:body>inside", "inside>end", "loop:done>end"))
    assert "crosses-scope" in codes(wf)


def test_loop_item_is_only_visible_inside_the_body() -> None:
    wf = (Wf().arg("items", "LIST").node("start", "start").node("loop", "forEach", items="items", itemVariable="item")
          .node("inside", "log", message="string(item)").node("after", "log", message="string(item)").node("end", "end")
          .link("start>loop", "loop:body>inside", "loop:done>after", "after>end"))
    assert [i.node_id for i in errors(wf)] == ["after"]


def test_arguments_are_read_only_and_outputs_must_be_set() -> None:
    wf = (Wf().arg("invoiceId", "STRING").out("status", "STRING").node("start", "start")
          .node("set", "assign", assignments=assign(invoiceId="'x'")).node("end", "end").link("start>set", "set>end"))
    found = {i.code: i.message for i in errors(wf)}
    assert set(found) == {"unknown-variable", "missing-output"}
    assert "read-only" in found["unknown-variable"]


def test_parallel_branches_may_not_set_the_same_variable() -> None:
    wf = (Wf().var("x", "INTEGER").node("start", "start").node("par", "parallel", branches=2)
          .node("a", "assign", assignments=assign(x="1")).node("b", "assign", assignments=assign(x="2"))
          .node("end", "end").link("start>par", "par:branch-1>a", "par:branch-2>b", "par>end"))
    assert codes(wf) == ["parallel-write-conflict"]


def test_switch_cases_must_be_comparable_with_the_value() -> None:
    wf = (Wf().arg("tier", "STRING").node("start", "start")
          .node("sw", "switch", value="tier",
                cases=[{"port": "gold", "match": "'gold'"}, {"port": "silver", "match": "2"}])
          .node("end", "end").link("start>sw", "sw:gold>end", "sw:silver>end", "sw:default>end"))
    [issue] = errors(wf)
    assert "case 'silver'" in issue.message


def test_unsupported_error_policy_and_unknown_settings_are_rejected() -> None:
    retry = {"retry": {"maxAttempts": 3, "initialIntervalSeconds": 1, "backoffCoefficient": 2.0}}
    wf = (Wf().node("start", "start").node("log", "log", retry, message="'x'", colour="red").node("end", "end")
          .link("start>log", "log>end"))
    assert sorted(codes(wf)) == ["retry-not-supported", "unknown-field"]


def test_sub_workflow_contract_is_checked() -> None:
    child = uuid4()
    callee = (Wf().arg("amount", "NUMBER").out("approved", "BOOLEAN").node("start", "start")
              .node("end", "end", outputs={"approved": "amount < 100.0"}).link("start>end").build())
    env = StubEnvironment().add(child, 1, "Check", callee)

    def caller(version: int, **config: Any) -> list[str]:
        wf = (Wf().var("ok", "STRING").node("start", "start")
              .node("call", "invokeWorkflow", automationId=str(child), version=version, **config).node("end", "end")
              .link("start>call", "call>end"))
        return sorted(i.code for i in validate(wf.build(), env).errors)

    assert caller(1, inputs={"amout": "5.0"}, outputs={"ok": "approved"}) == [
        "missing-input", "type-mismatch", "unknown-input"]
    assert caller(2) == ["unknown-subworkflow"]


def test_parameters_warn_when_the_configuration_key_is_missing() -> None:
    wf = (Wf().param("limit", "NUMBER", "invoice.limit").node("start", "start")
          .node("log", "log", message="string(params.limit)").node("end", "end").link("start>log", "log>end").build())
    result = validate(wf, EMPTY)
    assert result.valid
    assert [i.code for i in result.issues] == ["unknown-config-key"]
    assert not validate(wf, StubEnvironment({"invoice.limit": 10.0})).issues


# Comparison

def base() -> Wf:
    return (Wf().arg("name", "STRING").node("start", "start").node("hello", "log", message="'Hello ' + name")
            .node("end", "end").link("start>hello", "hello>end"))


def test_identical_definitions_have_no_changes() -> None:
    result = compare(base().build(), base().build())
    assert result.identical
    assert result.from_hash == result.to_hash


def test_reports_node_argument_and_connection_changes() -> None:
    new = (Wf().arg("name", "STRING", False).node("start", "start")
           .node("hello", "log", level="WARN", message="'Hi ' + name").node("bye", "log", message="'Bye'")
           .node("end", "end").link("start>hello", "hello>bye", "bye>end"))
    result = compare(base().build(), new.build())
    assert [(c.kind, c.area, c.key) for c in result.changes] == [
        ("CHANGED", "ARGUMENT", "name"), ("CHANGED", "NODE", "hello"), ("ADDED", "NODE", "bye"),
        ("REMOVED", "CONNECTION", "hello:next → end"), ("ADDED", "CONNECTION", "bye:next → end"),
        ("ADDED", "CONNECTION", "hello:next → bye")]
    assert [f.field for f in result.changes[1].fields] == ["config.level", "config.message"]
    assert result.from_hash != result.to_hash


def one(type_: str, **config: Any) -> list[str]:
    """The issues of a workflow with one activity."""
    return codes(Wf().credential("erp").node("start", "start").node("a", type_, **config).node("end", "end")
                 .link("start>a", "a>end"))


def test_api_request_settings_are_checked() -> None:
    url = "'https://a.example.com'"
    assert one("httpRequest", method="GET", url=url, credential="erp", expectedStatus="200, 3xx") == []
    assert one("httpRequest", method="GET", url=url, body="{}") == ["invalid-setting"]
    assert one("httpRequest", url=url, body="{}") == ["invalid-setting"]
    for status in ("all", "600", "20", "2xx;", "0xx"):
        assert one("httpRequest", method="GET", url=url, expectedStatus=status) == ["invalid-setting"], status
    assert one("httpRequest", method="GET", url=url, requestTimeoutSeconds=301) == ["out-of-range"]
    assert one("httpRequest", method="GET", url=url, credential="other") == ["unknown-credential"]
    for header in ("Authorization", "cookie", "Proxy-Authorization", "Host", "content-length"):
        assert one("httpRequest", method="GET", url=url, headers=[{"name": header, "value": "'x'"}]) == [
            "header-secret"], header


def test_desktop_and_credential_steps_are_checked() -> None:
    def desktop(*steps: dict[str, str], application: str = "erp") -> list[str]:
        return one("desktopActions", application=application, window="'ERP'", steps=list(steps))

    assert desktop({"action": "click", "selector": "id=a; type=Button"}, {"action": "window", "value": "'x'"}) == []
    assert desktop({"action": "click", "selector": "#a"}) == ["invalid-selector"]
    assert desktop({"action": "goto", "value": "'x'"}) == ["invalid-step"]
    assert desktop({"action": "press"}) == ["required"]
    assert desktop({"action": "screenshot"}, application="C:\\cmd.exe") == ["invalid-name"]

    def browser(*steps: dict[str, str], **config: Any) -> list[str]:
        return one("browserActions", startUrl="'https://a.test'", steps=list(steps), **config)

    secret = {"action": "fillSecret", "selector": "#p", "name": "password"}
    upload = {"action": "upload", "selector": "#f", "value": "'a;b'", "name": "a.csv"}
    assert browser(secret, upload, credential="erp") == []
    assert browser(secret) == ["required"]
    assert browser({**secret, "name": "pin"}, credential="erp") == ["invalid-name"]
    assert browser({**upload, "name": "../a.csv"}) == ["invalid-name"]
