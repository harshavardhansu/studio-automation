"""Reads a document: its words with their places, which kind it is, and the values and tables wanted from
it (ADR-0015).

Runs as a program of its own, started by ``documents.py``: files come from outside, and a file that
makes a library crash, hang or fill the memory must not harm the worker. It takes a line of JSON and
the file from standard input and answers with JSON.

Everything is found by rules, so the same file always gives the same result. The confidence says how a
value was found, not how likely it is to be right; ``reasons`` explains every deduction.
"""

import asyncio
import base64
import ctypes
import difflib
import io
import json
import math
import re
import statistics
import sys
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pypdfium2
import pypdfium2.raw as pdfium
import regex
from PIL import Image, ImageOps

from studio_worker import values

MAX_PAGES = 30
MAX_TEXT = 200_000
MAX_WORDS = 8_000
_SCAN, _PATTERN_ONLY, _SIMILAR, _AMBIGUOUS, _BAD_CELL = 0.9, 0.8, 0.9, 0.6, 0.7
_TIDY = re.compile(r"[A-ZÀ-Þ]?[a-zß-ÿ]+|[A-ZÀ-Þ]{2,}|[\d.,/%-]*\d[\d.,/%-]*")
Image.MAX_IMAGE_PIXELS = 100_000_000
warnings.simplefilter("error", Image.DecompressionBombWarning)


class Unreadable(Exception):
    """``code`` is one of the activity's error codes; the message is shown to people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Word:
    """Measured in points from the top left of the page."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass
class Page:
    number: int
    width: float
    height: float
    lines: list[list[Word]]
    scanned: bool
    image: bytes

    def box(self, words: list[Word]) -> list[float]:
        """Where words stand, as fractions of the page: left, top, right, bottom."""
        return [round(v, 4) for v in (min(w.x0 for w in words) / self.width, min(w.y0 for w in words) / self.height,
                                      max(w.x1 for w in words) / self.width, max(w.y1 for w in words) / self.height)]


@dataclass(frozen=True)
class Found:
    value: Any
    written: str
    page: Page
    words: list[Word]
    how: str
    factor: float
    reasons: tuple[str, ...] = ()


# Opening files

def open_pages(content: bytes, media_type: str) -> list[Page]:
    if media_type == "application/pdf":
        return list(_pdf_pages(content))
    try:
        with Image.open(io.BytesIO(content), formats=[media_type.removeprefix("image/").upper()]) as image:
            count = getattr(image, "n_frames", 1)
            _check_count(count)
            pages = []
            for index in range(count):
                image.seek(index)
                dpi = float((image.info.get("dpi") or (0, 0))[0] or 0)
                pages.append(_scanned_page(index + 1, ImageOps.exif_transpose(image).convert("L"),
                                           dpi if 70 <= dpi <= 1200 else 200))
            return pages
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as e:
        raise Unreadable("DocumentUnreadable", f"The image could not be opened: {str(e)[:200]}") from None


def _check_count(count: int) -> None:
    if count > MAX_PAGES:
        raise Unreadable("DocumentTooLong", f"The document has {count} pages; at most {MAX_PAGES} can be read.")


def _pdf_pages(content: bytes) -> Iterator[Page]:
    try:
        pdf = pypdfium2.PdfDocument(content)
    except pypdfium2.PdfiumError as e:
        locked = "password" in str(e).lower()
        raise Unreadable("DocumentUnreadable", "The PDF is protected with a password." if locked else
                         "The file is not a readable PDF.") from None
    _check_count(len(pdf))
    for index in range(len(pdf)):
        try:
            page = pdf[index]
        except pypdfium2.PdfiumError:
            raise Unreadable("DocumentUnreadable", f"Page {index + 1} of the PDF is damaged.") from None
        width, height = page.get_size()
        if not (1 <= width <= 20_000 and 1 <= height <= 20_000):
            raise Unreadable("DocumentUnreadable", f"Page {index + 1} has an unusual size.")
        words = _pdf_words(page, width, height)
        # Text that runs up or down the page falls apart into single letters. Reading its picture solves that.
        upright = len(words) < 10 or sum(len(w.text) == 1 for w in words) < 0.6 * len(words)
        if sum(len(w.text) for w in words) < 10 or not upright:
            scale = min(300 / 72, 5000 / max(width, height))
            yield _scanned_page(index + 1, page.render(scale=scale, grayscale=True).to_pil(), 72 * scale)
            continue
        image = page.render(scale=min(110 / 72, 2500 / max(width, height)), grayscale=True).to_pil()
        yield Page(index + 1, width, height, _lines(words), False, _png(image))


