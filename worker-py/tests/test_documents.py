"""Reading documents: made PDF files and scans of them, and files that try to do harm."""

import hashlib
import io
import struct
import time
import zlib
from typing import Any

import pytest

from studio_worker import documents
from studio_worker.control_plane import ApiError
from studio_worker.results import Context, Result
from tests.paper import EXPECTED, INVOICE, ITEMS, KIND, Text, pdf, scan

ORDER = {"key": "order", "keywords": ["purchase order", "ship to", "order number"], "fields": []}


def run(content: bytes, media_type: str = "application/pdf", kinds: list[dict[str, Any]] | None = None,
        decided: bool = False, cancelled: bool = False, seconds: float = 60, sha256: str | None = None) -> Result:
    return documents.run({"type": "document", "mediaType": media_type, "types": kinds or [KIND], "decided": decided,
                          "sha256": sha256 or hashlib.sha256(content).hexdigest(), "timeoutSeconds": seconds},
                         Context(lambda: cancelled, lambda: pytest.fail("no credential"), lambda: content))


def needs_text_recognition() -> None:
    try:
        from winrt.windows.media.ocr import OcrEngine
    except ImportError:
        pytest.skip("Windows' text recognition is not available")
    if OcrEngine.try_create_from_user_profile_languages() is None:
        pytest.skip("Windows has no text recognition for the installed languages")


def kind(*fields: dict[str, Any], tables: list[dict[str, Any]] | None = None, **more: Any) -> dict[str, Any]:
    return {"key": "test", "keywords": [], "fields": list(fields), "tables": tables or [], **more}


def fields(*texts: Text, using: dict[str, Any]) -> dict[str, Any]:
    result = run(pdf(list(texts)), kinds=[using], decided=True)
    assert result.succeeded, result.error_message
    found: dict[str, Any] = result.outputs["fields"]
    return found


@pytest.mark.parametrize("sideways", [False, True])
def test_a_pdf_with_text(sideways: bool) -> None:
    result = run(pdf(INVOICE, sideways=sideways))
    assert result.succeeded, result.error_message
    out = result.outputs
    assert (out["type"], out["scores"]) == ("invoice", {"invoice": 1.0})
    assert {name: f["value"] for name, f in out["fields"].items()} == EXPECTED
    assert out["tables"]["items"] == {"rows": ITEMS, "page": 1, "confidence": 1.0, "reasons": []}
    total = out["fields"]["total"]
    assert (total["written"], total["page"], total["confidence"], total["found"]) == ("606.60", 1, 1.0, "CAPTION")
    left, top, right, bottom = total["box"]
    assert 0.83 < left < right < 0.92 and 0.36 < top < bottom < 0.4
    assert out["fields"]["iban"]["confidence"] == 0
    assert out["pages"] == [{"number": 1, "width": 595, "height": 842, "scanned": False}]
    assert [w[:2] for w in out["words"][:3]] == [[1, "Northwind"], [1, "Paper"], [1, "Ltd"]]
    assert next(w[2:] for w in out["words"] if w[1] == "606.60") == total["box"]
    assert "Total due GBP   606.60" in out["text"]
    assert [(e.kind, e.name) for e in result.evidence] == [("SCREENSHOT", "page-1")]
    assert result.evidence[0].content.startswith(b"\x89PNG") and "7 of 8 values" in result.log[3]
    assert not any("606.60" in line or "Contoso" in line for line in result.log)


@pytest.mark.parametrize(("name", "content", "media_type"), [
    ("slightly crooked", scan(pdf(INVOICE)), "image/png"),
    ("one degree", scan(pdf(INVOICE), 1.0), "image/tiff"),
    ("three degrees", scan(pdf(INVOICE), -3), "image/png"),
    ("on its side", scan(pdf(INVOICE), 90.5, "JPEG"), "image/jpeg"),
    ("on its head", scan(pdf(INVOICE), 180), "image/png"),
    ("coarse", scan(pdf(INVOICE), 0.3, "JPEG", 120), "image/jpeg"),
    ("a PDF that lies on its side", pdf(INVOICE, turned=90), "application/pdf")], ids=lambda v: v if isinstance(
        v, str) and "/" not in v else "")
