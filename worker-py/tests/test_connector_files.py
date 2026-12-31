"""Files, Excel and CSV on this machine, in a temporary folder."""

import base64
import io
import json
import os
import random
import zipfile
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference

from studio_worker import folders
from studio_worker.connectors import sheets
from studio_worker.connectors.files import FilesConnector
from studio_worker.connectors.sdk import ConnectorError, Session


@pytest.fixture
def box(tmp_path: Path) -> "Box":
    return Box(tmp_path)


class Box:
    """One allowed folder, another one that is not, and shortcuts."""

    def __init__(self, tmp_path: Path) -> None:
        self.home, self.root, self.outside = tmp_path / "home", tmp_path / "Work files", tmp_path / "private"
        self.root.mkdir()
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("secret")
        folders.allow(self.home, "work", str(self.root))
        self.connector = FilesConnector(lambda: folders.load(self.home), httpx.MockTransport(self.serve))
        self.config: dict[str, Any] = {"folder": "work", "downloadHosts": "files.test *.cdn.test"}

    def serve(self, request: httpx.Request) -> httpx.Response:
        match request.url.path:
            case "/moved":
                return httpx.Response(302, headers={"Location": "https://eu.cdn.test/data.bin"})
            case "/away":
                return httpx.Response(302, headers={"Location": "https://evil.test/data.bin"})
            case "/missing":
                return httpx.Response(404)
        return httpx.Response(200, content=b"data from " + request.url.host.encode())

    def do(self, operation: str, **inputs: Any) -> Any:
        self.session = Session(self.config, None, 30)
        return getattr(self.connector, operation)(self.session, **inputs)

    def fails(self, code: str, operation: str, **inputs: Any) -> str:
        with pytest.raises(ConnectorError) as failure:
            self.do(operation, **inputs)
        assert failure.value.code == code, failure.value
        assert not failure.value.unknown
        return str(failure.value)

    def excel(self, name: str, change: Any) -> None:
        workbook = openpyxl.Workbook()
        change(workbook)
        workbook.save(self.root / name)


def test_files_are_written_read_moved_and_deleted_within_the_folder(box: Box) -> None:
    assert "has 0 item(s)" in box.connector.test(Session(box.config, None, 30))
    assert box.do("createFolder", path="in/new") == {"path": "in/new", "created": True}
    assert box.do("createFolder", path="in/new")["created"] is False
    assert box.do("writeFile", path="in/a.txt", content="Grüße") == {"path": "in/a.txt", "sizeBytes": 7}
    assert "exists already" in box.fails("AlreadyExists", "writeFile", path="in/a.txt", content="x")
    box.do("writeFile", path="in/a.txt", content="!\n", append=True)
    assert box.do("readFile", path="in\\a.txt") == {"name": "a.txt", "content": "Grüße!\n", "sizeBytes": 9}
    # A full path is fine as long as it lies in the folder, also the way other tools write it.
    full = box.root / "in" / "a.txt"
    for path in (str(full), f"file:///{full.as_posix()}", f"file://{full}"):
        assert box.do("readFile", path=path)["content"] == "Grüße!\n"
    assert box.do("copyFile", path="in/a.txt", target="in/new") == {"path": "in/new/a.txt"}
    box.fails("AlreadyExists", "moveFile", path="in/a.txt", target="in/new")
    assert box.do("moveFile", path="in/a.txt", target="old/b.txt")["path"] == "old/b.txt"  # a new folder
    assert box.do("moveFile", path="old/b.txt", target="b.txt")["path"] == "b.txt"
    (box.root / "old").rmdir()
    assert box.do("fileInfo", path="in/a.txt")["exists"] is False
    found = box.do("listFiles")
    assert [(i["name"], i["isFolder"]) for i in found["items"]] == [("b.txt", False), ("in", True)]
    assert not found["more"]
    assert [i["path"] for i in box.do("listFiles", folder="in/new", pattern="*.TXT")["items"]] == ["in/new/a.txt"]
    assert box.do("deleteFile", path="b.txt") == {"deleted": True}
    box.fails("NotFound", "deleteFile", path="b.txt")
    box.fails("InvalidInput", "deleteFile", path="in")
    assert sorted(p.name for p in box.root.rglob("*")) == ["a.txt", "in", "new"]  # no temporary files are left