def _pdf_words(page: pypdfium2.PdfPage, width: float, height: float) -> list[Word]:
    """The page's characters, joined to words where they touch. Positions are those of the page as shown."""
    text, words = page.get_textpage(), []
    current: list[tuple[str, float, float, float, float]] = []

    def finish() -> None:
        if current:
            words.append(Word("".join(c[0] for c in current), min(c[1] for c in current), min(c[2] for c in current),
                              max(c[3] for c in current), max(c[4] for c in current)))
            current.clear()

    size, x, y = 100_000, ctypes.c_int(), ctypes.c_int()
    for i in range(min(text.count_chars(), MAX_TEXT)):
        character = chr(pdfium.FPDFText_GetUnicode(text, i))
        if character.isspace() or not character.isprintable():
            finish()
            continue
        left, bottom, right, top = text.get_charbox(i, loose=True)
        corners = []
        for px, py in ((left, top), (right, bottom)):
            pdfium.FPDF_PageToDevice(page, 0, 0, size, size, 0, px, py, ctypes.byref(x), ctypes.byref(y))
            corners.append((x.value / size * width, y.value / size * height))
        x0, x1 = sorted(c[0] for c in corners)
        y0, y1 = sorted(c[1] for c in corners)
        if current:
            last = current[-1]
            apart = x0 - last[3] > 0.3 * (y1 - y0) or x0 < last[1] - 0.5 * (y1 - y0)
            if apart or abs((y0 + y1) - (last[2] + last[4])) > (y1 - y0):
                finish()
        current.append((character, x0, y0, x1, y1))
    finish()
    return words


def _scanned_page(number: int, image: Image.Image, dpi: float) -> Page:
    points = 72 / dpi

    def tidy(words: list[Word]) -> int:
        """Letters in words that look like words. A page on its side or head gives a jumble."""
        return sum(len(w.text) for w in words if _TIDY.fullmatch(w.text.strip(":;,.()")))

    words, angle = _recognize(image, points)
    if tidy(words) < 0.75 * sum(len(w.text) for w in words) or len(words) < 8:
        ways = [(image, words, angle)]
        for turn in (Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_270):
            turned = image.transpose(turn)
            ways.append((turned, *_recognize(turned, points)))
        image, words, angle = max(ways, key=lambda way: tidy(way[1]))
    if 0.2 < abs(angle) < 20:  # the ends of a crooked line would belong to different lines
        straight = image.rotate(angle, fillcolor=255, resample=Image.Resampling.BICUBIC)
        other, _ = _recognize(straight, points)
        if tidy(other) >= 0.9 * tidy(words):
            image, words = straight, other
    shown = image.copy()
    shown.thumbnail((1300, 1300))
    return Page(number, image.width * points, image.height * points, _lines(words), True, _png(shown))


def _png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.convert("L").save(out, "PNG", optimize=True)
    return out.getvalue()


def _recognize(image: Image.Image, points: float) -> tuple[list[Word], float]:
    """Reads a scan with the text recognition built into Windows, in the languages installed there. Also
    returns how far the text is turned clockwise, in degrees."""
    try:
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    except ImportError:
        raise Unreadable("ScanNotReadable", "This worker cannot read scans: Windows' text recognition is missing."
                         ) from None
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise Unreadable("ScanNotReadable", "This worker cannot read scans: Windows has no text recognition for the "
                         "installed languages.")
    # Small letters are read better when enlarged; the engine refuses very large images.
    scale = min(max(1.0, 2200 / max(image.size)), 9000 / max(image.size))
    if scale != 1:
        image = image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
    bitmap = io.BytesIO()
    image.convert("RGB").save(bitmap, "BMP")

    async def recognize() -> tuple[list[Word], float]:
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(bitmap.getvalue())
        await writer.store_async()
        writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        result = await engine.recognize_async(await decoder.get_software_bitmap_async())
        unit = points / scale
        lines = [[Word(w.text, r.x * unit, r.y * unit, (r.x + r.width) * unit, (r.y + r.height) * unit)
                  for w in line.words for r in [w.bounding_rect]] for line in result.lines]
        # Windows reports larger angles only. Small ones show in the slope of the lines.
        slopes = [((b.y0 + b.y1) - (a.y0 + a.y1)) / ((b.x0 + b.x1) - (a.x0 + a.x1))
                  for line in lines for a, b in [(line[0], line[-1])] if b.x1 - a.x0 > 8 * a.height]
        angle = result.text_angle or (math.degrees(math.atan(statistics.median(slopes))) if slopes else 0)
        return [w for line in lines for w in line], float(angle)

    return asyncio.run(recognize())


