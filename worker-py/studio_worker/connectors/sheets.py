"""Tables in Excel and CSV files: what the files connector reads and writes. No program is started:
macros do not run, and formulas have the values Excel last saved."""

import csv
import io
import re
import zipfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from datetime import date, datetime, time, timedelta
from typing import Any

import openpyxl
from openpyxl.cell.cell import Cell
from openpyxl.utils import column_index_from_string, get_column_letter

from studio_worker.connectors.sdk import ConnectorError

MAX_CELLS = 100_000
MAX_UNPACKED = 200 * 1024 * 1024
_ADDRESS = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,6})")
_FIXED = re.compile(r"(#,##)?0(\.0+)?")
# Drawings, charts, macros and pivot tables would be lost or damaged when the file is written.
_FRAGILE = re.compile(r"xl/(?:drawings/drawing|charts|media|pivotTables|vbaProject|embeddings|slicers)")


def is_csv(name: str) -> bool:
    return name.lower().endswith((".csv", ".txt", ".tsv"))


@contextmanager
def _readable(name: str) -> Iterator[None]:
    """Damaged workbooks make zipfile and openpyxl fail in many different ways."""
    try:
        yield
    except ConnectorError:
        raise
    except Exception as e:
        raise ConnectorError("InvalidFile", f"'{name}' cannot be read as an Excel file: "
                             f"{str(e)[:200] or type(e).__name__}") from None


def check_excel(content: bytes, name: str, writing: bool = False) -> None:
    """Refuses files that are not Excel workbooks, unpack to too much, or could not be written without loss."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            parts = archive.infolist()
    except (zipfile.BadZipFile, ValueError, NotImplementedError):
        raise ConnectorError("InvalidFile", f"'{name}' is not an Excel file (.xlsx). Older .xls files and files with a "
                             "password cannot be used.") from None
    if sum(p.file_size for p in parts) > MAX_UNPACKED:
        raise ConnectorError("InvalidFile", f"'{name}' is too large when unpacked.")
    if not any(p.filename.startswith("xl/") for p in parts):
        raise ConnectorError("InvalidFile", f"'{name}' is not an Excel file.")
    if writing and (lost := next((p.filename for p in parts if _FRAGILE.match(p.filename)), None)):
        raise ConnectorError("InvalidFile", f"'{name}' contains pictures, charts, macros or pivot tables ({lost}). "
                             "They would be lost, so the file is not changed. Write to a file without them.")


def _open(content: bytes, name: str, **options: Any) -> Any:
    with _readable(name):
        return openpyxl.load_workbook(io.BytesIO(content), **options)


def _sheet(workbook: Any, name: str, file: str) -> Any:
    if not name:
        return workbook.active or workbook.worksheets[0]
    if name not in workbook.sheetnames:
        raise ConnectorError("NotFound", f"'{file}' has no sheet '{name}'. It has: {', '.join(workbook.sheetnames)}.")
    return workbook[name]


# Reading


def value(raw: Any) -> Any:
    """A cell's value as JSON: numbers stay numbers, dates become ISO text."""
    match raw:
        case datetime():
            midnight = (raw.hour, raw.minute, raw.second, raw.microsecond) == (0, 0, 0, 0)
            return raw.date().isoformat() if midnight else raw.isoformat(timespec="seconds")
        case date() | time():
            return raw.isoformat()
        case timedelta():
            return raw.total_seconds()
        case bool() | int() | float() | str() | None:
            return raw
    return str(raw)


def shown(raw: Any, number_format: str = "General") -> str:
    """A cell's text as people see it: fixed decimals and percentages follow the cell's format."""
    if isinstance(raw, bool):
        return "TRUE" if raw else "FALSE"
    if isinstance(raw, int | float):
        percent = number_format.endswith("%")
        if match := _FIXED.fullmatch(number_format.removesuffix("%")):
            decimals = len(match[2] or ".") - 1
            text = f"{raw * 100 if percent else raw:{',' if match[1] else ''}.{decimals}f}"
            return text + ("%" if percent else "")
        return str(int(raw)) if float(raw).is_integer() else repr(raw)
    found = value(raw)
    return "" if found is None else str(found)


def read_table(content: bytes, name: str, sheet: str, header: bool, addresses: bool) -> dict[str, Any]:
    """``rows``: objects by column title, or by column letter without a header. ``cells``: the texts by address."""
    if is_csv(name):
        sheets, grid = [], [[(text, text) for text in line] for line in _csv_lines(content, name)]
    else:
        check_excel(content, name)
        workbook = _open(content, name, read_only=True, data_only=True)
        try:
            found = _sheet(workbook, sheet, name)
            sheets, grid = list(workbook.sheetnames), []
            total = 0
            with _readable(name):  # the cells are unpacked only now
                for line in found.iter_rows():
                    grid.append([(value(c.value), shown(c.value, c.number_format) if c.value is not None else "")
                                 for c in line])
                    total += len(line)
                    if total > MAX_CELLS:
                        raise ConnectorError("InvalidFile", f"The sheet has more than {MAX_CELLS} cells.")
        finally:
            workbook.close()
    while grid and all(raw in (None, "") for raw, _ in grid[-1]):
        grid.pop()
    width = max((i + 1 for line in grid for i, (raw, _) in enumerate(line) if raw not in (None, "")), default=0)
    result: dict[str, Any] = {"sheets": sheets}
    if addresses:
        result["cells"] = {f"{get_column_letter(x)}{y}": text for y, line in enumerate(grid, 1)
                           for x, (_, text) in enumerate(line[:width], 1) if text}
    plain = [[raw for raw, _ in line[:width]] + [None] * (width - len(line)) for line in grid]
    titles = _titles(plain[0]) if header and plain else [get_column_letter(i) for i in range(1, width + 1)]
    result["columns"] = titles
    result["rows"] = [dict(zip(titles, line, strict=True)) for line in plain[1 if header else 0:]]
    result["count"] = len(result["rows"])
    return result


