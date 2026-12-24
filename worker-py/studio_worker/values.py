"""Reads numbers and dates as people write them. Shared by document rules and the AI connector: a
model only copies what is written, and this code converts it, so the conversion is always the same."""

import re
from datetime import date

NUMBER, DATE, TEXT = "NUMBER", "DATE", "STRING"
_CURRENCY = (r"(?:[€$£¥₹%]|(?:AED|AUD|BRL|CAD|CHF|CNY|CZK|DKK|EUR|GBP|HKD|HUF|ILS|INR|JPY|KRW|MXN|NOK|NZD|PLN|RON"
             r"|RUB|SAR|SEK|SGD|THB|TRY|USD|ZAR|Rs)\b\.?)")
_MONTHS = {name: number for number, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november",
     "december"), 1)}
_ISO = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})")
_NUMERIC = re.compile(r"(\d{1,4})\s?[-/.]\s?(\d{1,2})\s?[-/.]\s?(\d{2,4})")
_NAMED = re.compile(r"(?:(\d{1,2})(?:st|nd|rd|th)?[\s.,-]+([a-z]{3,9})|([a-z]{3,9})[\s.-]+(\d{1,2})(?:st|nd|rd|th)?)"
                    r"[\s.,-]+(\d{4}|\d{2})")


def number(text: str, decimal: str = ".") -> float | None:
    """``1,234.56``, ``EUR 99`` or ``(12.50)``. None when the text is not a number in this notation:
    ``12,50`` is one with a decimal comma only."""
    text = text.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2212", "-").strip()
    if negative := (text.startswith("(") and text.endswith(")")):
        text = text[1:-1].strip()
    text = re.sub(rf"^(-?)\s*{_CURRENCY}\s*(?=[-\d])", r"\1", text)
    text = re.sub(rf"(?<=[-\d])\s*{_CURRENCY}$", "", text)
    if re.fullmatch(r"-\s*.*|.*\d\s*-", text):
        negative, text = True, text.strip("- ")
    group = "[ '\u2019" + ("," if decimal == "." else ".") + "]"
    if not re.fullmatch(rf"(?:\d+|\d{{1,3}}(?:{group}\d{{2,3}})*{group}\d{{3}})(?:{re.escape(decimal)}\d+)?", text):
        return None
    value = float(re.sub(group, "", text).replace(decimal, "."))
    return -value if negative else value


def day(text: str, order: str = "DMY") -> str | None:
    """A date as ``2026-12-31``. ``order`` decides what 03/04/2026 means; the year first is always understood."""
    text = " ".join(text.lower().split())
    try:
        if found := _ISO.fullmatch(text):
            year, month, of_month = map(int, found.groups())
        elif found := _NUMERIC.fullmatch(text):
            parts = dict(zip(order, map(int, found.groups()), strict=True))
            year, month, of_month = parts["Y"], parts["M"], parts["D"]
        elif found := _NAMED.fullmatch(text):
            name = found[2] or found[3]
            month = next((n for full, n in _MONTHS.items() if full == name or full[:3] == name
                          or (name == "sept" and n == 9)), 0)
            year, of_month = int(found[5]), int(found[1] or found[4])
        else:
            return None
        return date(year + 2000 if year < 100 else year, month, of_month).isoformat()
    except ValueError:
        return None


def convert(kind: str, text: str, decimal: str = ".", order: str = "DMY") -> str | float | None:
    if kind == NUMBER:
        return number(text, decimal)
    return day(text, order) if kind == DATE else " ".join(text.split()) or None