def test_scans(name: str, content: bytes, media_type: str) -> None:
    needs_text_recognition()
    if media_type == "image/tiff":
        content = scan(pdf(INVOICE), 1.0, "TIFF")
    result = run(content, media_type)
    assert result.succeeded, result.error_message
    assert {n: f["value"] for n, f in result.outputs["fields"].items()} == EXPECTED, (name, result.outputs["text"])
    assert result.outputs["tables"]["items"]["rows"] == ITEMS, name
    total = result.outputs["fields"]["total"]
    assert total["confidence"] == 0.9 and total["reasons"] == ["Read from a scan."]
    assert result.outputs["pages"][0]["scanned"] is True


def test_the_kind_is_recognized_or_left_open() -> None:
    invoice = pdf(INVOICE)
    order = pdf([(50, 50, "Purchase order"), (50, 70, "Order number: 7"), (50, 90, "Ship to: X")])
    assert run(invoice, kinds=[ORDER, KIND]).outputs["type"] == "invoice"
    assert run(order, kinds=[ORDER, KIND]).outputs["type"] == "order"
    unclear = run(pdf([(50, 50, "Dear Sir or Madam, please find the documents attached.")]), kinds=[ORDER, KIND])
    assert (unclear.outputs["type"], unclear.outputs["fields"]) == (None, {})
    assert unclear.outputs["scores"] == {"order": 0.0, "invoice": 0.0} and unclear.succeeded


def test_deductions_are_explained() -> None:
    using = kind({"name": "total", "type": "NUMBER", "captions": ["Total"]},
                 {"name": "order", "type": "STRING", "captions": ["Order"], "pattern": r"PO-\d+"})
    found = fields((50, 50, "Total: 10.00"), (50, 70, "Total: 12.00"), (50, 90, "We refer to PO-1234 of May"),
                   using=using)
    assert found["total"]["value"] in (10, 12) and found["total"]["confidence"] == 0.6
    assert "other candidates" in found["total"]["reasons"][0]
    assert (found["order"]["value"], found["order"]["confidence"], found["order"]["found"]) == (
        "PO-1234", 0.8, "PATTERN")
    # The same value twice is no contradiction.
    twice = fields((50, 50, "Total: 10.00"), (50, 700, "Total 10.00 EUR"), using=using)
    assert (twice["total"]["value"], twice["total"]["confidence"]) == (10, 1.0)


def test_values_below_their_captions_and_other_notations() -> None:
    using = kind({"name": "number", "type": "STRING", "captions": ["Rechnung Nr."]},
                 {"name": "date", "type": "DATE", "captions": ["Datum"]},
                 {"name": "sum", "type": "NUMBER", "captions": ["Betrag"]}, decimalSeparator=",")
    found = fields((50, 50, "Rechnung Nr."), (200, 50, "Datum"), (350, 50, "Betrag"),
                   (50, 66, "4711/B"), (200, 66, "03.04.2026"), (350, 66, "1.234,50 EUR"), using=using)
    assert {n: f["value"] for n, f in found.items()} == {"number": "4711/B", "date": "2026-04-03", "sum": 1234.5}
    # A decimal comma is not silently taken for thousands.
    wrong = fields((50, 50, "Betrag: 12,50"), using={**using, "decimalSeparator": "."})
    assert wrong["sum"]["value"] is None