def test_nothing_outside_the_folder_can_be_reached(box: Box) -> None:
    secret = box.outside / "secret.txt"
    for path in ("../private/secret.txt", str(secret), "in/../../private/secret.txt", "C:/Windows/win.ini", "/etc/x"):
        box.fails("AccessDenied", "readFile", path=path)
    for path in ("a.txt:stream", "CON", "sub/nul.txt", "name.", "x\x00y"):
        box.fails("InvalidInput", "writeFile", path=path, content="x")
    try:
        os.symlink(box.outside, box.root / "link", target_is_directory=True)
    except OSError:
        pass  # needs a right on Windows; the junction below works without
    os.system(f'mklink /J "{box.root / "junction"}" "{box.outside}" >nul 2>&1')
    links = [p.name for p in box.root.iterdir()]
    assert "junction" in links or os.name != "nt"
    for link in links:
        box.fails("AccessDenied", "readFile", path=f"{link}/secret.txt")
        box.fails("AccessDenied", "writeFile", path=f"{link}/new.txt", content="x")
    assert [p.name for p in box.outside.iterdir()] == ["secret.txt"]


def test_only_the_owner_of_the_machine_opens_folders(box: Box) -> None:
    box.config["folder"] = "other"
    assert "studio-worker allow-folder other" in box.fails("FolderNotAllowed", "listFiles")
    folders.allow(box.home, "other", str(box.outside), read_only=True)
    assert box.do("readFile", path="secret.txt")["content"] == "secret"
    for operation, inputs in {"writeFile": {"path": "x", "content": "y"}, "deleteFile": {"path": "secret.txt"},
                              "createFolder": {"path": "x"}, "writeCells": {"path": "x.xlsx", "cells": {"A1": 1}},
                              "download": {"url": "https://files.test/x", "path": "x"}}.items():
        assert "may only be read" in box.fails("AccessDenied", operation, **inputs)
    assert folders.disallow(box.home, "other") and not folders.disallow(box.home, "other")
    for name, path in (("Bad Name", str(box.root)), ("a", "relative"), ("a", str(box.root / "none")),
                       ("a", box.root.anchor)):
        with pytest.raises(ValueError):
            folders.allow(box.home, name, path)


@pytest.mark.skipif(os.name != "nt", reason="Windows locks open files")
def test_a_file_that_is_open_elsewhere_is_not_damaged(box: Box) -> None:
    box.do("writeSheet", path="a.xlsx", rows=[[1]])
    before = (box.root / "a.xlsx").read_bytes()
    import msvcrt
    with (box.root / "a.xlsx").open("r+b") as held:
        msvcrt.locking(held.fileno(), msvcrt.LK_NBLCK, 1)
        message = box.fails("FileInUse", "writeCells", path="a.xlsx", cells={"A1": 2})
        assert "open in another program" in message
        held.seek(0)
        msvcrt.locking(held.fileno(), msvcrt.LK_UNLCK, 1)
    assert (box.root / "a.xlsx").read_bytes() == before


def test_downloads_come_only_from_named_servers(box: Box) -> None:
    assert box.do("download", url="https://files.test/a", path="a.bin") == {"path": "a.bin", "sizeBytes": 20}
    box.fails("AlreadyExists", "download", url="https://files.test/a", path="a.bin")
    box.do("download", url="https://files.test/moved", path="a.bin", overwrite=True)
    assert (box.root / "a.bin").read_bytes() == b"data from eu.cdn.test"
    assert "evil.test" in box.fails("HostNotAllowed", "download", url="https://files.test/away", path="b.bin")
    box.fails("HostNotAllowed", "download", url="https://other.test/a", path="b.bin")
    box.fails("DownloadFailed", "download", url="https://files.test/missing", path="b.bin")
    assert "https" in box.fails("InvalidInput", "download", url="http://files.test/a", path="b.bin")
    assert not (box.root / "b.bin").exists()


