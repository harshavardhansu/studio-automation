"""Converting bots of Automation Anywhere (ADR-0016). Converted bots are run and have to give the results the
original gives according to its documentation; four of the bots were written by others."""

import json
from pathlib import Path
from typing import Any

import pytest

from studio.migration.internal import rules  # noqa: F401  (registers the rules)
from studio.migration.internal.a360 import REMOVED, Bot, UnreadableExport, actions, read_export
from studio.migration.internal.converter import Child, Conversion, Converter
from studio.migration.internal.expressions import Term, Translator, Untranslatable
from studio.migration.internal.inventory import assess_risk, take_inventory
from studio.migration.internal.registry import REGISTRY, assess
from studio.workflow import (
    ACTIVITIES,
    DataType,
    EmptyEnvironment,
    Options,
    Trace,
    WaitRequest,
    WorkflowDefinition,
    read_definition,
    run,
    validate,
)
from tests.aa import act, attempt, b, bot, credential, export, file, loop, n, s, session, v, var, web, when

SAMPLES = Path(__file__).parent / "data" / "automation_anywhere"
ABOUT = {"id": "7", "startedAt": "2026-03-04T15:06:07Z"}


def convert(content: dict[str, Any], **settings: Any) -> Conversion:
    found = read_export("Test bot.json", json.dumps(content).encode()).bots[0]
    return Converter(found, **settings).convert()


def checked(conversion: Conversion) -> WorkflowDefinition:
    """The definition; apart from open points it must be valid."""
    definition = read_definition(conversion.definition)
    problems = [i.message for i in validate(definition, EmptyEnvironment()).errors if i.code != "open-point"]
    assert problems == []
    return definition


def outputs(content: dict[str, Any], inputs: dict[str, Any] | None = None, **settings: Any) -> dict[str, Any]:
    """Runs a converted bot that needs nothing from outside."""
    conversion = convert(content, **settings)
    assert [r.note for r in conversion.report if r.result == "OPEN"] == []
    trace = run(checked(conversion), inputs, EmptyEnvironment(), Options(about=ABOUT))
    assert trace.status == "COMPLETED", trace.error
    assert trace.outputs is not None
    return trace.outputs


def result_of(action: dict[str, Any], *variables: dict[str, Any], type_: str = "STRING", **settings: Any) -> Any:
    """What an action stores in the variable ``r``."""
    return outputs(bot([{**action, "returnTo": v("r")}], var("r", type_, output=True), *variables), **settings)["r"]


# Actions

T = s("  Müller, Ann ")