def _lines(words: list[Word]) -> list[list[Word]]:
    """Words side by side, from top to bottom and left to right."""
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.y0 + w.y1) / 2):
        middle = (word.y0 + word.y1) / 2
        for line in reversed(lines[-4:]):
            reference = max(line, key=lambda w: w.height)
            if abs(middle - (reference.y0 + reference.y1) / 2) < 0.5 * max(word.height, 0.6 * reference.height):
                line.append(word)
                break
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w.x0) for line in lines]


# Finding values

def _plain(text: str) -> str:
    return re.sub(r"[^\w%]+", "", text).casefold()


def _segments(line: list[Word]) -> list[list[Word]]:
    """Parts of a line with wide gaps between them."""
    parts: list[list[Word]] = []
    for word in line:
        if parts and word.x0 - parts[-1][-1].x1 <= 1.2 * max(word.height, parts[-1][-1].height):
            parts[-1].append(word)
        else:
            parts.append([word])
    return parts


def _caption_at(line: list[Word], start: int, caption: str, scanned: bool) -> tuple[int, bool] | None:
    """If the caption begins at a word: how many words it takes, and whether it is only similar."""
    joined = ""
    for count, word in enumerate(line[start:start + 12], 1):
        joined += _plain(word.text)
        if joined == caption:
            return count, False
        if len(joined) >= len(caption):
            break
    close = scanned and len(caption) >= 6 and abs(len(joined) - len(caption)) <= 2 and \
        difflib.SequenceMatcher(None, joined, caption).ratio() >= 0.85
    return (count, True) if close else None