def orders(workbook: Any) -> None:
    sheet = workbook.active
    sheet.title = "Orders"
    for row in (["Order", "Amount", "Date", "Paid", "", "Amount"], ["A-1", 1200.5, date(2026, 3, 4), True, None, 7],
                ["A-2", 3, datetime(2026, 3, 5, 14, 30), False, "note", 0.256], [None] * 6):
        sheet.append(row)
    sheet["B2"].number_format, sheet["F3"].number_format = "#,##0.00", "0.0%"
    workbook.create_sheet("Empty")


def test_excel_tables_are_read_by_title_or_by_address(box: Box) -> None:
    box.excel("orders.xlsx", orders)
    table = box.do("readSheet", path="orders.xlsx", cells=True)
    assert table["columns"] == ["Order", "Amount", "Date", "Paid", "E", "Amount 2"] and table["count"] == 2
    assert table["rows"][0] == {"Order": "A-1", "Amount": 1200.5, "Date": "2026-03-04", "Paid": True, "E": None,
                                "Amount 2": 7}
    assert table["rows"][1]["Date"] == "2026-03-05T14:30:00"
    assert {a: table["cells"][a] for a in ("A1", "B2", "B3", "C2", "D2", "F3")} == {
        "A1": "Order", "B2": "1,200.50", "B3": "3", "C2": "2026-03-04", "D2": "TRUE", "F3": "25.6%"}
    assert "E2" not in table["cells"] and table["sheets"] == ["Orders", "Empty"]
    lists = box.do("readSheet", path="orders.xlsx", header=False)
    assert lists["rows"][1]["A"] == "A-1" and lists["rows"][1]["B"] == 1200.5 and lists["columns"][:2] == ["A", "B"]
    assert box.do("readSheet", path="orders.xlsx", sheet="Empty") == {
        "sheets": ["Orders", "Empty"], "columns": [], "rows": [], "count": 0}
    content = base64.b64encode((box.root / "orders.xlsx").read_bytes()).decode()
    assert box.do("readSheet", content=content)["count"] == 2
    assert "It has: Orders, Empty" in box.fails("NotFound", "readSheet", path="orders.xlsx", sheet="Order")
    box.fails("InvalidInput", "readSheet")
    json.dumps(table)


def test_tables_are_created_appended_and_changed(box: Box) -> None:
    rows = [{"name": "Ann", "sum": 5}, {"name": "=1+1", "city": "Rome"}]
    assert box.do("writeSheet", path="new.xlsx", rows=rows, sheet="People") == {"path": "new.xlsx", "count": 2}
    box.do("writeSheet", path="new.xlsx", rows=[{"name": "Bob", "sum": 1.5}], append=True)
    box.do("writeCells", path="new.xlsx", cells={"d1": "Checked", "D2": True})
    box.do("writeSheet", path="new.xlsx", rows=[["x", 1]], sheet="More", startCell="B2")
    read = openpyxl.load_workbook(box.root / "new.xlsx")
    assert [[c.value for c in r] for r in read["People"].iter_rows()] == [
        ["name", "sum", "city", "Checked"], ["Ann", 5, None, True], ["=1+1", None, "Rome", None],
        ["Bob", 1.5, None, None]]
    assert read["People"]["A3"].data_type == "s", "text from outside must not become a formula"
    assert read["More"]["B2"].value == "x" and read["More"]["C2"].value == 1
    box.do("writeSheet", path="new.xlsx", rows=[[1]], overwrite=True)
    assert openpyxl.load_workbook(box.root / "new.xlsx").sheetnames == ["Sheet"]
    # The order of the columns in objects is not kept on the way, so it can be given.
    box.do("writeSheet", path="ordered.xlsx", rows=[{"a": 1, "b": 2, "c": 3}, {"c": 4}], columns=["c", "a"])
    box.do("writeSheet", path="ordered.xlsx", rows=[{"a": 5, "c": 6}], columns=["c", "a"], append=True)
    assert [[c.value for c in r] for r in openpyxl.load_workbook(box.root / "ordered.xlsx").active.iter_rows()] == [
        ["c", "a"], [3, 1], [4, None], [6, 5]]
    box.do("writeSheet", path="empty.csv", rows=[], columns=["a", "b"])
    assert (box.root / "empty.csv").read_bytes().decode("utf-8-sig") == "a,b\r\n"
    box.fails("InvalidInput", "writeSheet", path="ordered.xlsx", rows=[{"a": 1}], columns=[1])
    box.fails("InvalidInput", "writeSheet", path="new.xlsx", rows=[[{"a": 1}]])
    box.fails("InvalidInput", "writeSheet", path="new.xlsx", rows=[[1], {"a": 1}])
    box.fails("InvalidInput", "writeCells", path="new.xlsx", cells={"1A": 1})