def test_a_table_goes_on_over_pages_and_marks_bad_cells() -> None:
    table = {"name": "rows", "until": ["Sum"], "columns": [
        {"name": "item", "heading": "Item", "type": "STRING"}, {"name": "price", "heading": "Price", "type": "NUMBER"}]}
    header: list[Text] = [(50, 60, "Item"), (300, 60, "Price")]
    first = [*header, *[(x, 80 + 15 * i, t) for i in range(40) for x, t in ((50, f"Thing {i}"), (300, f"{i}.00"))]]
    second = [*header, (50, 80, "Last"), (300, 80, "1O.50"), (50, 95, "Sum"), (300, 95, "790.50"),
              (50, 110, "Not a row"), (300, 110, "1.00")]
    result = run(pdf(first, second), kinds=[kind(tables=[table])], decided=True)
    found = result.outputs["tables"]["rows"]
    assert len(found["rows"]) == 41 and found["rows"][39] == {"item": "Thing 39", "price": 39}
    assert found["rows"][40] == {"item": "Last", "price": None}
    assert (found["confidence"], found["reasons"]) == (0.7, ["Row 41: '1O.50' is not a number."])
    assert [e.name for e in result.evidence] == ["page-1", "page-2"]
    missing = run(pdf(INVOICE), kinds=[kind(tables=[table])], decided=True).outputs["tables"]["rows"]
    assert (missing["rows"], missing["reasons"]) == ([], ["The table was not found."])


def bomb(side: int) -> bytes:
    """A small file that becomes a huge picture."""
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    packer, out = zlib.compressobj(9), io.BytesIO()
    for _ in range(side):
        out.write(packer.compress(bytes(side // 8 + 1)))
    out.write(packer.flush())
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 1, 0, 0, 0, 0))
            + chunk(b"IDAT", out.getvalue()) + chunk(b"IEND", b""))


@pytest.mark.parametrize(("content", "media_type", "code"), [
    (b"%PDF-1.7\nnonsense", "application/pdf", "DocumentUnreadable"),
    (pdf(INVOICE, locked=True), "application/pdf", "DocumentUnreadable"),
    (pdf(*[[(50, 50, "Text on a page")]] * 31), "application/pdf", "DocumentTooLong"),
    (b"\x89PNG\r\n\x1a\nnonsense", "image/png", "DocumentUnreadable"),
    (bomb(30_000), "image/png", "DocumentUnreadable"),
    # The content decides, not the name: a PNG is not opened as something else.
    (scan(pdf(INVOICE)), "image/jpeg", "DocumentUnreadable")])
def test_harmful_and_broken_files_end_with_an_explanation(content: bytes, media_type: str, code: str) -> None:
    begin = time.monotonic()
    result = run(content, media_type)
    assert (result.error_code, result.infrastructure_failure) == (code, False), result.error_message
    assert result.error_message and time.monotonic() - begin < 20


def test_patterns_cannot_hang_the_reader() -> None:
    for pattern in (r"(a|aa)+$", "("):
        spec = kind({"name": "x", "type": "STRING", "captions": [], "pattern": pattern})
        result = run(pdf([(50, 50, "a" * 60 + "!")]), kinds=[spec], decided=True)
        assert result.error_code == "InvalidDocumentType" and "cannot be used" in str(result.error_message)


def test_limits_cancellation_and_changed_files() -> None:
    assert run(pdf(INVOICE), seconds=0.01).error_code == "OperationTimeout"
    assert run(pdf(INVOICE), cancelled=True).error_code == "Cancelled"
    assert run(pdf(INVOICE), sha256="0" * 64).error_code == "DocumentUnavailable"

    def refused() -> bytes:
        raise ApiError(409, "The task is cancelled")

    gone = documents.run({"sha256": "", "mediaType": "", "types": [], "decided": False},
                         Context(lambda: False, lambda: pytest.fail("no credential"), refused))
    assert gone.error_code == "DocumentUnavailable" and "cancelled" in str(gone.error_message)


def test_a_damaged_page_is_named() -> None:
    result = run(pdf(INVOICE).replace(b"/Type /Page ", b"/Type /Pagx "))
    assert (result.error_code, result.error_message) == ("DocumentUnreadable", "Page 1 of the PDF is damaged.")