@pytest.mark.parametrize(
    "action, type_, expected",
    [
        (act("String.assign", sourceString=s("fixed 'text' with \\ and $$5")), "STRING", "fixed 'text' with \\ and $5"),
        (
            act("String.assign", sourceString=s("$name$ has $n.Number:toString$ of $list[1]$ at $d{key}$")),
            "STRING",
            "Ann has 3 of y at value",
        ),
        (act("String.trim", sourceString=T, trimAtBeginning=b(True), trimAtEnd=b(True)), "STRING", "Müller, Ann"),
        (act("String.trim", sourceString=T, trimAtBeginning=b(True), trimAtEnd=b(False)), "STRING", "Müller, Ann "),
        (act("String.uppercase", sourceString=s("$name$ x")), "STRING", "ANN X"),
        (act("String.length", sourceString=s("$name$")), "NUMBER", 3.0),
        (
            act(
                "String.replace",
                sourceString=s("a.b.c"),
                find=s("."),
                replaceWith=s("-"),
                isRegularExpression=s("false"),
                isCaseSensitive=s("false"),
                startIndex=n(1),
                count=n(-1),
            ),
            "STRING",
            "a-b-c",
        ),
        (
            act(
                "String.replace",
                sourceString=s("Tax tAx"),
                find=s("tax"),
                replaceWith=s("$name$"),
                isRegularExpression=s("false"),
                isCaseSensitive=s("false"),
                startIndex=n(1),
                count=n(-1),
            ),
            "STRING",
            "Ann Ann",
        ),
        (
            act(
                "String.replace",
                sourceString=s("Tax tax"),
                find=s("tax"),
                replaceWith=s(""),
                isRegularExpression=s("false"),
                isCaseSensitive=s("true"),
                startIndex=n(1),
                count=n(-1),
            ),
            "STRING",
            "Tax ",
        ),
        (
            act("String.split", sourceString=s("a;b;;c"), delimiter=s(";"), substrings=s("ALL")),
            "LIST",
            ["a", "b", "", "c"],
        ),
        (
            act("String.subString", sourceString=s("A12"), startIndex=n(2), returnBlankIfRangeNotFound=b(False)),
            "STRING",
            "12",
        ),
        (act("String.subString", sourceString=s("ABCDEF"), startIndex=n(2), subStringLength=n("$n$")), "STRING", "BCD"),
        (
            act("String.subString", sourceString=s("A"), startIndex=n(5), returnBlankIfRangeNotFound=b(True)),
            "STRING",
            "",
        ),
        (
            act(
                "String.beforeAfter",
                sourceString=s("Invoice: 77 EUR"),
                getCharacters=s("AFTER"),
                afterString=s("Invoice:"),
                afterOccurrence=n(1),
                noOfCharsToGet=s("ALL"),
                ifNoMatchFound=s("EMPTY"),
                trimSpaces=b(True),
            ),
            "STRING",
            "77 EUR",
        ),
        (
            act(
                "String.beforeAfter",
                sourceString=s("no match"),
                getCharacters=s("BEFORE"),
                beforeString=s("@"),
                noOfCharsToGet=s("ALL"),
                ifNoMatchFound=s("SOURCE"),
            ),
            "STRING",
            "no match",
        ),
        (
            act(
                "String.beforeAfter",
                sourceString=s("[id=42]"),
                getCharacters=s("BEFOREAFTER"),
                afterStringInBeforeAfter=s("id="),
                beforeStringInBeforeAfter=s("]"),
                beforeAfterCondition=s("AND"),
                noOfCharsToGet=s("ALL"),
                ifNoMatchFound=s("EMPTY"),
            ),
            "STRING",
            "42",
        ),
        (act("String.toNumber", sourceString=s(" 12.50 ")), "NUMBER", 12.5),
        (
            act("String.compare", sourceString=s("ANN"), stringToCompare=s("$name$"), matchCase=s("false")),
            "BOOLEAN",
            True,
        ),
        (act("Number.assignToNumber", input=n("($n$ + 1) * 2.5 - $list_size$")), "NUMBER", 8.0),
        (act("Number.toString", input=n("$n$"), numFormatDigits=n(2)), "STRING", "3.00"),
        (act("Number.toString", input=n("1234.5")), "STRING", "1234.5"),
        (act("Boolean.toString", source=v("yes")), "STRING", "true"),
        (act("List.listSize", sourceList=v("list")), "NUMBER", 2.0),
        (act("List.get", sourceList=v("list"), itemPositionNumber=n("$n$ - 2")), "STRING", "y"),
        (act("List.joinList", sourceList=v("list"), delimiter=s("+")), "STRING", "x+y"),
        (act("Dictionary.get", sourceMap=v("d"), key=s("key")), "STRING", "value"),
        (act("Dictionary.size", sourceMap=v("d")), "NUMBER", 1.0),
        (
            act(
                "Datetime.toString",
                source={"type": "VARIABLE", "packageName": "System", "variableName": "Date"},
                selectPattern=s("CUSTOM"),
                patternInput=s("yyyyMMddHHmmss"),
            ),
            "STRING",
            "20260304150607",
        ),
        (
            act(
                "Datetime.toString",
                source=v("when"),
                selectPattern=s("PREBUILT"),
                preBuiltPattern=s("RFC_1123_DATE_TIME"),
            ),
            "STRING",
            "Sat, 28 Feb 2026 00:00:00 GMT",
        ),
        (
            act(
                "Datetime.assign",
                option=s("constant"),
                source=s("05.03.2026"),
                formatType=s("custom"),
                customFormat=s("dd.MM.yyyy"),
            ),
            "DATETIME",
            "2026-03-05T00:00:00Z",
        ),
        (act("Datetime.add", source=v("when"), val=n(1), unit=s("DAYS")), "DATETIME", "2026-03-01T00:00:00Z"),
        (act("Datetime.subtract", source=v("when"), val=n("$n$"), unit=s("HOURS")), "DATETIME", "2026-02-27T21:00:00Z"),
        (
            act(
                "Datetime.differenceBetweenDates",
                source=v("when"),
                target={"type": "DATETIME", "expression": "$System:Date$"},
                unit=s("DAYS"),
            ),
            "NUMBER",
            4.0,
        ),
        (act("Datetime.get", source=v("when"), getOptions=s("MONTH")), "NUMBER", 2.0),
    ],
    ids=lambda x: x.get("commandName") if isinstance(x, dict) else "",
)
def test_actions_give_the_results_of_the_original(action: dict[str, Any], type_: str, expected: Any) -> None:
    assert result_of(
        action, var("name", default=s("Ann")), var("n", "NUMBER", n(3)), var("list_size", "NUMBER", n(2)),
        var("list", "LIST", {"type": "LIST", "list": [s("x"), s("y")]}), var("yes", "BOOLEAN", b(True)),
        var("d", "DICTIONARY", {"type": "DICTIONARY", "dictionary": [{"key": "key", "value": s("value")}]}),
        var("when", "DATETIME", {"type": "DATETIME", "string": "2026-02-28T00:00:00Z"}), type_=type_) == expected


def test_lists_dictionaries_and_tables_are_changed_in_place() -> None:
    rows = {
        "type": "TABLE",
        "table": {
            "schema": [{"name": "Name", "type": "STRING"}, {"name": "Paid", "type": "STRING"}],
            "rows": [{"values": [s(x), s("no")]} for x in ("Ann", "Bob", "Cid")],
        },
    }
    changed = outputs(
        bot(
            [
                act("List.addItem", sourceList=v("l"), listItem=v("x"), itemPosition=s("END")),
                act("List.addItem", sourceList=v("l"), listItem=v("x"), itemPosition=s("END")),
                act("List.listSet", sourceList=v("l"), itemPositionNumber=n(0), replaceWith=v("y")),
                act("List.listRemove", to="gone", sourceList=v("l"), itemPositionNumber=n(1)),
                act("Dictionary.put", sourceMap=v("d"), key=s("a"), varOrManual=s("Variable"), newValue=v("x")),
                act(
                    "Dictionary.put",
                    sourceMap=v("d"),
                    key=s("b"),
                    varOrManual=s("Manual"),
                    subtype=s("String"),
                    stringVal=s("m"),
                ),
                act("Dictionary.remove", sourceMap=v("d"), key=s("a")),
                act(
                    "DataTable.setCellValue",
                    table=v("t"),
                    rowPosition=n(1),
                    columnType=s("colName"),
                    columnName=s("Paid"),
                    value=s("yes"),
                ),
                act("DataTable.deleteRow", table=v("t"), inputPosition=n(0)),
                act("DataTable.insertRow", table=v("t"), positionSelection=s("lastPosition"), rowRecord=v("rec")),
                act("DataTable.getNumberOfRows", to="count", table=v("t"), rowCountSelection=s("totalRowSelection")),
            ],
            var("l", "LIST", output=True),
            var("x", default=s("one")),
            var("y", default=s("two")),
            var("gone", output=True),
            var("d", "DICTIONARY", output=True),
            var("t", "TABLE", rows, output=True),
            var("count", "NUMBER", output=True),
            var("rec", "RECORD", {"type": "RECORD", "record": {"schema": [{"name": "Name"}], "values": [s("Dee")]}}),
        )
    )
    assert changed == {"l": ["two"], "gone": "one", "d": {"b": "m"}, "count": 3.0, "t": [
        {"Name": "Bob", "Paid": "yes"}, {"Name": "Cid", "Paid": "no"}, {"Name": "Dee"}]}