def _titles(line: list[Any]) -> list[str]:
    """Every column needs a different title; empty ones get their letter, repeated ones a number."""
    titles: list[str] = []
    for i, raw in enumerate(line, 1):
        title = text = str(raw).strip() if raw not in (None, "") else get_column_letter(i)
        number = 2
        while title in titles:
            title, number = f"{text} {number}", number + 1
        titles.append(title)
    return titles


def _csv_lines(content: bytes, name: str) -> Iterator[list[str]]:
    text = ""
    for encoding in ("utf-8-sig", "cp1252"):
        with suppress(UnicodeDecodeError):
            text = content.decode(encoding)
            break
    first = text.partition("\n")[0]
    delimiter = max(",;\t|", key=first.count)
    total = 0
    try:
        for line in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            total += len(line)
            if total > MAX_CELLS:
                raise ConnectorError("InvalidFile", f"'{name}' has more than {MAX_CELLS} values.")
            yield line
    except csv.Error as e:
        raise ConnectorError("InvalidFile", f"'{name}' cannot be read as CSV: {e}") from None


# Writing


def _place(address: str) -> tuple[int, int]:
    """Row and column of an address such as B7."""
    match = _ADDRESS.fullmatch(address.strip().upper())
    if not match:
        raise ConnectorError("InvalidInput", f"'{address[:20]}' is not a cell such as B7.")
    return int(match[2]), column_index_from_string(match[1])


def _lines(rows: list[Any], header: bool, columns: list[str] | None) -> list[list[Any]]:
    """Objects become lines with the given columns, or with all in the order in which each name appears first."""
    if not all(isinstance(r, dict) for r in rows) and not all(isinstance(r, list) for r in rows):
        raise ConnectorError("InvalidInput", "The rows must be all objects or all lists.")
    if columns is not None and not all(isinstance(c, str) for c in columns):
        raise ConnectorError("InvalidInput", "The columns must be a list of names.")
    if not rows or isinstance(rows[0], list):
        return [*([columns] if header and columns else []), *(list(r) for r in rows)]
    names = columns or list(dict.fromkeys(name for row in rows for name in row))
    return [*([names] if header else []), *([row.get(n) for n in names] for row in rows)]


def _write(cell: Cell, raw: Any) -> None:
    if isinstance(raw, dict | list):
        raise ConnectorError("InvalidInput", "A cell can hold text, a number or true/false, but no list or object.")
    cell.value = raw
    if isinstance(raw, str) and cell.data_type == "f":
        cell.data_type = "s"  # data never becomes a formula


def _workbook(content: bytes | None, name: str, sheet: str) -> tuple[Any, Any]:
    if content is None:
        workbook = openpyxl.Workbook()
        first = workbook.worksheets[0]
        first.title = sheet[:31] or first.title
        return workbook, first
    check_excel(content, name, writing=True)
    workbook = _open(content, name)
    return workbook, workbook.create_sheet(sheet[:31]) if sheet and sheet not in workbook.sheetnames else _sheet(
        workbook, sheet, name)


def _saved(workbook: Any) -> bytes:
    target = io.BytesIO()
    workbook.save(target)
    return target.getvalue()


def write_table(content: bytes | None, name: str, sheet: str, rows: list[Any], header: bool, append: bool,
                start: str, columns: list[str] | None = None) -> tuple[bytes, int]:
    """The new content of the file and the number of rows written. ``content``: the existing file."""
    if is_csv(name):
        old = content if append and content else b""
        text = io.StringIO(newline="")
        csv.writer(text).writerows(["" if v is None else v for v in line]
                                    for line in _lines(rows, header and not old, columns))
        if old and not old.endswith(b"\n"):
            old += b"\r\n"
        return (old or "\ufeff".encode()) + text.getvalue().encode(), len(rows)
    workbook, target = _workbook(content, name, sheet)
    empty = target.max_row == 1 and target.max_column == 1 and target["A1"].value is None
    lines = _lines(rows, header and (not append or empty), columns)
    if sum(map(len, lines)) > MAX_CELLS:
        raise ConnectorError("InvalidInput", f"At most {MAX_CELLS} cells can be written at once.")
    top, left = _place(start) if start else (1, 1)
    if append and not empty:
        top = target.max_row + 1
    for y, line in enumerate(lines, top):
        for x, raw in enumerate(line, left):
            _write(target.cell(y, x), raw)
    return _saved(workbook), len(rows)


def write_cells(content: bytes | None, name: str, sheet: str, cells: Iterable[tuple[str, Any]]) -> bytes:
    if is_csv(name):
        raise ConnectorError("InvalidInput", "Single cells can be written to Excel files only.")
    workbook, target = _workbook(content, name, sheet)
    for address, raw in cells:
        row, column = _place(address)
        _write(target.cell(row, column), raw)
    return _saved(workbook)