def test_csv_files_follow_their_own_separator(box: Box) -> None:
    (box.root / "eu.csv").write_bytes("Name;Betrag\r\nMüller;1,5\r\n\"A;B\";2\r\n".encode("cp1252"))
    assert box.do("readSheet", path="eu.csv")["rows"] == [
        {"Name": "Müller", "Betrag": "1,5"}, {"Name": "A;B", "Betrag": "2"}]
    box.do("writeSheet", path="out.csv", rows=[{"a": "x,y", "b": 1}])
    box.fails("AlreadyExists", "writeSheet", path="out.csv", rows=[{"a": 1}])
    box.do("writeSheet", path="out.csv", rows=[{"a": "é", "b": None}], append=True)
    assert (box.root / "out.csv").read_bytes().decode("utf-8-sig") == 'a,b\r\n"x,y",1\r\né,\r\n'
    assert box.do("readSheet", path="out.csv", cells=True)["cells"]["A3"] == "é"
    box.fails("InvalidInput", "writeCells", path="out.csv", cells={"A1": 1})


def test_harmful_and_fragile_files_are_refused(box: Box) -> None:
    (box.root / "text.xlsx").write_text("not excel")
    assert "not an Excel file" in box.fails("InvalidFile", "readSheet", path="text.xlsx")
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", b"0" * (210 * 1024 * 1024))
    (box.root / "bomb.xlsx").write_bytes(bomb.getvalue())
    assert "too large" in box.fails("InvalidFile", "readSheet", path="bomb.xlsx")
    laughs = io.BytesIO()
    with zipfile.ZipFile(laughs, "w") as archive:
        archive.writestr("xl/workbook.xml", "<x/>")
        archive.writestr("[Content_Types].xml", '<!DOCTYPE x [<!ENTITY a "ha"><!ENTITY b "&a;&a;">]><x>&b;</x>')
    (box.root / "laughs.xlsx").write_bytes(laughs.getvalue())
    box.fails("InvalidFile", "readSheet", path="laughs.xlsx")

    def chart(workbook: Any) -> None:
        for i in range(1, 4):
            workbook.active.append([i, i * 2])
        bars = BarChart()
        bars.add_data(Reference(workbook.active, min_col=2, min_row=1, max_row=3))
        workbook.active.add_chart(bars, "D1")

    box.excel("chart.xlsx", chart)
    assert box.do("readSheet", path="chart.xlsx", header=False)["count"] == 3
    before = (box.root / "chart.xlsx").read_bytes()
    assert "They would be lost" in box.fails("InvalidFile", "writeCells", path="chart.xlsx", cells={"A1": 5})
    assert (box.root / "chart.xlsx").read_bytes() == before


def test_every_kind_of_damage_to_a_table_gives_a_clear_error() -> None:
    """Any other error would count as an unclear outcome, and somebody would have to look at it."""
    workbook, saved, chance = openpyxl.Workbook(), io.BytesIO(), random.Random(7)
    for n in range(30):
        workbook.active.append([f"Item {n}", n * 1.5, date(2026, 12, 1)])
    workbook.save(saved)
    refused = 0
    for _ in range(250):
        damaged = bytearray(saved.getvalue())
        for _ in range(chance.choice((1, 5, 60))):
            damaged[chance.randrange(len(damaged))] = chance.randrange(256)
        with suppress(ConnectorError):
            sheets.read_table(bytes(damaged), "a.xlsx", "", header=True, addresses=True)
            sheets.write_cells(bytes(damaged), "a.xlsx", "", [("B2", 5)])
            refused -= 1
        refused += 1
    assert 20 < refused < 250
