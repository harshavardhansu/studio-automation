"""The rules that rebuild the single actions of a bot. A rule first works out everything it needs and then
adds activities. ``Untranslatable`` turns the action into an open point with that reason."""

import math
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote, urlsplit

import re2

from studio.migration.internal.a360 import REMOVED, Action, literal
from studio.migration.internal.builder import Item, goes_on
from studio.migration.internal.converter import Book, Converter, Handler, literal_or_expression, title
from studio.migration.internal.expressions import (
    ENTRY,
    INDEX,
    Kind,
    Term,
    Untranslatable,
    _parse,
    member,
    quote,
    whole,
)
from studio.workflow import DataType
from studio.workflow.cel.library import date_parts
from studio.workflow.cel.values import EvaluationError

FILES, FILES_PURPOSE = "files", "Files and Excel: a folder on the worker's machine"
_KEYS = {
    "ENTER": "Enter",
    "RETURN": "Enter",
    "TAB": "Tab",
    "ESC": "Escape",
    "ESCAPE": "Escape",
    "BACKSPACE": "Backspace",
    "DELETE": "Delete",
    "DEL": "Delete",
    "INSERT": "Insert",
    "HOME": "Home",
    "END": "End",
    "PAGE UP": "PageUp",
    "PAGE DOWN": "PageDown",
    "UP ARROW": "ArrowUp",
    "DOWN ARROW": "ArrowDown",
    "LEFT ARROW": "ArrowLeft",
    "RIGHT ARROW": "ArrowRight",
    **{f"F{i}": f"F{i}" for i in range(1, 13)},
}
_MODIFIERS = {"CTRL": "Control", "CONTROL": "Control", "ALT": "Alt", "SHIFT": "Shift"}
_KEY = re.compile(r"\[([A-Z0-9 ]+)\]")


def rule(*features: str) -> Callable[[Handler], Handler]:
    def register(handler: Handler) -> Handler:
        for feature in features:
            assert feature not in Converter.handlers, feature
            Converter.handlers[feature] = handler
        return handler
    return register


def text(c: Converter, a: Action, name: str) -> str:
    return c.translate.text(a.value(name))


def number(c: Converter, a: Action, name: str) -> str:
    return c.translate.number(a.value(name))


def index(c: Converter, a: Action, name: str) -> str:
    return whole(number(c, a, name))


def changed_variable(c: Converter, a: Action, name: str) -> tuple[str, str]:
    """The variable an action works on: its name in the bot, and here."""
    found = str(a.value(name).get("variableName") or "")
    if found not in c.translate.variables:
        raise Untranslatable(f"the setting '{name}' names no variable of the bot")
    return found, c.translate.variables[found].source


# Text, numbers, booleans


@rule("String.assign")
def _(c: Converter, a: Action) -> None:
    c.result(a, c.translate.any(a.value("sourceString")))


@rule("Number.assignToNumber")
def _number_assign(c: Converter, a: Action) -> None:
    c.result(a, Term(number(c, a, "input"), "NUMBER"))


@rule("Number.increment", "Number.decrement")
def _number_change(c: Converter, a: Action) -> None:
    sign = "+" if a.command == "increment" else "-"
    c.result(a, Term(f"{number(c, a, 'source')} {sign} {number(c, a, 'by')}", "NUMBER"))


@rule("Number.toString")
def _number_text(c: Converter, a: Action) -> None:
    digits = a.text("numFormatDigits")
    source = number(c, a, "input")
    c.result(a, Term(f"formatNumber({source}, {int(float(digits))})" if digits else f"text({source})", "STRING"))


@rule("Boolean.assign")
def _boolean_assign(c: Converter, a: Action) -> None:
    source = a.value("boolVar") if a.text("source") == "variable" else a.value("userDefined")
    c.result(a, Term(c.translate.boolean(source), "BOOLEAN"))


@rule("Boolean.toString")
def _boolean_text(c: Converter, a: Action) -> None:
    c.result(a, Term(f"text({c.translate.boolean(a.value('source'))})", "STRING"))


@rule("String.toNumber")
def _to_number(c: Converter, a: Action) -> None:
    c.result(a, Term(f"double({member(text(c, a, 'sourceString'))}.trim())", "NUMBER"))