# Control flow

def seen(text: str) -> dict[str, Any]:
    return act("String.assign", to="log", sourceString=s(f"$log${text}"))


LOG, N = var("log", output=True), var("i", "NUMBER")


def test_branches_and_loops_take_the_same_way() -> None:
    def grade(points: float) -> str:
        kind = "Number.numberVariable"
        chain = act("If.if", condition=when(kind, n("$p$"), "GTE", n(90)), inside=[seen("A")], branches=[
            act("If.elseIf", condition=when(kind, n("$p$"), "GTE", n(50)), inside=[seen("B")]),
            act("If.else", inside=[seen("C")])])
        result: str = outputs(bot([chain, seen(".")], LOG, var("p", "NUMBER", input=True)), {"p": points})["log"]
        return result

    assert [grade(p) for p in (95.0, 90.0, 50.0, 49.0)] == ["A.", "A.", "B.", "C."]
    odd = when("Number.numberVariable", n("$i$"), "EQ", n(2))
    late = when("Number.numberVariable", n("$i$"), "GT", n(4))
    counted = outputs(bot([
        loop("Loop.loop.iterators.times", [
            act("If.if", condition=odd, inside=[act("Loop.loop.commands.continue")]),
            act("If.if", condition=late, inside=[act("Loop.loop.commands.break"), seen("never")]),
            seen("$i.Number:toString$,")], to="i", times=n(9)),
        seen("after $i.Number:toString$")], LOG, N))
    assert counted["log"] == "1,3,4,after 5"  # the variable keeps the last value, as in the original


@pytest.mark.parametrize("operator, value, options, expected", [
    ("EQ", "ANN lee", {"matchCase": b(False)}, True), ("EQ", "ANN lee", {"matchCase": b(True)}, False),
    ("NEQ", "Bob", {}, True), ("INCLUDE", "nn", {"matchCase": b(True)}, True), ("NOTINCLUDE", "nn", {}, False),
    ("EQ", "Ann Lee", {"matchCase": b(True), "isIgnoreCarriage": b(True)}, True)])
def test_text_conditions(operator: str, value: str, options: dict[str, Any], expected: bool) -> None:
    content = bot([act("If.if", condition=when("String.stringVariable", s("$name$"), operator, s(value), **options),
                       inside=[seen("yes")])], LOG, var("name", default=s("Ann Lee")))
    assert outputs(content)["log"] == ("yes" if expected else "")


def test_while_loops_check_before_or_after_the_round() -> None:
    def repeated(start: int, at_end: bool) -> str:
        condition = when("Number.numberVariable", n("$i$"), "LT", n(3))
        body = [seen("x"), act("Number.increment", to="i", source=n("$i$"), by=n(1))]
        content = bot([act("Loop.loop.commands.start", inside=body, loopType=s("WHILE"), condition=condition,
                           checkConditionAtEnd=b(at_end))], LOG, var("i", "NUMBER", n(start)))
        result: str = outputs(content)["log"]
        return result

    assert [repeated(0, False), repeated(5, False), repeated(0, True), repeated(5, True)] == ["xxx", "", "xxx", "x"]


def test_errors_are_caught_and_finally_runs() -> None:
    fails = act("ErrorHandler.throw", message=s("bad $log$"), exceptionType={"type": "EXCEPTION"})
    content = bot([attempt([seen("a"), fails, seen("never")], [seen("b[$m$]")], "m", [seen("c")]), seen("d")], LOG,
                  var("m"))
    assert outputs(content)["log"] == "ab[bad a]cd"
    conversion = convert(content)
    assert next(r for r in conversion.report if r.feature == "ErrorHandler.finally").result == "CONVERTED"
    never = next(r for r in conversion.report if r.line == 4)
    assert (never.result, never.note) == ("LEFT_OUT", "Never reached: the path ends before.")
    # The original goes on inside the block after an error; that has to be rebuilt.
    goes_on = bot([attempt([fails, seen("goes on")], [seen("b")], continueOnError=b(True))], LOG)
    assert [r.feature for r in convert(goes_on).report if r.result == "OPEN"] == ["ErrorHandler.catch"]


def test_a_bot_that_stops_returns_what_it_has() -> None:
    stop = act("If.if", condition=when("Boolean.booleanVariable", {"type": "BOOLEAN", "expression": "$done$"}, "EQ",
                                       b(True)), inside=[act("TaskBot.stopTask")])
    content = bot([seen("a"), stop, seen("b")], LOG, var("done", "BOOLEAN", input=True))
    assert [outputs(content, {"done": d})["log"] for d in (True, False)] == ["a", "ab"]


def test_inputs_that_the_bot_changes_and_names_the_platform_does_not_allow() -> None:
    content = bot([act("Number.increment", to="in", source=n("$in$"), by=n(1)),
                   act("String.assign", to="2nd result", sourceString=s("$in.Number:toString$ $first-name$"))],
                  var("in", "NUMBER", n(4), input=True, output=True), var("2nd result", output=True),
                  var("first-name", default=s("Ann"), input=True))
    conversion = convert(content)
    assert conversion.inputs == {"in": ("in_2", DataType.NUMBER), "first-name": ("first_name", DataType.STRING)}
    assert outputs(content) == {"inOut": 5.0, "_2nd_result": "5 Ann"}
    assert outputs(content, {"in_2": 9.0, "first_name": "Bob"})["_2nd_result"] == "10 Bob"


