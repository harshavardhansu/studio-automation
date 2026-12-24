"""Makes documents for the tests: small PDF files, and scans of them."""

import io
import random

import pypdfium2
from PIL import Image, ImageChops

Text = tuple[float, float, str]


def pdf(*pages: list[Text], size: float = 11, turned: int = 0, sideways: bool = False, locked: bool = False) -> bytes:
    """Pages of texts at (x, y) from the top left, in points, on A4. ``turned``: shown lying on its side.
    ``sideways``: stored lying on its side, but shown upright."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 "
                            b"/BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    kids = []
    for texts in pages:
        drawn = b"".join(b"BT /F1 %g Tf %s Tm (%s) Tj ET\n" % (
            size, b"0 1 -1 0 %g %g" % (y, x) if sideways else b"1 0 0 1 %g %g" % (x, 842 - y), _escaped(t))
            for x, y, t in texts)
        objects.append(b"<< /Length %d >>\nstream\n%sendstream" % (len(drawn), drawn))
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s] /Rotate %d /Contents %d 0 R "
                       b"/Resources << /Font << /F1 3 0 R >> >> >>" % (
                           b"842 595" if sideways else b"595 842", 90 if sideways else turned, len(objects)))
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(kids))
    out, offsets = io.BytesIO(b"%PDF-1.4\n"), []
    out.seek(0, 2)
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n%s\nendobj\n" % (number, body))
    start = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out.write(b"".join(b"%010d 00000 n \n" % o for o in offsets))
    lock = b" /Encrypt << /Filter /Standard /V 1 /R 2 /O (%s) /U (%s) /P -4 >> /ID [(a) (a)]" % (b"x" * 32, b"y" * 32)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R%s >>\nstartxref\n%d\n%%%%EOF" % (
        len(objects) + 1, lock if locked else b"", start))
    return out.getvalue()


def _escaped(text: str) -> bytes:
    return text.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def scan(document: bytes, angle: float = 0.4, kind: str = "PNG", dpi: int = 200, noise: int = 12) -> bytes:
    """What a scanner makes of the first page: a slightly crooked, grainy picture."""
    image = pypdfium2.PdfDocument(document)[0].render(scale=dpi / 72, grayscale=True).to_pil()
    image = image.rotate(angle, expand=abs(angle) > 45, fillcolor=255, resample=Image.Resampling.BICUBIC)
    grain = random.Random(7)
    small = Image.new("L", (256, 256))
    small.putdata([grain.randrange(noise + 1) for _ in range(256 * 256)])
    pattern = Image.new("L", image.size)
    for x in range(0, image.width, 256):
        for y in range(0, image.height, 256):
            pattern.paste(small, (x, y))
    out = io.BytesIO()
    ImageChops.subtract(image, pattern).save(out, kind, dpi=(dpi, dpi))
    return out.getvalue()


INVOICE: list[Text] = [
    (50, 60, "Northwind Paper Ltd"), (50, 75, "12 Harbour Road, Bristol"), (430, 60, "INVOICE"),
    (50, 130, "Invoice number:"), (150, 130, "NP-20417"), (330, 130, "Invoice date:"), (430, 130, "14 November 2026"),
    (50, 150, "Customer:"), (150, 150, "Contoso Trading"), (330, 150, "Purchase order:"), (430, 150, "PO-7781"),
    (50, 200, "Description"), (300, 200, "Quantity"), (390, 200, "Unit price"), (490, 200, "Amount"),
    (50, 220, "A4 paper, white, 80 g"), (330, 220, "40"), (415, 220, "12.00"), (500, 220, "480.00"),
    (50, 235, "in boxes of five packs"),
    (50, 255, "Delivery by van"), (336, 255, "1"), (415, 255, "25.50"), (505, 255, "25.50"),
    (390, 290, "Net"), (500, 290, "505.50"), (390, 305, "VAT 20%"), (500, 305, "101.10"),
    (390, 325, "Total due"), (450, 325, "GBP"), (500, 325, "606.60"),
    (50, 380, "Please pay within 30 days to our account.")]

KIND = {
    "key": "invoice", "keywords": ["invoice", "total due", "invoice number"], "decimalSeparator": ".",
    "dateOrder": "DMY",
    "fields": [
        {"name": "invoiceNumber", "type": "STRING", "captions": ["Invoice number", "Invoice no"],
         "pattern": r"[A-Z]{2}-\d{4,6}"},
        {"name": "invoiceDate", "type": "DATE", "captions": ["Invoice date"]},
        {"name": "customer", "type": "STRING", "captions": ["Customer"]},
        {"name": "purchaseOrder", "type": "STRING", "captions": ["Purchase order"], "pattern": r"PO-\d+"},
        {"name": "net", "type": "NUMBER", "captions": ["Net"]},
        {"name": "vat", "type": "NUMBER", "captions": ["VAT"]},
        {"name": "total", "type": "NUMBER", "captions": ["Total due", "Total"]},
        {"name": "iban", "type": "STRING", "captions": ["IBAN"], "pattern": r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}"}],
    "tables": [{"name": "items", "until": ["Net", "Total due"], "columns": [
        {"name": "description", "heading": "Description", "type": "STRING"},
        {"name": "quantity", "heading": "Quantity", "type": "NUMBER"},
        {"name": "price", "heading": "Unit price", "type": "NUMBER"},
        {"name": "amount", "heading": "Amount", "type": "NUMBER"}]}]}
EXPECTED = {"invoiceNumber": "NP-20417", "invoiceDate": "2026-11-14", "customer": "Contoso Trading",
            "purchaseOrder": "PO-7781", "net": 505.5, "vat": 101.1, "total": 606.6, "iban": None}
ITEMS = [{"description": "A4 paper, white, 80 g in boxes of five packs", "quantity": 40, "price": 12, "amount": 480},
         {"description": "Delivery by van", "quantity": 1, "price": 25.5, "amount": 25.5}]