@rule("String.toBoolean")
def _to_boolean(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{member(text(c, a, 'sourceString'))}.lower() == 'true'", "BOOLEAN"))


@rule("String.length")
def _length(c: Converter, a: Action) -> None:
    c.result(a, Term(f"double(size({text(c, a, 'sourceString')}))", "NUMBER"))


@rule("String.lowercase", "String.uppercase")
def _case(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{member(text(c, a, 'sourceString'))}.{a.command.removesuffix('case')}()", "STRING"))


@rule("String.trim")
def _trim(c: Converter, a: Action) -> None:
    source = member(text(c, a, "sourceString"))
    begin, end = (a.text(n) != "false" for n in ("trimAtBeginning", "trimAtEnd"))
    c.result(a, Term(f"{source}.trim()" if begin == end else
                     f"{source}.replaceMatches({quote('^\\s+' if begin else '\\s+$')}, '')", "STRING"))


def _has_letters(value: dict[str, Any]) -> bool:
    return value.get("expression") is not None or literal(value).lower() != literal(value).upper()


@rule("String.replace")
def _replace(c: Converter, a: Action) -> None:
    source, new, find = member(text(c, a, "sourceString")), text(c, a, "replaceWith"), a.value("find")
    if (a.text("startIndex") or "1") not in ("0", "1"):
        raise Untranslatable("it begins to replace in the middle of the text")
    count = a.text("count") or "-1"
    exact = a.flag("isCaseSensitive") or not _has_letters(find)
    if a.flag("isRegularExpression") or not exact:
        if count != "-1":
            raise Untranslatable("it replaces only some of the places a pattern matches")
        if a.flag("isRegularExpression"):
            pattern = c.translate.text(find)
            c.note("Regular expressions differ in details from those of the bot (RE2).")
            if re.search(r"\$\d", literal_or_expression(a.value("replaceWith"))):
                raise Untranslatable("the replacement refers to groups of the pattern")
        elif find.get("expression") is not None:
            raise Untranslatable("a computed text is searched without regard to capital letters")
        else:
            pattern = quote(re2.escape(literal(find)))
        pattern = pattern if a.flag("isCaseSensitive") else f"'(?i)' + {pattern}"
        c.result(a, Term(f"{source}.replaceMatches({pattern}, {new})", "STRING"))
    else:
        limit = "" if count == "-1" else f", {int(float(count))}"
        c.result(a, Term(f"{source}.replace({c.translate.text(find)}, {new}{limit})", "STRING"))


@rule("String.split")
def _split(c: Converter, a: Action) -> None:
    if (a.text("substrings") or "ALL") != "ALL":
        raise Untranslatable("it returns only some of the parts")
    c.result(a, Term(f"{member(text(c, a, 'sourceString'))}.split({text(c, a, 'delimiter')})", "LIST"))


@rule("String.subString")
def _substring(c: Converter, a: Action) -> None:
    source, begin = member(text(c, a, "sourceString")), number(c, a, "startIndex")
    # Positions count from 1 there and from 0 here.
    start = str(int(float(begin)) - 1) if re.fullmatch(r"\d+\.\d+", begin) else f"int({begin}) - 1"
    end = f", {start} + {index(c, a, 'subStringLength')}" if a.value("subStringLength") else ""
    result = f"{source}.substring({start}{end})"
    if a.flag("returnBlankIfRangeNotFound"):
        needed = end.removeprefix(", ") or start
        result = f"size({source}) >= {needed} ? {result} : ''"
    c.result(a, Term(result, "STRING"))


@rule("String.beforeAfter")
def _before_after(c: Converter, a: Action) -> None:
    source, mode = member(text(c, a, "sourceString")), a.text("getCharacters")
    names = {"BEFORE": ("beforeString", "beforeOccurrence"), "AFTER": ("afterString", "afterOccurrence")}
    if (a.text("noOfCharsToGet") or "ALL") != "ALL":
        raise Untranslatable("it takes a limited number of characters")
    missing = source if a.text("ifNoMatchFound") == "SOURCE" else "''"

    def search(name: str, occurrence: str) -> str:
        if not literal_or_expression(a.value(name)):
            raise Untranslatable("the text to search for is empty")
        if (a.text(occurrence) or "1") not in ("1", "1.0"):
            raise Untranslatable("it searches for a later occurrence of the text")
        return c.translate.text(a.value(name))

    if mode in names:
        part = search(*names[mode])
        result = f"{source}.contains({part}) ? {source}.split({part}, 2)[{0 if mode == 'BEFORE' else 1}] : {missing}"
    elif mode == "BEFOREAFTER" and a.text("beforeAfterCondition") != "OR":
        after = search("afterStringInBeforeAfter", "afterOccurrenceInBeforeAfter")
        before = search("beforeStringInBeforeAfter", "beforeOccurrenceInBeforeAfter")
        rest = f"{source}.split({after}, 2)[1]"
        result = (f"{source}.contains({after}) && {rest}.contains({before}) ? {rest}.split({before}, 2)[0] : {missing}")
        c.note("Check which text the bot takes: here it is the one behind the first and before the second text.")
    else:
        raise Untranslatable(f"the variant '{mode}' has no rule")
    if a.flag("trimSpaces"):
        result = f"({result}).trim()"
    if a.flag("removeEnter"):
        result = f"{member(result)}.replace('\\r', '').replace('\\n', '')"
    c.result(a, Term(result, "STRING"))


@rule("String.find")
def _find(c: Converter, a: Action) -> None:
    if a.flag("isRegularExpression"):
        raise Untranslatable("it searches for a pattern")
    source, part = member(text(c, a, "sourceString")), text(c, a, "find")
    if not a.flag("isCaseSensitive") and _has_letters(a.value("find")):
        source, part = f"{source}.lower()", f"{member(part)}.lower()"
    c.note("The position counts from 1 and is 0 when the text is not found. Check what the bot expects.")
    c.result(a, Term(f"double({source}.indexOf({part}) + 1)", "NUMBER"))


@rule("String.compare")
def _compare(c: Converter, a: Action) -> None:
    c.result(a, Term(_texts_equal(text(c, a, "sourceString"), text(c, a, "stringToCompare"), a.flag("matchCase")),
                     "BOOLEAN"))


def _texts_equal(left: str, right: str, exact: bool) -> str:
    return f"{left} == {right}" if exact else f"{member(left)}.lower() == {member(right)}.lower()"


# Lists, dictionaries, tables


@rule("List.assign", "Dictionary.assign", "Record.assign", "DataTable.assign")
def _copy(c: Converter, a: Action) -> None:
    name = {"List": "sourceList", "Dictionary": "sourceDictionary", "Record": "sourceRecord"}.get(
        a.package, "sourceTable"
    )
    c.result(a, c.translate.any(a.value(name)))


@rule("List.addItem")
def _add_item(c: Converter, a: Action) -> None:
    if a.text("itemPosition") not in ("END", ""):
        raise Untranslatable("the item is inserted at a position")
    name, items = changed_variable(c, a, "sourceList")
    c.assign(a, name, Term(f"{items} + [{c.translate.any(a.value('listItem')).source}]", "LIST"))


@rule("List.clear", "DataTable.clearContent")
def _clear(c: Converter, a: Action) -> None:
    c.assign(a, changed_variable(c, a, "sourceList" if a.package == "List" else "table")[0], Term("[]", "LIST"))


@rule("List.get")
def _get(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{changed_variable(c, a, 'sourceList')[1]}[{index(c, a, 'itemPositionNumber')}]", "ANY"))


@rule("List.listSet", "List.listRemove")
def _set_item(c: Converter, a: Action) -> None:
    name, items = changed_variable(c, a, "sourceList")
    place, positions = index(c, a, "itemPositionNumber"), f"range(0, size({items}) - 1)"
    if a.command == "listSet":
        new = c.translate.any(a.value("replaceWith")).source
        changed = f"{positions}.map({INDEX}, {INDEX} == {place} ? dyn({new}) : dyn({items}[{INDEX}]))"
    else:
        changed = f"{positions}.filter({INDEX}, {INDEX} != {place}).map({INDEX}, {items}[{INDEX}])"
    if c.has_target(a):
        c.result(a, Term(f"{items}[{place}]", "ANY"))
    c.assign(a, name, Term(changed, "LIST"))


@rule("List.listSize", "DataTable.getNumberOfRows")
def _size(c: Converter, a: Action) -> None:
    c.result(a, Term(f"double(size({changed_variable(c, a, 'sourceList' if a.package == 'List' else 'table')[1]}))",
                     "NUMBER"))


@rule("List.joinList")
def _join(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{changed_variable(c, a, 'sourceList')[1]}.join({text(c, a, 'delimiter')})", "STRING"))


def _manual(c: Converter, a: Action) -> str:
    """The value of an entry that was typed in or taken from a variable."""
    if a.text("varOrManual") == "Variable" or (a.value("newValue") and not a.text("varOrManual")):
        return c.translate.any(a.value("newValue")).source
    for attribute in a.node.get("attributes") or []:
        if re.fullmatch(
            r"(?:type)?(?:string|number|boolean|dateTime|file)Val", str(attribute.get("name")), re.IGNORECASE
        ):
            return c.translate.any(attribute.get("value") or {}).source
    raise Untranslatable("the new value cannot be read")


@rule("Dictionary.put")
def _put(c: Converter, a: Action) -> None:
    name, target = changed_variable(c, a, "sourceMap")
    c.assign(a, name, Term(f"merge({target}, {{{text(c, a, 'key')}: {_manual(c, a)}}})", "OBJECT"))


@rule("Dictionary.get")
def _entry(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{changed_variable(c, a, 'sourceMap')[1]}[{text(c, a, 'key')}]", "ANY"))


@rule("Dictionary.remove")
def _remove(c: Converter, a: Action) -> None:
    name, target = changed_variable(c, a, "sourceMap")
    c.assign(a, name, Term(f"without({target}, {text(c, a, 'key')})", "OBJECT"))


@rule("Dictionary.size")
def _entries(c: Converter, a: Action) -> None:
    c.result(a, Term(f"double(size({changed_variable(c, a, 'sourceMap')[1]}))", "NUMBER"))


@rule("Record.updateColumn", "Record.addColumn")
def _record(c: Converter, a: Action) -> None:
    if a.text("updateColumnBy") == "Index" or not a.value("columnName"):
        raise Untranslatable("the column is named by its position")
    row = changed_variable(c, a, "sourceRecord")[1]
    c.result(a, Term(f"merge({row}, {{{text(c, a, 'columnName')}: {_manual(c, a)}}})", "RECORD"))


@rule("DataTable.setCellValue")
def _set_cell_value(c: Converter, a: Action) -> None:
    if a.text("columnType") != "colName":
        raise Untranslatable("the column is named by its position")
    name, rows = changed_variable(c, a, "table")
    change = f"merge({rows}[{INDEX}], {{{text(c, a, 'columnName')}: {c.translate.any(a.value('value')).source}}})"
    c.assign(a, name, Term(f"range(0, size({rows}) - 1).map({INDEX}, {INDEX} == {index(c, a, 'rowPosition')} ? "
                           f"dyn({change}) : dyn({rows}[{INDEX}]))", "LIST"))


@rule("DataTable.insertRow")
def _insert_row(c: Converter, a: Action) -> None:
    name, rows = changed_variable(c, a, "table")
    row, place = f"[{changed_variable(c, a, 'rowRecord')[1]}]", a.text("positionSelection")
    if place not in ("firstPosition", "lastPosition"):
        raise Untranslatable("the row is inserted at a position in the middle")
    c.assign(a, name, Term(f"{rows} + {row}" if place == "lastPosition" else f"{row} + {rows}", "LIST"))


@rule("DataTable.deleteRow")
def _delete_row(c: Converter, a: Action) -> None:
    name, rows = changed_variable(c, a, "table")
    c.assign(a, name, Term(f"range(0, size({rows}) - 1).filter({INDEX}, {INDEX} != {index(c, a, 'inputPosition')})"
                           f".map({INDEX}, {rows}[{INDEX}])", "LIST"))


@rule("DataTable.merge")
def _merge(c: Converter, a: Action) -> None:
    first, second = (changed_variable(c, a, n)[1] for n in ("firstDataTable", "secondDataTable"))
    c.result(a, Term(f"{first} + {second}", "LIST"))


# Dates

_PREBUILT = {"ISO_LOCAL_DATE": "yyyy-MM-dd", "BASIC_ISO_DATE": "yyyyMMdd", "ISO_LOCAL_TIME": "HH:mm:ss",
             "ISO_LOCAL_DATE_TIME": "yyyy-MM-dd'T'HH:mm:ss", "ISO_DATE_TIME": "yyyy-MM-dd'T'HH:mm:ssXXX",
             "ISO_OFFSET_DATE_TIME": "yyyy-MM-dd'T'HH:mm:ssXXX", "ISO_INSTANT": "yyyy-MM-dd'T'HH:mm:ss'Z'",
             "RFC_1123_DATE_TIME": "EEE, d MMM yyyy HH:mm:ss 'GMT'"}


def _pattern(c: Converter, custom: str, prebuilt: str) -> str:
    """The pattern and time zone as the last arguments of formatTime and parseTime."""
    if prebuilt and prebuilt not in _PREBUILT:
        raise Untranslatable(f"the date format {prebuilt} has no rule")
    pattern = _PREBUILT[prebuilt] if prebuilt else custom
    if prebuilt == "RFC_1123_DATE_TIME" and c.zone != "UTC":
        pattern = pattern.replace("'GMT'", "XX")
    try:
        date_parts(pattern)
    except EvaluationError as e:
        raise Untranslatable(str(e)) from None
    if not pattern:
        raise Untranslatable("the date format is not fixed")
    zone = "UTC" if prebuilt == "ISO_INSTANT" else c.zone
    return quote(pattern) + ("" if zone == "UTC" else f", {quote(zone)}")


def _time(c: Converter, a: Action, name: str) -> str:
    return c.translate.any(a.value(name)).time()


@rule("Datetime.toString")
def _time_text(c: Converter, a: Action) -> None:
    prebuilt = a.text("preBuiltPattern") if a.text("selectPattern") != "CUSTOM" else ""
    pattern = _pattern(c, a.text("patternInput"), prebuilt)
    if c.zone == "UTC":
        c.note("Dates are written in UTC. Name the time zone in the project if the bot's machine used another one.")
    result = f"formatTime({_time(c, a, 'source')}, {pattern})"
    if prebuilt == "RFC_1123_DATE_TIME" and c.zone != "UTC":
        result += ".replace(' Z', ' GMT')"  # as this format writes an offset of zero
    c.result(a, Term(result, "STRING"))


@rule("Datetime.assign")
def _time_assign(c: Converter, a: Action) -> None:
    if a.text("option") == "variable":
        c.result(a, c.translate.any(a.value("dateTime")))
        return
    pattern = _pattern(c, a.text("customFormat"), a.text("preBuiltFormat") if a.text("formatType") != "custom" else "")
    c.result(a, Term(f"string(parseTime({text(c, a, 'source')}, {pattern}))", "DATETIME"))


@rule("Datetime.add", "Datetime.subtract")
def _time_change(c: Converter, a: Action) -> None:
    unit, sign = a.text("unit"), "+" if a.command == "add" else "-"
    factors = {"SECONDS": (1, "s"), "MINUTES": (1, "m"), "HOURS": (1, "h"), "DAYS": (24, "h"), "WEEKS": (168, "h")}
    if unit not in factors:
        raise Untranslatable(f"{unit.lower() or 'the unit'} cannot be added to a date here")
    factor, letter = factors[unit]
    amount = index(c, a, "val")
    amount = str(int(amount) * factor) if amount.isdigit() else amount if factor == 1 else f"{amount} * {factor}"
    span = quote(amount + letter) if amount.isdigit() else f"string({amount}) + '{letter}'"
    c.result(a, Term(f"string({_time(c, a, 'source')} {sign} duration({span}))", "DATETIME"))


@rule("Datetime.isAfter", "Datetime.isBefore")
def _time_compare(c: Converter, a: Action) -> None:
    operator = ">" if a.command == "isAfter" else "<"
    c.result(a, Term(f"{_time(c, a, 'source')} {operator} {_time(c, a, 'other')}", "BOOLEAN"))


@rule("Datetime.differenceBetweenDates")
def _time_between(c: Converter, a: Action) -> None:
    unit = a.text("unit")
    method = {"DAYS": "getHours() / 24", "HOURS": "getHours()", "MINUTES": "getMinutes()", "SECONDS": "getSeconds()"}
    if unit not in method:
        raise Untranslatable(f"a difference in {unit.lower()} has no counterpart")
    c.note("Check the sign: here the first date is subtracted from the second.")
    c.result(a, Term(f"double(({_time(c, a, 'target')} - {_time(c, a, 'source')}).{method[unit]})", "NUMBER"))


@rule("Datetime.get")
def _time_part(c: Converter, a: Action) -> None:
    zone = "" if c.zone == "UTC" else quote(c.zone)
    part = {"DAYOFMONTH": f"getDate({zone})", "MONTH": f"getMonth({zone}) + 1", "YEAR": f"getFullYear({zone})",
            "HOUR": f"getHours({zone})", "MINUTE": f"getMinutes({zone})"}.get(a.text("getOptions"))
    if part is None:
        raise Untranslatable(f"the part {a.text('getOptions')} of a date has no rule")
    c.result(a, Term(f"double({_time(c, a, 'source')}.{part})", "NUMBER"))


# Conditions


def condition(c: Converter, a: Action, name: str = "condition") -> str:
    """A condition as an expression. May add activities that find something out first."""
    attribute = a.attribute(name)
    value = attribute.get("value") or {}
    kind = f"{value.get('packageName')}.{value.get('conditionalName')}"
    part = Action(a.line, a.depth, str(value.get("packageName")), str(value.get("conditionalName")), False,
                  {"attributes": attribute.get("attributes") or []})
    operator = part.text("operator").upper()
    match kind:
        case "String.stringVariable":
            left, right = text(c, part, "variable"), text(c, part, "value")
            if part.flag("isIgnoreCarriage"):
                left = f"{member(left)}.replace('\\r', '').replace('\\n', '')"
            exact = part.flag("matchCase") or not _has_letters(part.value("value"))
            if operator in ("EQ", "NEQ"):
                equal = _texts_equal(left, right, exact)
                return equal if operator == "EQ" else equal.replace(" == ", " != ", 1)
            method = {"INCLUDE": "contains", "NOTINCLUDE": "contains", "STARTSWITH": "startsWith",
                      "ENDSWITH": "endsWith"}.get(operator.replace("_", ""))
            if method:
                if not exact:
                    left, right = f"{member(left)}.lower()", f"{member(right)}.lower()"
                return f"{'!' if operator.startswith('NOT') else ''}{member(left)}.{method}({right})"
        case "Number.numberVariable":
            symbols = {"EQ": "==", "NEQ": "!=", "GT": ">", "GTE": ">=", "GE": ">=", "LT": "<", "LTE": "<=", "LE": "<="}
            if operator in symbols:
                return f"{number(c, part, 'variable')} {symbols[operator]} {number(c, part, 'value')}"
        case "Boolean.booleanVariable":
            left, right = c.translate.boolean(part.value("variable")), c.translate.boolean(part.value("value"))
            if operator in ("EQ", "NEQ"):
                if right in ("true", "false"):
                    return (
                        left if (right == "true") == (operator == "EQ") else f"!({left})" if " " in left else f"!{left}"
                    )
                return f"{left} {'==' if operator == 'EQ' else '!='} {right}"
        case "File.fileExists" | "File.fileNotExists" | "File.fileDoesNotExist" | "File.fileDoesNotExists" | \
                "Folder.folderExists" | "Folder.folderNotExists" | "Folder.folderDoesNotExist" | \
                "Folder.folderDoesNotExists":
            path = c.translate.file(part.value("sourceFilePath") or part.value("filePath") or part.value("folderPath"))
            c.operation(a, "files", "fileInfo", {"path": path}, FILES, "files", FILES_PURPOSE, "found_file",
                        f"Look for the {value['packageName'].lower()}")
            if (part.text("waitTimeout") or "0") not in ("0", "0.0"):
                c.note("The bot waits for the file for some time; here it is looked for once.")
            exists = f"{c.helper('found_file', DataType.OBJECT)}.exists"
            return exists if kind.endswith("Exists") and "Not" not in kind else f"!{exists}"
        case "Recorder.capture" | "Recorder.objectExists" | "Recorder.objectNotExists":
            session, selector = _element(c, part.value("uiObject"))
            seconds = part.text("wait") or "15"
            page = _browse(c, a, session, [{"action": "isVisible", "selector": selector, "value": quote(seconds),
                                            "name": "visible"}], results=True)
            c.note("Check whether the bot asks if the element exists or if it does not exist.")
            return f"{page}.extracted.visible == 'true'"
    raise Untranslatable(f"the condition '{kind}' has no counterpart; find it out with an activity before")


def _checked(c: Converter, a: Action, what: str) -> str:
    """The condition, or false with an open point in front."""
    try:
        return condition(c, a)
    except Untranslatable as problem:
        c.open(a, f"The condition of this {what} is to be written: {problem}")
        return "false"


# Control flow


@rule("If.if")
def _if(c: Converter, a: Action) -> None:
    _if_chain(c, (a, *a.branches))


def _if_chain(c: Converter, chain: tuple[Action, ...]) -> None:
    head, *rest = chain
    if head.command == "else":
        _part(c, head)
        c.run(head.children)
        return
    begin = len(c.items)
    source = _checked(c, head, "If")
    opened = any(i.type == "openPoint" for i in c.items[begin:])
    # What finds something out comes before; the If itself stands for the line.
    label = "If " + source if len(source) < 60 else "If"
    item = c.add(head, "if", label, {"condition": source})
    if head.command != "if" and not opened:
        _part(c, head)
    item.bodies["true"] = c.inside(head.children)
    if rest:
        item.bodies["false"] = c.collect(lambda: _if_chain(c, tuple(rest)))


def _part(c: Converter, a: Action) -> None:
    """Reports a line that is a part of another action, such as an else."""
    from studio.migration.internal.registry import assess

    entry = assess(a.key)
    c.report(a, entry, "CONVERTED", entry.reason)


@rule("Loop.loop.commands.start")
def _loop(c: Converter, a: Action) -> None:
    if a.text("loopType") == "WHILE":
        _while(c, a)
        return
    attribute = a.attribute("iterator")
    value = attribute.get("value") or {}
    kind = f"{value.get('packageName')}.{value.get('iteratorName')}"
    part = Action(a.line, a.depth, str(value.get("packageName")), str(value.get("iteratorName")), False,
                  {"attributes": attribute.get("attributes") or [], "returnTo": attribute.get("returnTo")})
    entry, type_, opened = c.names.new("item"), "ANY", False
    current: Term = Term(entry, "ANY")
    try:
        match kind:
            case "Loop.loop.iterators.times":
                items, type_ = f"range(1, {index(c, part, 'times')})", "INTEGER"
                current = Term(f"double({entry})", "NUMBER")
            case "List.list.iterators.list" if (part.text("forOptions") or "all").lower() == "all":
                items = changed_variable(c, part, "list")[1]
            case "DataTable.iteratorTableRow":
                items = changed_variable(c, part, "sourceTable")[1]
            case "Excel_MS.loop.iterators.excel" | "Excel.loop.iterators.excel" if part.text(
                    "loopSelection") in ("ALL_ROWS", ""):
                items = f"{_book(c, part).variable}.rows"
            case "File.loop.iterators.files":
                c.operation(a, "files", "listFiles", {"folder": c.translate.file(part.value("folderPath"))}, FILES,
                            "files", FILES_PURPOSE, "listed_files", "List the files")
                items = f"{c.helper('listed_files', DataType.OBJECT)}.items.filter({ENTRY}, !{ENTRY}.isFolder)"
                dot = f"{entry}.name.lastIndexOf('.')"
                current = Term(f"{{'name': {dot} > 0 ? {entry}.name.substring(0, {dot}) : {entry}.name, 'extension': "
                               f"{dot} > 0 ? {entry}.name.substring({dot} + 1) : ''}}", "OBJECT")
            case _:
                raise Untranslatable(f"the loop's source '{kind}' has no counterpart; read the items with an activity "
                                     "before")
    except Untranslatable as problem:
        c.open(a, f"The items of the next loop are to be set: {problem}")
        items, opened = "[]", True

    def begin() -> None:
        if c.has_target(part):
            c.assign(a, c.target(part), current)

    item = c.add(a, "forEach", "For each", {"items": items, "itemVariable": entry, "itemType": type_})
    item.bodies["body"] = c.inside(a.children, None if opened else begin)
    if not opened:
        c._nodes[a.line] = item


def _while(c: Converter, a: Action) -> None:
    sources: list[str] = []
    before = c.collect(lambda: sources.append(_checked(c, a, "loop")))
    source, at_end = sources[0], a.flag("checkConditionAtEnd")
    if not before and not at_end:
        item = c.add(a, "while", f"While {source}" if len(source) < 60 else "While",
                     {"condition": source, "maxIterations": 100_000})
        item.bodies["body"] = c.inside(a.children)
        return
    leave = Item(a.line, "if", "Go on?", {"condition": source}, {
        "false": [Item(a.line, "exitLoop", "Exit loop", {})]})
    item = c.add(a, "while", "Repeat", {"condition": "true", "maxIterations": 100_000})
    body = c.inside(a.children)
    if at_end and any(i.type == "nextItem" for i in _every(body)):
        raise Untranslatable("the loop checks its condition at the end, and skips rounds")
    item.bodies["body"] = [*body, *before, leave] if at_end and goes_on(body) else body if at_end else [
        *before, leave, *body]


def _every(items: list[Item]) -> list[Item]:
    """The activities that belong to a loop, without those of loops inside it."""
    found = []
    for item in items:
        found.append(item)
        if item.type not in ("forEach", "while"):
            found += [i for body in item.bodies.values() for i in _every(body)]
    return found


@rule("Loop.loop.commands.break", "Loop.loop.commands.continue")
def _leave_loop(c: Converter, a: Action) -> None:
    if a.value("anchor"):
        c.note("The bot names the loop it means. Here it is always the innermost one.")
    leave = a.command.endswith("break")
    c.add(a, "exitLoop" if leave else "nextItem", "Exit loop" if leave else "Next item", {})


@rule("ErrorHandler.try")
def _try(c: Converter, a: Action) -> None:
    catches = [b for b in a.branches if b.command == "catch"]
    error = c.names.new("error")
    item = c.add(a, "tryCatch", "Try", {"errorVariable": error})
    item.bodies["try"] = c.inside(a.children)
    if catches:
        first = catches[0]

        def begin() -> None:
            _part(c, first)
            returns = first.node.get("returns") or {}
            if name := (returns.get("errorMessage") or {}).get("variableName"):
                c.assign(first, name, Term(f"{error}.message", "ANY"))
            if name := (returns.get("errorLineNumber") or {}).get("variableName"):
                c.assign(first, name, Term("0.0", "NUMBER"))
            kind = (first.value("exceptionType") or {}).get("exceptionName")
            if kind not in ("BotException", None):
                c.note(f"The bot catches only errors of the kind {kind}; here every error is caught.")
            if first.flag("continueOnError") and _real_actions(a.children) > 1:
                c.open(
                    first,
                    "After an error, the bot goes on with the next action of the try block. Here the workflow "
                    "goes on behind the block. Put every action that may fail into a block of its own",
                )

        item.bodies["catch"] = c.inside(first.children, begin)
        if len(catches) > 1:
            c.note("The bot treats several kinds of errors differently. Here the first block catches all of them; the "
                   "others were added behind it. Tell them apart by the error's code.")
            for other in catches[1:]:
                item.bodies["catch"] += c.inside(other.children, lambda other=other: _part(c, other))  # type: ignore[misc]
    for branch in a.branches:
        if branch.command == "finally":
            _part(c, branch)
            c.note("The activities of Finally run behind the block. They do not run if the catch block itself fails.")
            c.run(branch.children)


def _real_actions(found: tuple[Action, ...]) -> int:
    """How many actions do something; steps and comments do not."""
    return sum(1 for a in found for each in a.every() if each.key not in ("Step.step", "Comment.Comment"))


@rule("ErrorHandler.throw")
def _throw(c: Converter, a: Action) -> None:
    message = text(c, a, "message") if a.value("message") else "''"
    c.add(a, "throw", "Throw", {"code": "BotError", "message": message if message != "''" else "'The bot failed.'"})


@rule("Step.step")
def _step(c: Converter, a: Action) -> None:
    name = literal_or_expression(a.value("title")).strip()
    if name:
        c.titles.append(name[:60])
    try:
        c.run(a.children)
    finally:
        if name:
            c.titles.pop()
    c.skip(f"A group of actions: {name}" if name else "A group of actions.")


@rule("Comment.Comment")
def _comment(c: Converter, a: Action) -> None:
    c.skip(literal_or_expression(a.value("comment"))[:2000] or "Empty comment.")


@rule("TaskBot.stopTask")
def _stop(c: Converter, a: Action) -> None:
    c.add(a, "end", "Stop", {"outputs": c.end()})


@rule("Delay.delay")
def _delay(c: Converter, a: Action) -> None:
    factors = {"MILLISECONDS": 0.001, "SECONDS": 1.0, "MINUTES": 60.0, "HOURS": 3600.0}
    unit = a.text("timeUnit") or "SECONDS"
    if (a.text("delayType") or "REGULAR") != "REGULAR" or unit not in factors:
        raise Untranslatable("a random delay has no counterpart")
    amount = number(c, a, "delayTime")
    fixed = re.fullmatch(r"\d+(?:\.\d+)?", amount)
    seconds = str(math.ceil(float(amount) * factors[unit])) if fixed else (
        f"int({amount})" if unit == "SECONDS" else f"int(round(({amount}) * {factors[unit]!r}, 0))")
    c.add(a, "delay", f"Wait {seconds} s" if fixed else "Wait", {"seconds": seconds})


@rule("TaskBot.runTask")
def _run_task(c: Converter, a: Action) -> None:
    value = a.value("taskbot")
    file = value.get("taskbotFile") or {}
    if file.get("string") is None:
        raise Untranslatable("which bot is called is only known at run time")
    path = unquote(re.sub(r"^repository:/*", "", str(file["string"]))).replace("\\", "/")
    c.need("BOT", f"bot:{path}", path.rsplit("/", 1)[-1], "Called as a sub-workflow")
    if (a.text("repeatOption") or "DO_NOT_REPEAT") != "DO_NOT_REPEAT":
        raise Untranslatable("the call is repeated; put it into a loop")
    child = c.children.get(path)
    if child is None or child.version is None:
        raise Untranslatable(f"the bot '{path}' " + ("is not part of this migration project" if child is None else
                             "is not published here yet; publish it, then convert this bot again"))
    given = {}
    for entry in (value.get("taskbotInput") or {}).get("dictionary") or []:
        if entry.get("key") not in child.inputs:
            raise Untranslatable(f"the called bot has no input '{entry.get('key')}'")
        name, type_ = child.inputs[entry["key"]]
        term = c.translate.any(entry.get("value") or {})
        given[name] = {DataType.STRING: term.text, DataType.NUMBER: term.number, DataType.BOOLEAN: term.boolean}.get(
            type_, lambda term=term: term.source)()
    results, kept = a.node.get("returnTo") or {}, []
    wanted = [(e.get("key"), (e.get("value") or {}).get("variableName")) for e in results.get("dictionary") or []]
    if results.get("variableName"):
        wanted = [(key, None) for key in child.outputs]
    stored = {}
    for key, variable in wanted:
        if key not in child.outputs:
            raise Untranslatable(f"the called bot has no output '{key}'")
        out, type_ = child.outputs[key]
        helper = c.helper(f"{path.rsplit('/', 1)[-1]}_{key}", type_)
        stored[helper] = out
        kinds: dict[DataType, Kind] = {
            DataType.STRING: "STRING",
            DataType.NUMBER: "NUMBER",
            DataType.BOOLEAN: "BOOLEAN",
            DataType.LIST: "LIST",
            DataType.OBJECT: "OBJECT",
        }
        kept.append((key, variable, Term(helper, kinds.get(type_, "ANY"))))
    call = {"automationId": child.automation_id, "version": child.version, "inputs": given, "outputs": stored}
    if a.flag("continueOnError"):
        guard = c.add(a, "tryCatch", "Go on after an error", {"errorVariable": c.names.new("error")})
        guard.bodies["try"] = [Item(a.line, "invokeWorkflow", path.rsplit("/", 1)[-1], call)]
    else:
        c.add(a, "invokeWorkflow", path.rsplit("/", 1)[-1], call)
    if results.get("variableName"):
        fields = ", ".join(f"{quote(str(key))}: {term.source}" for key, _, term in kept)
        c.result(a, Term(f"{{{fields}}}", "OBJECT"))
    else:
        for _, variable, term in kept:
            if variable:
                c.assign(a, variable, term)


# Log


def _log(c: Converter, a: Action, message: str, level: str = "INFO") -> None:
    c.add(a, "log", "Log", {"level": level, "message": message})


@rule("MessageBox.messageBox")
def _message_box(c: Converter, a: Action) -> None:
    _log(c, a, text(c, a, "content"))


@rule("LogToFile.logToFile")
def _log_file(c: Converter, a: Action) -> None:
    c.note(
        f"The text goes to the log of the execution, not to the file {literal_or_expression(a.value('filePath'))}. If "
        "another program needs that file, use Files and Excel: Write a file."
    )
    _log(c, a, text(c, a, "logContent"))


@rule("LogToFile.logToServer")
def _log_server(c: Converter, a: Action) -> None:
    level = a.text("logLevel").upper()
    _log(c, a, text(c, a, "textToLog"), "ERROR" if level.startswith("ERR") else "WARN" if level.startswith("WARN")
         else "INFO")


@rule("Screen.captureDesktop", "Screen.captureWindow")
def _picture(c: Converter, a: Action) -> None:
    c.skip("The platform keeps a picture itself when a browser or desktop activity ends or fails.")


# Files


def _files(c: Converter, a: Action, operation: str, inputs: dict[str, str], into: str = "", label: str = "") -> None:
    c.operation(a, "files", operation, inputs, FILES, "files", FILES_PURPOSE, into, label)


def _single_file(c: Converter, a: Action, name: str) -> str:
    value = a.value(name)
    if value.get("type") == "FILEREGEX" or "*" in literal_or_expression(value) or a.flag("isSize") or a.flag("isDate"):
        raise Untranslatable(
            "it works on several files, chosen by pattern, size or date; list the files and go through them in a loop"
        )
    return c.translate.file(value)


@rule("File.createFile")
def _create_file(c: Converter, a: Action) -> None:
    _files(c, a, "writeFile", {"path": c.translate.file(a.value("filePath")), "content": "''",
                               "overwrite": "true" if a.flag("isOverwrite") else "false"}, label="Create a file")


@rule("File.copyFiles")
def _copy_file(c: Converter, a: Action) -> None:
    _files(c, a, "copyFile", {"path": _single_file(c, a, "sourceFilePath"),
                              "target": c.translate.file(a.value("destinationPath")),
                              "overwrite": "true" if a.flag("isOverwrite") else "false"}, label="Copy a file")


@rule("File.deleteFiles")
def _delete_file(c: Converter, a: Action) -> None:
    _files(c, a, "deleteFile", {"path": _single_file(c, a, "filePath")}, label="Delete a file")


@rule("File.renameFiles")
def _rename_file(c: Converter, a: Action) -> None:
    path = member(f"{member(_single_file(c, a, 'filePath'))}.replace('\\\\', '/')")
    _files(c, a, "moveFile", {"path": path, "target": f"{path}.substring(0, {path}.lastIndexOf('/') + 1) + "
                              f"{text(c, a, 'newFileName')}"}, label="Rename a file")


@rule("Folder.createFolder")
def _create_folder(c: Converter, a: Action) -> None:
    _files(c, a, "createFolder", {"path": c.translate.file(a.value("folderPath"))}, label="Create a folder")


@rule("TextFile.ReadFile", "String.ImportStringFromTextFile")
def _read_file(c: Converter, a: Action) -> None:
    c.target(a)
    _files(c, a, "readFile", {"path": c.translate.file(a.value("filePath"))}, "read_file", "Read a file")
    content = f"{c.helper('read_file', DataType.OBJECT)}.content"
    c.result(a, Term(f"string({content}).trim()" if a.flag("trimLeadingSpace") and a.flag("trimTrailingSpace")
                     else content, "ANY"))


@rule("Browser.downloadFile")
def _download(c: Converter, a: Action) -> None:
    c.note("Name the server under 'Download servers' of the connection. Files behind a sign-in have to be downloaded "
           "with the step 'download' of Browser actions.")
    _files(c, a, "download", {"url": text(c, a, "url"), "path": c.translate.file(a.value("filePath")),
                              "overwrite": "true" if a.flag("overwrite") else "false"}, label="Download a file")


@rule("DataTable.writeToFile")
def _write_table(c: Converter, a: Action) -> None:
    if (a.text("columnDelimiter") or "COMMA") != "COMMA":
        raise Untranslatable("the values are separated by something else than commas")
    path, rows = c.translate.file(a.value("filePath")), changed_variable(c, a, "sourceTable")[1]
    append = a.text("appendToExistingFile") == "append"
    c.note("Check whether the file should begin with the titles of the columns; here it does.")
    _files(c, a, "writeSheet", {"path": path, "rows": rows, "append" if append else "overwrite": "true"},
           label="Write a CSV file")


# Excel and CSV


def session(a: Action, name: str = "session") -> str:
    """The name of a session, which older and newer bots write differently."""
    for value in (a.value(name), a.node.get("returnTo") if name == "session" else None):
        if isinstance(value, dict):
            found = value.get("sessionName")
            if isinstance(found, dict) and found.get("string"):
                return str(found["string"])
            if value.get("type") == "STRING" and value.get("string"):
                return str(value["string"])
    return "Default"


def _book(c: Converter, a: Action, prefix: str = "excel") -> Book:
    found = c.books.get(f"{prefix}:{session(a)}")
    if found is None:
        raise Untranslatable(f"the file of the session '{session(a)}' was not opened by a converted action")
    return found


def _read_book(c: Converter, a: Action, book: Book, label: str = "Read the table") -> None:
    inputs = {"path": book.path, "header": "true" if book.header else "false", "cells": "true"}
    if book.sheet:
        inputs["sheet"] = book.sheet
    _files(c, a, "readSheet", inputs, book.variable, label)


@rule("Excel_MS.OpenSpreadsheet", "Excel.OpenSpreadsheet")
def _open_book(c: Converter, a: Action) -> None:
    if (a.text("excelSourceOption") or "desktopfilepath") != "desktopfilepath":
        raise Untranslatable("the file is opened from SharePoint; use the connector 'Microsoft 365'")
    if a.flag("isSecure"):
        raise Untranslatable("the file has a password")
    book = Book(c.translate.file(a.value("filePath")), text(c, a, "sheetName") if a.flag("isSpecificSheet") else "",
                a.flag("containsHeader"), f"excel_{session(a)}")
    _read_book(c, a, book)
    book.variable = c.helper(book.variable, DataType.OBJECT)
    c.books[f"excel:{session(a)}"] = book


@rule("Excel_MS.CreateSpreadsheet")
def _create_book(c: Converter, a: Action) -> None:
    if a.value("passwordToOpen") or a.value("passwordToEdit"):
        raise Untranslatable("the file gets a password")
    sheet = text(c, a, "sheetName") if literal_or_expression(a.value("sheetName")) else ""
    book = Book(
        c.translate.file(a.value("filePath")), sheet, True, c.helper(f"excel_{session(a)}", DataType.OBJECT), True
    )
    _files(c, a, "writeSheet", {"path": book.path, "rows": "[]", "overwrite": "true",
                                **({"sheet": sheet} if sheet else {})}, label="Create an Excel file")
    c.store(a, book.variable, "{'cells': {}, 'rows': [], 'count': 0, 'sheets': []}")
    c.books[f"excel:{session(a)}"] = book


@rule("Excel_MS.CloseSpreadsheet", "Excel.CloseSpreadsheet", "Excel_MS.SaveSpreadSheet", "Excel.SaveSpreadSheet")
def _close_book(c: Converter, a: Action) -> None:
    book = _book(c, a)
    if a.command == "CloseSpreadsheet" and book.changed and not a.flag("isSave"):
        c.note("The bot closes the file without saving. Here every change is saved at once.")
    c.skip("Not needed: a file is only open while it is read or written.")


@rule("Excel_MS.GetSingleCell", "Excel.GetSingleCell")
def _get_cell(c: Converter, a: Action) -> None:
    if a.flag("activeCell") or not a.value("cell"):
        raise Untranslatable("it reads the selected cell; name its address")
    cells, address = f"{_book(c, a).variable}.cells", text(c, a, "cell")
    if a.text("readOption") == "READ_CELL_VALUE":
        c.note("The cell is read as it is shown, not as it is stored. This matters for rounded numbers and dates.")
    c.result(a, Term(f"{address} in {cells} ? string({cells}[{address}]) : ''", "STRING"))


@rule("Excel_MS.SetCell", "Excel.SetCell")
def _set_cell(c: Converter, a: Action) -> None:
    if a.text("cellOption") == "ACTIVE_CELL" or not a.value("cell"):
        raise Untranslatable("it writes to the selected cell; name its address")
    book, address, value = _book(c, a), text(c, a, "cell"), text(c, a, "value")
    _files(c, a, "writeCells", {"path": book.path, "cells": f"{{{address}: {value}}}",
                                **({"sheet": book.sheet} if book.sheet else {})}, label="Write a cell")
    # The copy in the variable follows, because the bot may read the cell again.
    c.store(
        a, book.variable, f"merge({book.variable}, {{'cells': merge({book.variable}.cells, {{{address}: {value}}})}})"
    )
    c._nodes[a.line] = c.items[-2]
    book.changed = True


@rule("Excel_MS.SwitchToSheet")
def _switch_sheet(c: Converter, a: Action) -> None:
    if a.text("sheetOption") != "BYNAME":
        raise Untranslatable("the sheet is named by its position")
    book = _book(c, a)
    book.sheet = text(c, a, "sheetName")
    _read_book(c, a, Book(book.path, book.sheet, book.header, f"excel_{session(a)}"), "Read another sheet")


@rule("Excel_MS.CreateWorksheet")
def _create_sheet(c: Converter, a: Action) -> None:
    book = _book(c, a)
    _files(c, a, "writeSheet", {"path": book.path, "rows": "[]", "sheet": text(c, a, "sheetName")},
           label="Create a sheet")
    book.changed = True


@rule("Excel_MS.getWorksheetNames")
def _sheet_names(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{_book(c, a).variable}.sheets", "ANY"))


@rule("Excel_MS.getNumberOfRows")
def _row_count(c: Converter, a: Action) -> None:
    book = _book(c, a)
    c.note("Check whether the bot counts the row with the titles; here it does.")
    c.result(a, Term(f"double({book.variable}.count)" + (" + 1.0" if book.header else ""), "NUMBER"))


@rule("Excel_MS.getWorksheetAsDataTable", "Excel_MS.GetMultipleCells", "Excel.GetMultipleCells")
def _table(c: Converter, a: Action) -> None:
    c.target(a)
    book = _book(c, a)
    if (a.text("loopSelection") or "ALL_ROWS") != "ALL_ROWS":
        raise Untranslatable("it reads only some of the rows or a range of cells")
    specific = a.text("sheetSelection") == "SpecificSheet"
    header = a.flag("containsHeader") if a.value("containsHeader") else book.header
    _read_book(c, a, Book(book.path, text(c, a, "fromSpecificSheet") if specific else book.sheet, header, "table"))
    c.result(a, Term(f"{c.helper('table', DataType.OBJECT)}.rows", "ANY"))


@rule("Excel_MS.writeDataTableToWorksheet")
def _write_rows(c: Converter, a: Action) -> None:
    book, rows = _book(c, a), changed_variable(c, a, "tableObj")[1]
    sheet = text(c, a, "fromSpecificSheet") if a.text("sheetSelection") == "SpecificSheet" else book.sheet
    c.note("Check whether the titles of the columns should be written; here only the rows are.")
    _files(c, a, "writeSheet", {"path": book.path, "rows": rows, "header": "false",
                                "startCell": text(c, a, "firstCellAddress"), **({"sheet": sheet} if sheet else {})},
           label="Write a table")
    book.changed = True


@rule("CsvTxt.OpenCSVTXT")
def _open_csv(c: Converter, a: Action) -> None:
    if a.text("delimeter") not in ("comma", "tab", "regionallistseparator", ""):
        raise Untranslatable("the values are separated by an unusual character")
    book = Book(c.translate.file(a.value("filePath")), "", a.flag("containsHeader"), f"csv_{session(a)}")
    _read_book(c, a, book, "Read a CSV file")
    book.variable = c.helper(book.variable, DataType.OBJECT)
    c.books[f"csv:{session(a)}"] = book


@rule("CsvTxt.ReadFromCsvTxt")
def _read_csv(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{_book(c, a, 'csv').variable}.rows", "ANY"))


@rule("CsvTxt.CloseCsvTxt")
def _close_csv(c: Converter, a: Action) -> None:
    _book(c, a, "csv")
    c.skip("Not needed: a file is only open while it is read or written.")


# Browser


def _computed(c: Converter, value: dict[str, Any]) -> str:
    """A selector; variables in it become computed parts."""
    if value.get("expression") is None:
        return literal(value)
    return "".join(
        p if isinstance(p, str) else f"{{{{{c.translate.term(p).text()}}}}}" for p in _parse(value["expression"])
    )


def _element(c: Converter, value: dict[str, Any]) -> tuple[str, str]:
    """The browser and the selector of a recorded element."""
    ui = value.get("uiObject") or {}
    criteria = {k: v["value"] for k, v in (ui.get("criteria") or {}).items()
                if isinstance(v, dict) and v.get("enabled") and literal_or_expression(v.get("value") or {})}
    if ui.get("technologyType") != "HTML":
        known = [f"{ours}={literal(criteria[theirs])}" for theirs, ours in (("ID", "id"), ("Name", "name"))
                 if theirs in criteria and literal(criteria[theirs])]
        raise Untranslatable("the element belongs to a program on the desktop, not to a web page"
                             + (f"; its selector there: {';'.join(known)}" if known else ""))
    if literal(criteria.get("HTML HasFrame", {})) == "true" or "FrameDOMXPath" in criteria:
        raise Untranslatable("the element is in a frame inside the page")
    for name, form in (("CSS Selector", "{}"), ("DOMXPath", "xpath={}"), ("HTML ID", '[id="{}"]'),
                       ("HTML Name", '[name="{}"]')):
        if name in criteria:
            window = str((value.get("uiObjectWindow") or {}).get("expression") or "").strip("$")
            return _browser_name(c, window), form.format(_computed(c, criteria[name]))
    raise Untranslatable("the element is not described by a CSS selector, XPath, id or name")


def _browser_name(c: Converter, window: str) -> str:
    """One browser is enough unless the bot works with several windows."""
    return f"browser_{window}" if len(c.browser_windows) > 1 and window in c.browser_windows else "browser"


def _browse(c: Converter, a: Action, name: str, steps: list[dict[str, str]], url: str = "", results: bool = False,
            credential: str = "", visible: bool = False) -> str:
    """Adds steps to the browser activity before, or a new one. Returns the variable with the results."""
    key = re.sub(r"\W", "_", name)
    last = c.items[-1] if c.items else None
    if last and last.type == "browserActions" and not url and last.config["session"] == key and (
            last.title == (c.titles[-1] if c.titles else "")) and (
            len(last.config["steps"]) + len(steps) <= 100) and "resultVariable" not in last.config and (
            credential in ("", last.config.get("credential", credential))) and not any(
            s["action"] == "close" for s in last.config["steps"]):
        last.config["steps"] += steps
        c._nodes[a.line] = item = last
    else:
        item = c.add(a, "browserActions", "Open the page" if url else "Work on the page",
                     {"session": key, "steps": steps, **({"startUrl": url} if url else {})})
    if credential:
        item.config["credential"] = credential
    if visible:
        item.config["display"] = "visible"
    if results:
        item.config["resultVariable"] = c.helper(f"page_{key}", DataType.OBJECT)
    return c.helper(f"page_{key}", DataType.OBJECT) if results else ""


def _address(c: Converter, a: Action) -> str:
    fixed = literal(a.value("url")) if a.value("url").get("expression") is None else ""
    if fixed and "://" not in fixed:
        return quote(f"https://{fixed}")
    if fixed.startswith("file:"):
        raise Untranslatable("a file is opened in the browser")
    return text(c, a, "url")


@rule("Browser.openbrowser", "Browser.launchWebsite")
def _open_browser(c: Converter, a: Action) -> None:
    window = next((str(a.value(n).get("expression") or "").strip("$") for n in ("existingWinTab", "existingWin")
                   if a.value(n)), "")
    if len(c.browser_windows) > 1 and not window:
        c.note("The bot uses several browser windows. Check that this page opens in the right one ('Keep open as').")
    _browse(c, a, _browser_name(c, window), [], _address(c, a))


@rule("Browser.close")
def _close_browser(c: Converter, a: Action) -> None:
    window = next((str(a.value(n).get("expression") or "").strip("$") for n in ("tabValue", "tabWindowValue")
                   if a.value(n)), "")
    _browse(c, a, _browser_name(c, window), [{"action": "close"}])


@rule("BrowserAutomation.StartSessionWebAutomation")
def _web_session(c: Converter, a: Action) -> None:
    c.skip("The browser opens with the first page.")


@rule("BrowserAutomation.openurl")
def _web_open(c: Converter, a: Action) -> None:
    _browse(c, a, session(a), [], _address(c, a))


def _web_element(a: Action, c: Converter) -> str:
    kind, search = a.text("type").upper(), _computed(c, a.value("search"))
    if kind not in ("CSS", "XPATH", "ID", "NAME"):
        raise Untranslatable(f"elements are searched by {kind or 'an unknown property'}")
    return {"CSS": search, "XPATH": f"xpath={search}", "ID": f'[id="{search}"]', "NAME": f'[name="{search}"]'}[kind]


@rule("BrowserAutomation.elementloaded")
def _web_wait(c: Converter, a: Action) -> None:
    _browse(c, a, session(a), [{"action": "waitFor", "selector": _web_element(a, c)}])


@rule("BrowserAutomation.gettextelement")
def _web_text(c: Converter, a: Action) -> None:
    if a.text("attribute") not in ("innerText", "textContent", "value", ""):
        raise Untranslatable(f"the attribute '{a.text('attribute')}' of the element is read")
    _extract(c, a, session(a), _web_element(a, c))


def _extract(c: Converter, a: Action, browser: str, selector: str) -> None:
    name = re.sub(r"\W", "_", c.target(a))
    page = _browse(c, a, browser, [{"action": "extractText", "selector": selector, "name": f"r_{name}"}], results=True)
    node = c.items[-1]
    c.result(a, Term(f"{page}.extracted.r_{name}", "ANY"))
    c._nodes[a.line] = node


@rule("Recorder.capture")
def _capture(c: Converter, a: Action) -> None:
    browser, selector = _element(c, a.value("uiObject"))
    kind, action = next(((str(x["name"]), literal(x.get("value") or {})) for x in a.node.get("attributes") or []
                         if str(x.get("name")).endswith("Action")), ("", ""))
    match action:
        case "CLICK" | "LEFTCLICK" | "DEBUGGERCLICK" | "SELECT" | "EXPAND":
            steps = [{"action": "click", "selector": selector}]
        case "CHECK":
            steps = [{"action": "check", "selector": selector}]
        case "SETTEXT":
            value = a.value("value") or a.value("credential")
            if (credential := _credential_value(c, value)) is not None:
                steps = [{"action": "fillSecret", "selector": selector, "name": _secret_part(c, a, value)}]
                _browse(c, a, browser, steps, credential=credential)
                return
            if REMOVED in literal_or_expression(value):
                raise Untranslatable(
                    "a secret stood here as plain text; it was removed. Create a credential and use the "
                    "step 'fillSecret'"
                )
            steps = [{"action": "fill", "selector": selector, "value": c.translate.text(value)}]
        case "SELECTITEMBYTEXT":
            steps = [{"action": "select", "selector": selector, "value": text(c, a, "value")}]
        case "GETPROPERTY" | "GETSELECTEDTEXT":
            wanted = a.text("value").replace(" ", "").lower()
            if action == "GETPROPERTY" and wanted not in ("htmlinnertext", "innertext", "innerhtml", "name", "value",
                                                          "htmlvalue", ""):
                raise Untranslatable(f"the property '{a.text('value')}' of the element is read")
            if wanted == "innerhtml":
                c.note("The bot reads the element's HTML; here its text is read.")
            _extract(c, a, browser, selector)
            return
        case "GETCELLBYINDEX":
            row, column = (
                f"{{{{{index(c, a, n)}}}}}" if not a.text(n).isdigit() else a.text(n) for n in ("row", "column")
            )
            _extract(c, a, browser, f"{selector} >> xpath=(.//tr)[{row}]/*[{column}]")
            c.note("Check that the rows of the table are counted the same way: here the first row is number 1.")
            return
        case _:
            raise Untranslatable(f"the action '{action}' on a {kind.removesuffix('Action') or 'element'} has no rule")
    _browse(c, a, browser, steps)


def _credential_value(c: Converter, value: dict[str, Any]) -> str | None:
    """The platform's credential if the value comes from one."""
    name = str(value.get("variableName") or value.get("expression") or "").strip("$")
    if value.get("type") != "CREDENTIAL" and name not in c.credential_variables:
        return None
    return c.credential(value, "Typed into a web page")


def _secret_part(c: Converter, a: Action, value: dict[str, Any]) -> str:
    """Which part of the credential is typed: the user name or the password."""
    name = str(value.get("variableName") or value.get("expression") or "").strip("$")
    found = value.get("credential") or c.credential_variables.get(name) or {}
    kind = '"PASSWORD_TEXT"' in str(a.node).replace("'", '"')
    user = re.search(r"user|login|mail|name|id$", str(found.get("attributeName")), re.IGNORECASE)
    return "username" if user and not kind else "password"


@rule("Keystrokes.Keystrokes")
def _keystrokes(c: Converter, a: Action) -> None:
    window = str(a.value("windowValue").get("expression") or "").strip("$")
    if window not in c.browser_windows:
        raise Untranslatable("the keys go to a program on the desktop, not to a web page")
    value = a.value("stringToType")
    if a.text("typeOfInputStringToType") not in ("VALUE", "") or value.get("type") == "CREDENTIAL":
        raise Untranslatable("a credential is typed; use the step 'fillSecret' with the field's selector")
    template, position = literal_or_expression(value), 0
    steps: list[dict[str, str]] = []
    held: list[str] = []
    computed = value.get("expression") is not None

    def typed(part: str) -> None:
        if not part:
            return
        if held:
            if not re.fullmatch(r"[A-Za-z0-9]", part):
                raise Untranslatable("a combination of keys cannot be read")
            steps.append({"action": "press", "selector": ":focus", "value": quote("+".join([*held, part.lower()]))})
        else:
            steps.append({"action": "type", "value": c.translate.join(part) if computed else quote(part)})

    for match in _KEY.finditer(template):
        name = match.group(1).strip()
        modifier, _, direction = name.rpartition(" ")
        if name not in _KEYS and not (modifier in _MODIFIERS and direction in ("DOWN", "UP")):
            continue  # not a key, for example $list[0]$
        typed(template[position:match.start()])
        position = match.end()
        if name in _KEYS:
            steps.append({"action": "press", "selector": ":focus", "value": quote("+".join([*held, _KEYS[name]]))})
        elif direction == "DOWN":
            held.append(_MODIFIERS[modifier])
        elif _MODIFIERS[modifier] in held:
            held.remove(_MODIFIERS[modifier])
    typed(template[position:])
    if not steps:
        raise Untranslatable("there is nothing to type")
    _browse(c, a, _browser_name(c, window), steps)


@rule("Wait.waitForCondition")
def _wait_condition(c: Converter, a: Action) -> None:
    value = a.value("conditionPredicate")
    if value.get("packageName") != "Recorder":
        raise Untranslatable("it waits for something other than an element of a web page; ask for it in a loop with a "
                             "delay")
    part = Action(
        a.line, a.depth, "", "", False, {"attributes": a.attribute("conditionPredicate").get("attributes") or []}
    )
    browser, selector = _element(c, part.value("uiObject"))
    _browse(c, a, browser, [{"action": "waitFor", "selector": selector}])


@rule("Wait.waitForWindow", "Window.activateWindow", "Window.maximizeWindow", "Window.minimizeWindow",
      "Window.resizeWindow")
def _window(c: Converter, a: Action) -> None:
    if str(a.value("window").get("expression") or "").strip("$") not in c.browser_windows:
        raise Untranslatable("it works on the window of a program on the desktop")
    c.skip("Not needed: the steps find the page themselves and wait for its elements.")


@rule("Window.closeWindow")
def _close_window(c: Converter, a: Action) -> None:
    window = str(a.value("window").get("expression") or "").strip("$")
    if window not in c.browser_windows:
        raise Untranslatable("it works on the window of a program on the desktop")
    _browse(c, a, _browser_name(c, window), [{"action": "close"}])


# Web services and JSON

_REFUSED = ("authorization", "cookie", "proxy-authorization", "host", "content-length", "connection")


@rule("Rest.restGet", "Rest.restPost", "Rest.restPut", "Rest.restPatch", "Rest.restDelete")
def _rest(c: Converter, a: Action) -> None:
    method, purpose = a.command.removeprefix("rest").upper(), "Signs in to the service"
    if (a.text("uriOption") or "text") != "text":
        raise Untranslatable("the address comes from a credential; put it into the configuration")
    url = text(c, a, "uri")
    host = urlsplit(literal_or_expression(a.value("uri"))).hostname or "service"
    config: dict[str, Any] = {"method": method, "url": url}
    if (seconds := a.text("timeOut")) and float(seconds) >= 1000:
        config["requestTimeoutSeconds"] = min(math.ceil(float(seconds) / 1000), 300)
    headers, signs_in = [], False
    for item in (a.value("customHeaders").get("list") or []):
        entry = {e.get("key"): e.get("value") or {} for e in item.get("dictionary") or []}
        if literal(entry.get("enabled", {})) == "false" or not literal(entry.get("name", {})):
            continue
        name = literal(entry["name"])
        if name.lower() in _REFUSED or REMOVED in literal_or_expression(entry.get("value", {})):
            signs_in = True
        elif name.lower() != "content-type":
            headers.append({"name": name, "value": c.translate.text(entry.get("value", {}))})
    if headers:
        config["headers"] = headers
    mode = a.text("authenticationMode") or "NoAuthentication"
    if mode == "Basic":
        config["credential"] = c.credential(a.value("basicPassword"), purpose)
    elif mode != "NoAuthentication" or signs_in:
        config["credential"] = c.declared(c.need("CREDENTIAL", f"credential:service/{host}",
                                                 f"{host.replace('.', '_')}_login", purpose))
        c.note(f"The bot signs in by itself ({'header' if signs_in else mode}). Create the credential "
               f"'{config['credential']}' with the server {host} instead: a token, or OAuth2 if the token has to be "
               "fetched.")
    if method != "GET":
        _body(c, a, config)
    if a.flag("captureFailureResponse"):
        config["expectedStatus"] = "2xx, 3xx, 4xx, 5xx"
    results = a.node.get("returnTo") or {}
    wanted = {str(e.get("key")).replace(" ", "").lower(): (e.get("value") or {}).get("variableName")
              for e in results.get("dictionary") or []}
    if unknown := set(wanted) - {"body", "statuscode", "status", "headers", "responseheaders"}:
        raise Untranslatable(f"the part '{sorted(unknown)[0]}' of the response has no counterpart")
    response = c.helper("response", DataType.OBJECT)
    config["responseVariable"] = response
    c.add(a, "httpRequest", f"{method} {host}", config)
    node = c.items[-1]
    if results.get("variableName"):
        c.result(a, Term(f"{{'Body': text({response}.body), 'Status Code': text({response}.status)}}", "OBJECT"))
    for name, variable in wanted.items():
        part = "body" if name == "body" else "headers" if "headers" in name else "status"
        if variable:
            c.assign(a, variable, Term(f"text({response}.{part})", "STRING"))
    c._nodes[a.line] = node


def _body(c: Converter, a: Action, config: dict[str, Any]) -> None:
    kind = a.text("headerContentType")
    content = a.value("jsonPostParameters")
    if not literal_or_expression(content):
        if any(literal_or_expression(a.value(n)) or a.value(n).get("list") for n in (
                "urlEncodedPostParameters", "xmlPostParameters", "textPlainPostParameters", "formData", "binaryFile")):
            raise Untranslatable(
                f"the request sends {kind or 'something other than JSON'}; API requests here send JSON"
            )
        return
    config["body"] = f"parseJson({c.translate.text(content)})"


# [?(@.name=="From")], a name, or [0]
_PATH = re.compile(r"""\[\?\(@\.([\w-]+)\s*==\s*("[^"]*"|'[^']*')\)\]|([^.\[\]]+)|\[([^\]]*)\]""")


def _json_session(c: Converter, a: Action) -> str:
    return c.helper(f"json_{session(a)}", DataType.ANY)


@rule("Json.StartSession")
def _json_start(c: Converter, a: Action) -> None:
    if a.text("inputType") == "file":
        _files(c, a, "readFile", {"path": c.translate.file(a.value("filePath"))}, "read_file", "Read a JSON file")
        source = f"string({c.helper('read_file', DataType.OBJECT)}.content)"
    else:
        source = text(c, a, "data")
    c.store(a, _json_session(c, a), f"parseJson({source})")


@rule("Json.EndSession")
def _json_end(c: Converter, a: Action) -> None:
    c.skip("Not needed: the values stay in a variable.")


def _node_path(c: Converter, a: Action) -> str:
    """The value at a path such as ``items[0].name``, whose parts may come from variables."""
    value, found = a.value("nodePath"), []
    plain = ""
    for part in _parse(literal_or_expression(value)) if value.get("expression") is not None else [literal(value)]:
        if isinstance(part, str):
            plain += part
        else:
            found.append(c.translate.term(part))
            plain += f"\ue000{len(found) - 1}\ue001"
    source = _json_session(c, a)
    for field, wanted, key, position in _PATH.findall(plain.removeprefix("$")):
        if field:  # the first entry of a list whose field has a value
            source += f".filter({ENTRY}, {ENTRY}[{quote(field)}] == {quote(wanted[1:-1])})[0]"
            continue
        name = (key or position).strip().strip("'\"")
        if computed := re.fullmatch("\ue000(\\d+)\ue001", name):
            term = found[int(computed[1])]
            source += f"[{whole(term.number())}]" if position else f"[{term.text()}]"
        elif "\ue000" in name or not name or "*" in name or "?" in name:
            raise Untranslatable("the path to the value cannot be read")
        else:
            source += f"[{name}]" if name.isdigit() and position else f"[{quote(name)}]"
    return source


@rule("Json.GetNodeValue")
def _json_value(c: Converter, a: Action) -> None:
    c.result(a, Term(f"text({_node_path(c, a)})", "STRING"))


@rule("Json.GetNodeList")
def _json_list(c: Converter, a: Action) -> None:
    c.result(a, Term(f"{_node_path(c, a)}.map({ENTRY}, text({ENTRY}))", "LIST"))


@rule("Json.JSONToDictionary")
def _json_object(c: Converter, a: Action) -> None:
    c.result(a, Term(_json_session(c, a), "ANY"))


@rule("Json.DictionaryToJSON")
def _object_json(c: Converter, a: Action) -> None:
    c.result(a, Term(f"toJson({changed_variable(c, a, 'dictionary')[1]})", "STRING"))


# Mail


def _addresses(c: Converter, a: Action, name: str) -> str:
    source = member(text(c, a, name))
    return f"{source}.replace(';', ',').split(',').map({ENTRY}, {ENTRY}.trim()).filter({ENTRY}, {ENTRY} != '')"


@rule("Email.SendMailV2", "Email.sendMail")
def _send_mail(c: Converter, a: Action) -> None:
    host = literal_or_expression(a.value("emailServerHost")) or literal_or_expression(a.value("domain"))
    if a.text("serverType") != "EMAIL_SERVER":
        c.note("The bot sends through Outlook or Exchange. For Microsoft 365 use the connector of that name; the "
               "connector 'Email' needs a mail server (SMTP).")
    message = c.translate.text(a.value("message"))
    inputs = {"to": _addresses(c, a, "toAddress"), "subject": text(c, a, "subject"), "text": message}
    if a.text("bodyFormat").startswith("HTML"):
        if a.value("htmlEditorMessage") and not literal_or_expression(a.value("message")):
            raise Untranslatable("the message was written in the HTML editor")
        inputs |= {"html": message, "text": f"{member(message)}.replaceMatches('<[^>]*>', ' ')"}
    for name in ("cc", "bcc"):
        if literal_or_expression(a.value(name)):
            inputs[name] = _addresses(c, a, name)
    files = [v for v in a.value("fileList").get("list") or [] if literal_or_expression(v)]
    if literal_or_expression(a.value("attachmentsFilePath")):
        files.append(a.value("attachmentsFilePath"))
    paths, attached = [c.translate.file(f) for f in files], []
    for i, path in enumerate(paths, 1):
        _files(c, a, "readFile", {"path": path, "asText": "false"}, f"attachment_{i}", "Read the attachment")
        file = c.helper(f"attachment_{i}", DataType.OBJECT)
        attached.append(f"{{'name': {file}.name, 'content': {file}.content, 'isBase64': true}}")
    if attached:
        inputs["attachments"] = f"[{', '.join(attached)}]"
        c.note("Attachments may have up to 1 MB each.")
    sender = literal_or_expression(a.value("fromAddress"))
    c.operation(
        a,
        "email",
        "send",
        inputs,
        f"mail:{host or 'exchange'}",
        f"mail_{host or 'exchange'}".replace(".", "_"),
        f"Sends mail through {host or 'the mail server'}" + (f" as {sender}" if sender else ""),
        label="Send a mail",
    )


# Databases

_PROVIDERS = re.compile(r"postgre|mysql|maria|sql ?server|sqloledb|sqlncli|mssql|^microsoft sql", re.IGNORECASE)
_NAME_FOLLOWS = re.compile(r"(?:from|into|update|join|table|by|exec|execute|database|schema|as)\s*$", re.IGNORECASE)


@rule("Database.connect")
def _connect(c: Converter, a: Action) -> None:
    provider = a.text("databaseProvider")
    place = "/".join(filter(None, (literal_or_expression(a.value(n)) for n in ("server", "instance", "database"))))
    if provider and not _PROVIDERS.search(provider):
        raise Untranslatable(f"there is no connector for {provider}")
    key = f"database:{place or session(a)}"
    name = c.need("CONNECTION", key, f"database_{place.rsplit('/', 1)[-1] or session(a)}",
                  f"SQL database {place}" + (f" ({provider})" if provider else ""))
    c.books[f"database:{session(a)}"] = Book(key, "", False, name)
    c.skip(f"Not needed: the connection '{name}' signs in.")


@rule("Database.disconnect")
def _disconnect(c: Converter, a: Action) -> None:
    c.skip("Not needed: connections are opened and closed by the connector.")


def statement(c: Converter, value: dict[str, Any]) -> tuple[str, dict[str, str]]:
    """An SQL statement with its values as parameters, so that data never becomes part of the statement."""
    if value.get("expression") is None:
        return literal(value), {}
    parts, terms = _parse(value["expression"]), []
    if len(parts) == 1:
        raise Untranslatable("the whole statement is put together at run time; write it here with parameters")
    template = ""
    for part in parts:
        if isinstance(part, str):
            template += part
        else:
            terms.append(c.translate.term(part))
            template += f"\ue000{len(terms) - 1}\ue001"
    parameters: dict[str, str] = {}
    marks = re.compile("\ue000(\\d+)\ue001")

    def parameter(source: str) -> str:
        name = next((n for n, s in parameters.items() if s == source), f"p{len(parameters) + 1}")
        parameters[name] = source
        return f":{name}"

    def quoted(match: re.Match[str]) -> str:
        inner = match[1].replace("''", "'")
        if not marks.search(inner):
            return match[0]
        pieces = [terms[int(p)].text() if i % 2 else quote(p) for i, p in enumerate(marks.split(inner)) if i % 2 or p]
        return parameter(" + ".join(pieces))

    template = re.sub(r"'((?:[^']|'')*)'", quoted, template)
    for match in marks.finditer(template):
        if _NAME_FOLLOWS.search(template[:match.start()]) or re.search(r"[\w\"\[.]$", template[:match.start()]):
            raise Untranslatable("the name of a table or column comes from a variable; write a statement for each")
    return marks.sub(lambda m: parameter(terms[int(m[1])].source), template), parameters


@rule("Database.insertUpdateDelete", "Database.exportToDataTable", "Database.sqlQuery")
def _sql(c: Converter, a: Action) -> None:
    database = _book(c, a, "database")
    sql, parameters = statement(c, a.value("query"))
    inputs = {"statement": sql}
    if parameters:
        inputs["parameters"] = "{" + ", ".join(f"{quote(n)}: {s}" for n, s in parameters.items()) + "}"
    reads = a.command != "insertUpdateDelete"
    path = c.translate.file(a.value("filePath")) if a.flag("doExport") else ""
    if a.command == "exportToDataTable":
        c.target(a)
    c.operation(a, "sql", "query" if reads else "execute", inputs, database.path, database.variable, "SQL database",
                "database_result" if reads else "", "Query the database" if reads else "Change the database")
    node, rows = c.items[-1], f"{c.helper('database_result', DataType.OBJECT)}.rows" if reads else ""
    if a.command == "exportToDataTable":
        c.result(a, Term(rows, "ANY"))
    elif path:
        _files(c, a, "writeSheet", {"path": path, "rows": rows, "header": "true" if a.flag("withHeader") else "false",
                                    "append" if a.flag("appendTo") else "overwrite": "true"}, label="Write a CSV file")
    c._nodes[a.line] = node


__all__ = ["condition", "rule", "session", "statement", "title"]