# What a worker does

class Worker:
    """Answers worker tasks and records them."""

    def __init__(self, *answers: Any) -> None:
        self.answers, self.tasks = list(answers), []  # type: ignore[var-annotated]

    def wait(self, request: WaitRequest) -> dict[str, Any] | None:
        if request.kind != "WORKER":
            return {}
        task = request.details["task"]
        self.tasks.append(task)
        answer = self.answers.pop(0) if self.answers else {}
        if isinstance(answer, str):
            return {"status": "FAILED", "error": {"code": "NotFound", "message": answer}, "workerName": "w"}
        return {"status": "SUCCEEDED", "outputs": answer, "workerName": "w"}

    def release(self, key: str) -> None:
        pass


class Connected(EmptyEnvironment):
    """Every connection and credential exists."""

    def connection(self, name: str, environment_id: Any) -> dict[str, Any]:
        return {"id": "00000000-0000-0000-0000-000000000001", "name": name, "connector": name.partition("_")[0],
                "version": 1, "config": {}, "pool": None, "operationsPerMinute": None, "credential": None}

    def credential(self, name: str, environment_id: Any) -> dict[str, Any]:
        return {"id": "c", "name": name, "type": "BASIC", "headerName": None, "allowedHosts": ["*.test"]}


def work(content: dict[str, Any], worker: Worker, inputs: dict[str, Any] | None = None, **settings: Any) -> Trace:
    names = {"files": "files", "mail:smtp.test": "email", "database:db.test/shop": "sql"}
    conversion = convert(content, **{"mappings": names, **settings})
    assert [r.note for r in conversion.report if r.result == "OPEN"] == []
    return run(checked(conversion), inputs, Connected(), Options(host=worker, about=ABOUT))


def test_excel_is_read_once_and_cells_are_looked_up() -> None:
    content = bot(
        [
            act(
                "Excel_MS.OpenSpreadsheet",
                to={"type": "SESSION", "sessionName": s("A")},
                filePath=file("/C:/in/$f$.xlsx"),
                containsHeader=b(True),
                isSpecificSheet=b(True),
                sheetName=s("Orders"),
                isSecure=b(False),
            ),
            act(
                "Excel_MS.GetSingleCell",
                to="cell",
                activeCell=s("false"),
                cell=s("B$row.Number:toString$"),
                readOption=s("READ_CELL_TEXT"),
                session=session("A"),
            ),
            loop(
                "Excel_MS.loop.iterators.excel",
                [seen("$rec{Name}$=$rec[1]$;")],
                to="rec",
                loopSelection=s("ALL_ROWS"),
                session=session("A"),
            ),
            act(
                "Excel_MS.SetCell",
                cellOption=s("SPECIFIC_CELL"),
                cell=s("C2"),
                value=s("$cell$!"),
                session=session("A"),
            ),
            act("Excel_MS.GetSingleCell", to="again", activeCell=s("false"), cell=s("C2"), session=session("A")),
            act("Excel_MS.CloseSpreadsheet", isSave=b(True), session=session("A")),
        ],
        LOG,
        var("f", default=s("may")),
        var("row", "NUMBER", n(2)),
        var("cell", output=True),
        var("again", output=True),
        var("rec", "RECORD"),
    )
    worker = Worker({"cells": {"B2": "7.50"}, "rows": [{"Name": "x", "Sum": 1.0}, {"Name": "y", "Sum": 2.5}]}, {})
    trace = work(content, worker)
    assert trace.outputs == {"log": "x=1;y=2.5;", "cell": "7.50", "again": "7.50!"}, trace.error
    assert [(t["operation"], t["inputs"]) for t in worker.tasks] == [
        ("readSheet", {"path": "C:/in/may.xlsx", "header": True, "cells": True, "sheet": "Orders"}),
        ("writeCells", {"path": "C:/in/may.xlsx", "cells": {"C2": "7.50!"}, "sheet": "Orders"})]


def test_a_bot_that_works_in_the_browser_stays_in_one_window() -> None:
    window = {"type": "WINDOW", "expression": "$Browser1$"}
    content = bot([
        act("Browser.openbrowser", openOption=s("NEW_WIN"), browser=s("CHROME"), url=s("shop.test/login")),
        act("Recorder.capture", uiObject=web("#user"), textboxAction=s("SETTEXT"), typeOfInput=s("VALUE"),
            value=s("$name$")),
        act("Recorder.capture", uiObject=web("#pass", "PASSWORD_TEXT"), passwordtextAction=s("SETTEXT"),
            value=credential("Shop", "Login", "Password")),
        act("Recorder.capture", uiObject=web("#go", "BUTTON"), buttonAction=s("LEFTCLICK")),
        act("Recorder.capture", to="total", uiObject=web("#total", "LABEL"), labelAction=s("GETPROPERTY"),
            value=s("HTML InnerText")),
        act("Recorder.capture", to="cell", uiObject=web("table", "TABLE"), tableAction=s("GETCELLBYINDEX"),
            row=s("$row.Number:toString$"), column=s("3")),
        act("Keystrokes.Keystrokes", windowValue=window, typeOfInputStringToType=s("VALUE"),
            stringToType=s("$total$[TAB]ok[ENTER][CTRL DOWN]a[CTRL UP]")),
        act("Browser.close", whatToClose=s("Tab"), tabValue=window)],
        var("Browser1", "WINDOW"), var("name", default=s("ann")), var("total", output=True), var("cell", output=True),
        var("row", "NUMBER", n(2)))
    worker = Worker({"extracted": {"r_total": "12"}}, {"extracted": {"r_cell": "c"}}, {})
    trace = work(content, worker)
    assert trace.outputs == {"total": "12", "cell": "c"}, trace.error
    assert {t["session"] for t in worker.tasks} == {"browser"}
    assert [t["startUrl"] for t in worker.tasks] == ["https://shop.test/login", "", ""]
    assert worker.tasks[0]["credential"]["name"] == "login" and worker.tasks[0]["steps"] == [
        {"action": "fill", "selector": "#user", "value": "ann"},
        {"action": "fillSecret", "selector": "#pass", "name": "password"}, {"action": "click", "selector": "#go"},
        {"action": "extractText", "selector": "#total", "name": "r_total"}]
    assert worker.tasks[1]["steps"][0]["selector"] == "table >> xpath=(.//tr)[2]/*[3]"
    assert worker.tasks[2]["steps"] == [
        {"action": "type", "value": "12"}, {"action": "press", "selector": ":focus", "value": "Tab"},
        {"action": "type", "value": "ok"}, {"action": "press", "selector": ":focus", "value": "Enter"},
        {"action": "press", "selector": ":focus", "value": "Control+a"}, {"action": "close"}]