class Finder:
    def __init__(self, pages: list[Page], kind: dict[str, Any]) -> None:
        self._pages, self._kind = pages, kind
        self._decimal, self._order = kind.get("decimalSeparator") or ".", kind.get("dateOrder") or "DMY"
        self._captions = {_plain(c) for f in kind.get("fields") or [] for c in f.get("captions") or []}

    def convert(self, kind: str, text: str) -> Any:
        return values.convert(kind, text, self._decimal, self._order)

    def field(self, spec: dict[str, Any]) -> dict[str, Any]:
        found = list(self._by_caption(spec)) or list(self._by_pattern(spec))
        if not found:
            return {"value": None, "written": "", "page": None, "box": None, "confidence": 0, "found": "",
                    "reasons": ["Not found in the document."]}
        best = max(found, key=lambda f: f.factor)
        confidence, reasons = best.factor, list(best.reasons)
        if best.page.scanned:
            confidence *= _SCAN
            reasons.append("Read from a scan.")
        others = list(dict.fromkeys(f.written for f in found if f.value != best.value))
        if others:
            confidence *= _AMBIGUOUS
            reasons.append(f"The document has other candidates: {', '.join(others[:3])}.")
        return {"value": best.value, "written": best.written, "page": best.page.number,
                "box": best.page.box(best.words), "confidence": round(confidence, 2), "found": best.how,
                "reasons": reasons}

    def _by_caption(self, spec: dict[str, Any]) -> Iterator[Found]:
        wanted = sorted({_plain(c) for c in spec.get("captions") or []} - {""}, key=len, reverse=True)
        for page in self._pages:
            for row, line in enumerate(page.lines):
                position = 0
                while position < len(line):
                    hit = next(((c, h) for c in wanted if (h := _caption_at(line, position, c, page.scanned))), None)
                    if hit is None:
                        position += 1
                        continue
                    count, similar = hit[1]
                    caption = line[position:position + count]
                    position += count
                    found = self._pick(spec, page, _segments(self._until_caption(line[position:], page)))
                    if found is None:
                        found = self._below(spec, page, row, caption)
                    if found:
                        yield Found(found[0], found[1], page, found[2], "CAPTION", _SIMILAR if similar else 1.0,
                                    ("Its caption was read as something similar.",) if similar else ())

    def _until_caption(self, words: list[Word], page: Page) -> list[Word]:
        for i in range(len(words)):
            if any(_caption_at(words, i, c, page.scanned) for c in self._captions):
                return words[:i]
        return words

    def _below(self, spec: dict[str, Any], page: Page, row: int, caption: list[Word]
               ) -> tuple[Any, str, list[Word]] | None:
        left, right, bottom = caption[0].x0, caption[-1].x1, max(w.y1 for w in caption)
        reach = 3 * max(w.height for w in caption)
        for line in page.lines[row + 1:row + 4]:
            if min(w.y0 for w in line) - bottom > reach:
                break
            under = [s for s in _segments(self._until_caption(line, page))
                     if s[0].x0 < right and s[-1].x1 > left]
            if under:
                return self._pick(spec, page, under[:1])
        return None

    def _pick(self, spec: dict[str, Any], page: Page, parts: list[list[Word]]) -> tuple[Any, str, list[Word]] | None:
        """The value in the parts of a line beside or below a caption."""
        kind = spec.get("type") or values.TEXT
        if pattern := spec.get("pattern"):
            for part in parts:
                if hit := self._match(pattern, kind, part):
                    return hit
            return None
        if kind == values.TEXT:
            text = " ".join(w.text for w in parts[0]).strip(" :") if parts else ""
            return (text, text, parts[0]) if text else None
        # The amount of a line such as "VAT 20 %   101.10" stands at its end.
        for part in reversed(parts) if kind == values.NUMBER else parts:
            for length in range(len(part), 0, -1):
                starts = range(len(part) - length, -1, -1) if kind == values.NUMBER else range(len(part) - length + 1)
                for start in starts:
                    words = part[start:start + length]
                    text = " ".join(w.text for w in words).strip(" :;")
                    if (value := self.convert(kind, text)) is not None:
                        return value, text, words
        return None

    def _match(self, pattern: str, kind: str, words: list[Word]) -> tuple[Any, str, list[Word]] | None:
        text, places = "", []
        for word in words:
            places.append((len(text), word))
            text += word.text + " "
        try:
            hit = regex.search(pattern, text[:500], timeout=1)
        except (regex.error, TimeoutError):
            raise Unreadable("InvalidDocumentType", f"The pattern '{pattern[:60]}' cannot be used.") from None
        if not hit:
            return None
        group = 1 if hit.re.groups else 0
        written = (hit.group(group) or "").strip()
        value = self.convert(kind, written) if written else None
        used = [w for at, w in places if at < hit.end(group) and at + len(w.text) > hit.start(group)]
        return (value, written, used) if value is not None and used else None

    def _by_pattern(self, spec: dict[str, Any]) -> Iterator[Found]:
        if not spec.get("pattern"):
            return
        reason = "Found by its pattern only, without a caption."
        for page in self._pages:
            for line in page.lines:
                if hit := self._match(spec["pattern"], spec.get("type") or values.TEXT, line):
                    yield Found(hit[0], hit[1], page, hit[2], "PATTERN", _PATTERN_ONLY, (reason,))

    # Tables

    def table(self, spec: dict[str, Any]) -> dict[str, Any]:
        columns, until = spec["columns"], {_plain(c) for c in spec.get("until") or []} - {""}
        rows: list[dict[str, Any]] = []
        reasons: list[str] = []
        first: Page | None = None
        for page in self._pages:
            header = next(((i, places) for i, line in enumerate(page.lines)
                           if (places := self._headings(line, columns, page.scanned))), None)
            if header is None:
                if first:
                    break  # the table does not go on
                continue
            first = first or page
            if self._rows(page, header[0], header[1], columns, until, rows, reasons):
                break
        if first is None:
            return {"rows": [], "page": None, "confidence": 0, "reasons": ["The table was not found."]}
        confidence = (_SCAN if first.scanned else 1.0) * (_BAD_CELL if reasons else 1.0)
        if first.scanned:
            reasons.append("Read from a scan.")
        return {"rows": rows, "page": first.number, "confidence": round(confidence, 2), "reasons": reasons}

    @staticmethod
    def _headings(line: list[Word], columns: list[dict[str, Any]], scanned: bool) -> list[tuple[float, float]] | None:
        """Where the headings stand, if the line has all of them in order."""
        places, position = [], 0
        for column in columns:
            heading = _plain(column["heading"])
            for start in range(position, len(line)):
                if hit := _caption_at(line, start, heading, scanned):
                    places.append((line[start].x0, line[start + hit[0] - 1].x1))
                    position = start + hit[0]
                    break
            else:
                return None
        return places

    def _rows(self, page: Page, header: int, places: list[tuple[float, float]], columns: list[dict[str, Any]],
              until: set[str], rows: list[dict[str, Any]], reasons: list[str]) -> bool:
        """Adds the rows below a header. True when the end of the table was seen."""
        typed = [c["name"] for c in columns if c.get("type") in (values.NUMBER, values.DATE)]
        last = max(w.y1 for w in page.lines[header])
        for line in page.lines[header + 1:]:
            top, height = min(w.y0 for w in line), max(w.height for w in line)
            if any(_caption_at(line, i, c, page.scanned) for i in range(len(line)) for c in until):
                return True
            if top - last > 4 * height:
                return True
            last = max(w.y1 for w in line)
            cells: dict[str, list[str]] = {c["name"]: [] for c in columns}
            for part in _segments(line):
                for word in part:
                    cells[columns[self._column(part, word, places)]["name"]].append(word.text)
            texts = {name: " ".join(parts) for name, parts in cells.items()}
            if rows and typed and not any(texts[name] for name in typed):
                # A longer description that goes on in the next line.
                for name, text in texts.items():
                    if text:
                        rows[-1][name] = f"{rows[-1][name] or ''} {text}".strip()
                continue
            row: dict[str, Any] = {}
            for column in columns:
                text = texts[column["name"]]
                row[column["name"]] = value = self.convert(column.get("type") or values.TEXT, text) if text else None
                if text and value is None:
                    reasons.append(f"Row {len(rows) + 1}: '{text[:40]}' is not a {column['type'].lower()}.")
            rows.append(row)
        return False

    @staticmethod
    def _column(part: list[Word], word: Word, places: list[tuple[float, float]]) -> int:
        """A part of the line belongs to the heading above it; one that spans several is divided by words."""
        def distance(x0: float, x1: float, place: tuple[float, float]) -> float:
            return max(place[0] - x1, x0 - place[1], 0)

        x0, x1 = part[0].x0, part[-1].x1
        above = [i for i, place in enumerate(places) if distance(x0, x1, place) == 0]
        if len(above) > 1:
            x0, x1 = word.x0, word.x1
        return min(range(len(places)), key=lambda i: (distance(x0, x1, places[i]), abs(
            (x0 + x1) / 2 - sum(places[i]) / 2)))