def test_values_never_become_part_of_an_sql_statement() -> None:
    query = "UPDATE t SET note = 'by $name$, it''s ok', n = $row$ WHERE id = '$name$' AND x = ':no'"
    content = bot([
        act("Database.connect", to={"type": "SESSION", "sessionName": s("D")}, connectionMode=s("USER"),
            databaseProvider=s("Postgre"), server=s("db.test"), database=s("shop"),
            auth=credential("DB", "Shop", "Password")),
        act("Database.insertUpdateDelete", query=s(query), session=session("D")),
        act("Database.exportToDataTable", to="rows", query=s("SELECT * FROM t WHERE n > $row$"), session=session("D")),
        act("Database.disconnect", session=session("D"))],
        var("name", default=s("x'; DROP TABLE t; --")), var("row", "NUMBER", n(3)), var("rows", "TABLE", output=True))
    worker = Worker({}, {"rows": [{"id": 1}]})
    assert work(content, worker).outputs == {"rows": [{"id": 1}]}
    first, second = (t["inputs"] for t in worker.tasks)
    assert first["statement"] == "UPDATE t SET note = :p1, n = :p3 WHERE id = :p2 AND x = ':no'"
    assert first["parameters"] == {"p1": "by x'; DROP TABLE t; --, it's ok", "p3": 3.0, "p2": "x'; DROP TABLE t; --"}
    assert second["statement"] == "SELECT * FROM t WHERE n > :p1"
    for dangerous in ("SELECT * FROM $name$", "$name$", "SELECT * FROM a_$name$"):
        found = convert(bot([act("Database.connect", databaseProvider=s("Postgre"), server=s("db.test")),
                             act("Database.sqlQuery", query=s(dangerous))], var("name")))
        assert [r.result for r in found.report] == ["LEFT_OUT", "OPEN"], dangerous


def test_mail_web_services_and_files() -> None:
    answer = json.dumps({"items": [{"name": "From", "value": "ann"}, {"name": "To", "value": "bob"}], "a": {"b": [5]}})
    header = {"type": "DICTIONARY", "dictionary": [{"key": "name", "value": s("Authorization")},
                                                  {"key": "value", "value": s("Bearer $token$")}]}
    other = {
        "type": "DICTIONARY",
        "dictionary": [
            {"key": "enabled", "value": b(True)},
            {"key": "name", "value": s("X-A")},
            {"key": "value", "value": s("$to$")},
        ],
    }
    content = bot([
        act("Rest.restPost", to={"type": "DICTIONARY", "dictionary": [{"key": "Body", "value": v("body")}]},
            uriOption=s("text"), uri=s("https://api.test/x?q=$to$"), authenticationMode=s("NoAuthentication"),
            customHeaders={"type": "LIST", "list": [header, other]}, headerContentType=s("application/json"),
            jsonPostParameters=s('{"to": "$to$"}'), timeOut=n(45000)),
        act("Json.StartSession", inputType=s("text"), data=s("$body$")),
        act("Json.GetNodeValue", to="from", nodePath=s('$.items[?(@.name=="From")].value'), session=session()),
        act("Json.GetNodeValue", to="five", nodePath=s("a.b[$zero$]"), session=session()),
        act("Json.EndSession", session=session()),
        act("Email.sendMail", toAddress=s("$to$; c@x.test"), cc=s(""), subject=s("Hi $from$"), message=s("<b>Hi</b>"),
            bodyFormat=s("HTML"), serverType=s("EMAIL_SERVER"), emailServerHost=s("smtp.test"),
            attachmentsFilePath=file("/C:/out/r.pdf")),
        act("File.deleteFiles", filePath=file("/C:/out/r.pdf"), isSize=b(False), isDate=b(False))],
        var("to", default=s("a@x.test")), var("token"), var("body"), var("from", output=True), var("five", output=True),
        var("zero", "NUMBER"))
    worker = Worker(
        {"status": 200, "headers": {}, "body": json.loads(answer)}, {"name": "r.pdf", "content": "AA=="}, {}, {}
    )
    trace = work(content, worker)
    assert trace.outputs == {"from": "ann", "five": "5"}, trace.error
    request, read, mail, delete = worker.tasks
    assert request["body"] == {"to": "a@x.test"} and request["headers"] == {"X-A": "a@x.test"}
    assert (request["credential"]["name"], request["timeoutSeconds"]) == ("api_test_login", 45)
    assert read["inputs"] == {"path": "C:/out/r.pdf", "asText": False} and delete["operation"] == "deleteFile"
    assert mail["inputs"] == {
        "to": ["a@x.test", "c@x.test"], "subject": "Hi ann", "html": "<b>Hi</b>", "text": " Hi ",
        "attachments": [{"name": "r.pdf", "content": "AA==", "isBase64": True}]}


def test_called_bots_need_a_published_version() -> None:
    call = act("TaskBot.runTask", to={"type": "DICTIONARY", "dictionary": [{"key": "sum", "value": v("total")}]},
               taskbot={"type": "TASKBOT", "taskbotFile": {"type": "FILE", "string": "repository:///Bots/My%20Sum"},
                        "taskbotInput": {"type": "DICTIONARY", "dictionary": [{"key": "a-b", "value": s("$x$")}]}},
               repeatOption=s("DO_NOT_REPEAT"), continueOnError=b(True))
    content = bot([call], var("x", default=s("4")), var("total", "NUMBER", output=True))
    missing = convert(content)
    assert missing.report[0].result == "OPEN" and "not part of this migration project" in missing.report[0].note
    assert [(x.kind, x.key) for x in missing.needs] == [("BOT", "bot:Bots/My Sum")]
    child = Child("00000000-0000-0000-0000-0000000000aa", 3, {"a-b": ("a_b", DataType.NUMBER)},
                  {"sum": ("sum", DataType.NUMBER)})
    unpublished = convert(
        content, children={"Bots/My Sum": Child(child.automation_id, None, child.inputs, child.outputs)}
    )
    assert "not published here yet" in unpublished.report[0].note
    definition = read_definition(convert(content, children={"Bots/My Sum": child}).definition)
    node = next(x for x in definition.nodes if x.type == "invokeWorkflow")
    assert node.config == {"automationId": child.automation_id, "version": 3, "inputs": {"a_b": "double(x)"},
                           "outputs": {"My_Sum_sum": "sum"}}


# Nothing is lost silently

def test_every_line_has_a_result_and_open_points_say_what_to_do() -> None:
    content = bot([
        act("Python.python.commands.executeFunction", to="x", functionName=s("magic"), argument=v("x")),
        act("Acme Tools.doIt", what=s("secret sauce")),
        act("String.assign", to="x", sourceString=s("a"), disabled=True),
        act("Comment.Comment", comment=s("Why we do this")),
        act("Step.step", inside=[act("String.assign", to="x", sourceString=s("$System:AAInstallationPath$"))],
            title=s("Prepare")),
        act("If.if", condition=when("Window.windowExists", s("a"), "EQ", s("b")), inside=[seen("inside")]),
        loop("Email.loop.iterators.email", [seen("mail")], folder=s("Inbox")),
        act("Folder.zipFiles", sourcePath=s("C:/x"))], var("x"), LOG)
    conversion = convert(content)
    assert [(r.line, r.result) for r in conversion.report] == [
        (1, "OPEN"), (2, "OPEN"), (3, "LEFT_OUT"), (4, "LEFT_OUT"), (5, "LEFT_OUT"), (6, "OPEN"), (7, "OPEN"),
        (8, "CONVERTED"), (9, "OPEN"), (10, "CONVERTED"), (11, "OPEN")]
    assert conversion.report[3].note == "Why we do this" and "company's own" in conversion.report[1].note
    definition = checked(conversion)
    points = {x.id: x for x in definition.nodes if x.type == "openPoint"}
    assert len(points) == 6 and all(p.text("note") for p in points.values())
    assert "functionName = magic" in points["line1"].text("original")
    assert conversion.report[5].node_id == "line6" and points["line6"].label == "String: assign (Prepare)"
    # Actions inside a frame that has to be rebuilt are converted all the same.
    assert sum(x.type == "assign" for x in definition.nodes) == 2
    assert not validate(definition, EmptyEnvironment()).valid


def test_the_registry_and_the_rules_agree() -> None:
    known = {e for e in REGISTRY if not e.endswith("*") and ":" not in e.partition(".")[0]}
    parts = {"If.else", "If.elseIf", "ErrorHandler.catch", "ErrorHandler.finally"}
    assert set(Converter.handlers) <= known
    for feature in known - parts:
        builds = REGISTRY[feature].compatibility in ("DIRECTLY_SUPPORTED", "CONVERTIBLE")
        assert not builds or feature in Converter.handlers, f"{feature} is said to be converted, but has no rule"
    assert assess("Python.anything").compatibility == "NOT_SUPPORTED"
    assert assess("Unknown.thing").compatibility == "REQUIRES_MANUAL_REVIEW"
    assert assess("condition:Window.windowExists").compatibility == "REQUIRES_RECONSTRUCTION"
    labels = {a.label for a in ACTIVITIES.values()}
    assert {"Assign", "If / else", "Try / catch", "Throw", "Delay", "Log", "End"} <= labels


@pytest.mark.parametrize("text, expected", [
    ("costs $5", "'costs $5'"), ("$$name$$", "'$name$'"), ("$unknown", "'$unknown'"), ("a\nb", "'a\\nb'"),
    ("$n$$n$", "text(n) + text(n)"), ("$l[$n$]$", "text(l[int(n)])"), ("$d{$x$}$", "text(d[x])")])
def test_dollar_signs(text: str, expected: str) -> None:
    translator = Translator({"n": Term("n", "NUMBER"), "l": Term("l", "LIST"), "d": Term("d", "OBJECT"),
                             "x": Term("x", "STRING")}, "Bot")
    assert translator.text({"type": "STRING", "expression": text}) == expected


def test_unknown_variables_are_never_guessed() -> None:
    translator = Translator({"n": Term("n", "NUMBER")}, "Bot")
    for value in ("$other$", "$GlobalSetting$", "$System:Username$", "$n.Number:magic$"):
        with pytest.raises(Untranslatable):
            translator.text({"type": "STRING", "expression": value})
    for calculation in ("$n$ ^ 2", "$n$ % 2", "abc"):
        with pytest.raises(Untranslatable):
            translator.number({"type": "NUMBER", "expression": calculation})