def classify(pages: list[Page], kinds: list[dict[str, Any]]) -> tuple[str | None, dict[str, float]]:
    """The kind most of whose keywords occur, if it is clearly ahead."""
    text = _plain(" ".join(w.text for p in pages for line in p.lines for w in line))
    scores = {}
    for kind in kinds:
        words = [w for w in map(_plain, kind.get("keywords") or []) if w]
        scores[kind["key"]] = round(sum(w in text for w in words) / len(words), 2) if words else 0.0
    ranked = sorted(scores.items(), key=lambda s: -s[1])
    clear = ranked and ranked[0][1] >= 0.5 and (len(ranked) == 1 or ranked[0][1] - ranked[1][1] >= 0.25)
    return (ranked[0][0] if clear else None), scores


def read(content: bytes, media_type: str, kinds: list[dict[str, Any]], decided: bool) -> dict[str, Any]:
    """``decided``: the only kind given is the right one."""
    pages = open_pages(content, media_type)
    chosen, scores = (kinds[0]["key"], {}) if decided else classify(pages, kinds)
    text = "\n\n".join("\n".join("   ".join(" ".join(w.text for w in s) for s in _segments(line)) for line in p.lines)
                       for p in pages)
    result: dict[str, Any] = {
        "type": chosen, "scores": scores, "text": text[:MAX_TEXT], "fields": {}, "tables": {},
        "pages": [{"number": p.number, "width": round(p.width), "height": round(p.height), "scanned": p.scanned}
                  for p in pages],
        # Where every word stands, so a value that a language model found can be shown on its page.
        "words": [[p.number, w.text, *p.box([w])] for p in pages for line in p.lines for w in line][:MAX_WORDS],
        "images": [base64.b64encode(p.image).decode() for p in pages]}
    if chosen:
        finder = Finder(pages, next(k for k in kinds if k["key"] == chosen))
        kind = next(k for k in kinds if k["key"] == chosen)
        result["fields"] = {f["name"]: finder.field(f) for f in kind.get("fields") or []}
        result["tables"] = {t["name"]: finder.table(t) for t in kind.get("tables") or []}
    return result


def main() -> None:
    header = json.loads(sys.stdin.buffer.readline())
    content = sys.stdin.buffer.read()
    try:
        result = read(content, header["mediaType"], header["types"], header["decided"])
    except Unreadable as e:
        result = {"error": {"code": e.code, "message": str(e)}}
    sys.stdout.buffer.write(json.dumps(result).encode())


if __name__ == "__main__":
    main()