# Reading exports

def test_secrets_in_plain_text_are_never_kept() -> None:
    hidden = ["S3cr3t-pw!", "topsecretvalue", "abcdefghijklmnop1234", "hunter2hunter2", "K9x7-embedded", "p4ss-typed"]
    header = {
        "type": "DICTIONARY",
        "dictionary": [{"key": "name", "value": s("X-Api-Key")}, {"key": "value", "value": s(hidden[1])}],
    }
    inner = bot([act("String.assign", to="a", sourceString=s("x"))], var("ApiKey", default=s(hidden[4])))
    content = bot(
        [
            act(
                "Rest.restGet",
                uri=s(f"https://u:{hidden[3]}@api.test/?api_key={hidden[1]}&q=$q$"),
                customHeaders={"type": "LIST", "list": [header]},
                basicPassword=s(hidden[0]),
            ),
            act("String.assign", to="q", sourceString=s(f"Server=x;Password={hidden[0]};")),
            act("String.assign", to="q", sourceString=s(f"Bearer {hidden[2]}")),
            act(
                "Recorder.capture",
                uiObject=web("#p", "PASSWORD_TEXT"),
                passwordtextAction=s("SETTEXT"),
                value=s(hidden[5]),
            ),
            act("ApiTask.runApiTask", apitask={"type": "AUTOMATION", "automation": inner}),
            act("Rest.restGet", uri=s("https://api.test/?token=$token$"), basicPassword=s("$pw$")),
        ],
        var("DbPassword", default=s(hidden[0])),
        var("q"),
        var("token"),
        var("pw", default=s("")),
        var("Browser1", "WINDOW"),
    )
    found = read_export("b.json", json.dumps(content).encode()).bots[0]
    everything = json.dumps(found.content) + json.dumps(convert(content).definition)
    assert not [h for h in hidden if h in everything]
    assert "$token$" in everything and REMOVED in everything
    places = "\n".join(found.secrets)
    for place in (
        "variable 'DbPassword'",
        "line 1 (Rest: restGet), setting 'basicPassword'",
        "'X-Api-Key'",
        "line 2 (String: assign)",
        "line 4 (Recorder: capture)",
        "embedded task: default value of variable 'ApiKey'",
    ):
        assert place in places, places
    first = checked(convert(content)).nodes[1]
    assert first.type == "openPoint" and "DbPassword" in first.text("note")


def test_an_export_is_read_with_its_dependencies() -> None:
    main, sub = "Automation Anywhere/Bots/Finance/Main bot", "Automation Anywhere/Bots/Finance/Sub"
    data = export({main: bot([seen("x")], LOG), sub: bot([], LOG)},
                  {"Automation Anywhere/Bots/Finance/Form": ("application/vnd.aa.form", b"{}")}, {main: [sub]},
                  missing=("Automation Anywhere/Bots/Gone",))
    found = read_export("export.zip", data)
    assert [(x.path, x.name, x.declared) for x in found.bots] == [(main, "Main bot", [sub]), (sub, "Sub", [])]
    assert found.packages == [{"name": "String", "version": "1.0.0"}]
    assert found.other_files == [{"path": "Automation Anywhere/Bots/Finance/Form", "type": "application/vnd.aa.form"}]
    assert found.problems == ["'Automation Anywhere/Bots/Gone' is listed in the export but missing."]


@pytest.mark.parametrize(
    "name, data, message",
    [
        ("old.atmx", b"x", "Enterprise 10 or 11"),
        ("x.json", b"{}", "neither an export"),
        ("x.json", b"[" * 100_000, "neither"),
        ("x.zip", b"PK\x03\x04 broken", "neither"),
        ("deep.json", json.dumps(bot([])).encode()[:-1], "neither"),
    ],
)
def test_unusable_files_are_explained(name: str, data: bytes, message: str) -> None:
    with pytest.raises(UnreadableExport, match=message):
        read_export(name, data)


def test_hostile_archives_are_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    data = export({"Automation Anywhere/Bots/A": bot([seen("x" * 5000)], LOG)})
    monkeypatch.setattr("studio.migration.internal.a360.MAX_BOT", 2000)
    with pytest.raises(UnreadableExport, match="too large when unpacked"):
        read_export("x.zip", data)
    nested: dict[str, Any] = seen("x")
    for _ in range(200):
        nested = act("Step.step", inside=[nested])
    monkeypatch.undo()
    with pytest.raises(UnreadableExport, match="deeply nested"):
        read_export("x.json", json.dumps(bot([nested], LOG)).encode())


# Bots that others wrote

def sample(name: str) -> Bot:
    return read_export(name, (SAMPLES / name).read_bytes()).bots[0]


@pytest.mark.parametrize("name, lines, opened", [
    ("RPAChallenge_Recorder.json", 56, ["System.systemInformation"]), ("DateResolver.json", 13, []),
    ("ExcelDownloadLoop_macOS.json", 34, ["SystemVariablesPackage.GetSystemVariables"]),
    ("FetchEmails.json", 97, ["PythonAPITask.pythonapitask.commands.openScript",
                              "PythonAPITask.pythonapitask.commands.executeFunction",
                              "PythonAPITask.pythonapitask.commands.closeScript"])])
def test_published_bots_are_converted_except_for_known_points(name: str, lines: int, opened: list[str]) -> None:
    found = sample(name)
    conversion = Converter(found).convert()
    checked(conversion)
    assert len(conversion.report) == lines == take_inventory(found).lines
    assert sorted({r.feature for r in conversion.report if r.result == "OPEN"}) == sorted(set(opened))


@pytest.mark.parametrize("given, expected", [
    ("2026-02-03", "Tue, 3 Feb 2026 00:00:00 GMT"), ("20260203", "Tue, 3 Feb 2026 00:00:00 GMT")])
def test_the_date_bot_understands_the_same_formats(given: str, expected: str) -> None:
    trace = run(checked(Converter(sample("DateResolver.json")).convert()), {"sDate": given}, EmptyEnvironment())
    assert trace.outputs == {"sResolvedDate": expected}, trace.error


@pytest.mark.parametrize("zone, expected", [
    ("Asia/Kolkata", "Tue, 3 Feb 2026 00:00:00 +0530"), ("Europe/London", "Tue, 3 Feb 2026 00:00:00 GMT")])
def test_dates_follow_the_time_zone_of_the_bots_machine(zone: str, expected: str) -> None:
    trace = run(checked(Converter(sample("DateResolver.json"), zone=zone).convert()), {"sDate": "2026-02-03"},
                EmptyEnvironment())
    assert trace.outputs == {"sResolvedDate": expected}


def test_the_excel_bot_counts_and_adds_up_every_row() -> None:
    conversion = Converter(sample("ExcelDownloadLoop_macOS.json"), mappings={"files": "files"}).convert()
    point = next(x for x in conversion.definition["nodes"] if x["type"] == "openPoint")
    point |= {"type": "assign", "config": {"assignments": [{"variable": "sDownloadsDir", "value": "'in'"}]}}
    rows = [
        {"Postcode": 2121.0, "Sales_Rep_Name": f"Rep {i}", "Year": 2011.0, "Value": 100.25 * i} for i in range(1, 8)
    ]
    worker = Worker({}, {"rows": rows, "cells": {}})
    trace = run(checked(conversion), None, Connected(), Options(host=worker))
    assert trace.outputs and (trace.outputs["bSuccess"], trace.outputs["nRowCount"]) == (True, 7.0), trace.error
    assert trace.outputs["sTotalValue"] == "2807.00"
    assert trace.outputs["sMessage"].startswith(
        "Rows read: 7\nTotal of Value column: 2807.00\n\nFirst 5 rows:\n#1  Rep 1 "
    )
    assert "#5  Rep 5  postcode 2121  2011  value 501.25\n" in trace.outputs["sMessage"]
    assert "#6" not in trace.outputs["sMessage"]
    failed = run(checked(conversion), None, Connected(), Options(host=Worker("no such file")))
    assert failed.outputs and failed.outputs["bSuccess"] is False and "see this run's activity log" in \
        failed.outputs["sErrorMessage"]


def test_the_form_bot_enters_every_row() -> None:
    conversion = Converter(sample("RPAChallenge_Recorder.json"), mappings={"files": "files"}).convert()
    point = next(x for x in conversion.definition["nodes"] if x["type"] == "openPoint")
    point |= {"type": "assign", "config": {"assignments": [{"variable": "sUserProfile", "value": "'C:/Users/x'"}]}}
    cells = {f"{column}{row}": f"{column}-{row}" for row in range(1, 12) for column in "ABCDEFG"}
    done = {"extracted": {"r_sResultMessage": "Your success rate is 100%"}}
    worker = Worker({}, {}, {}, {"cells": cells, "rows": []}, *[{}] * 10, done)
    trace = run(checked(conversion), None, Connected(), Options(host=worker))
    assert trace.outputs == {"bSuccess": True, "sErrorMessage": "", "sResultMessage": "Your success rate is 100%"}
    assert worker.tasks[1]["inputs"]["path"] == "C:/Users/x\\Downloads\\rpachallenge.xlsx"
    rounds = [[x["value"] for x in t["steps"] if x["action"] == "type"] for t in worker.tasks[4:14]]
    assert rounds == [[f"{column}-{row}" for column in "ABCDEFG"] for row in range(2, 12)]


# Inventory and risk

def test_the_inventory_names_everything_a_bot_depends_on() -> None:
    call = act("TaskBot.runTask", taskbot={"type": "TASKBOT", "taskbotFile": {
        "type": "FILE", "string": "repository:///Bots/Other%20bot"}})
    content = bot([
        act("Browser.openbrowser", url=s("https://portal.test/$x$")), call, act("DLL.Open", name=s("x.dll")),
        act("Database.connect", server=s("db.test"), database=s("erp"), auth=credential("L", "ERP", "Password")),
        act("File.deleteFiles", filePath=file("/C:/tmp/a.txt")),
        act("Application.runApp", filePath=file("/C:/apps/erp.exe"))],
        var("x", input=True), var("w", "WINDOW", {"type": "WINDOW", "window": {"name": "ERP client"}}),
        var("c", "CREDENTIAL", credential("L", "ERP", "Username")),
        triggers=[{"packageName": "Email", "triggerName": "New mail"}])
    found = Bot("Bots/Main", content, "0" * 64, ["Bots/Declared"])
    taken = take_inventory(found)
    assert taken.called_bots == ["Bots/Declared", "Bots/Other bot"] and taken.triggers == ["Email: New mail"]
    assert taken.applications == ["C:/apps/erp.exe", "ERP client"] or set(taken.applications) == {
        "/C:/apps/erp.exe", "ERP client"}
    assert (taken.servers, taken.databases, taken.code) == (["portal.test"], ["db.test/erp"], ["line 3: DLL: open"])
    assert [(c.locker, c.name, c.attributes) for c in taken.credentials] == [("L", "ERP", ["Password", "Username"])]
    risk = assess_risk(taken, Converter(found).convert().report, ["Bots/Other bot"])
    assert risk.level == "HIGH"
    text = "; ".join(risk.reasons)
    for part in ("no counterpart for: DLL: open", "program code", "Other bot", "no error handling", "trigger"):
        assert part in text
    simple = Bot("x", bot([seen("x")], LOG), "0" * 64)
    assert assess_risk(take_inventory(simple), Converter(simple).convert().report, []).level == "LOW"
    assert len(actions(content)) == 6
