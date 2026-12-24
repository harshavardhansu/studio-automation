"""Numbers and dates as people write them."""

import pytest

from studio_worker.values import convert, day, number


@pytest.mark.parametrize(("text", "decimal", "value"), [
    ("1,234.56", ".", 1234.56), ("EUR 99", ".", 99), ("(12.50)", ".", -12.5), ("1.234.567,89", ",", 1234567.89),
    ("$ 1 234.5", ".", 1234.5), ("1'234.50 CHF", ".", 1234.5), ("12-", ".", -12), ("Rs. 1,23,456.78", ".", 123456.78),
    ("-€5.00", ".", -5), ("€-5", ".", -5), ("1.234", ".", 1.234), ("1.234", ",", 1234), ("19 %", ".", 19),
    ("\u22123.5", ".", -3.5), ("1\u00a0000,5 EUR", ",", 1000.5),
    # Not numbers in this notation. Guessing would turn 12,50 into 1250.
    ("12,50", ".", None), ("1,2,3", ".", None), ("abc", ".", None), ("INV-12", ".", None), ("", ".", None),
    ("12 or 13", ".", None), ("4711 AB", ".", None)])
def test_numbers(text: str, decimal: str, value: float | None) -> None:
    assert number(text, decimal) == value


@pytest.mark.parametrize(("text", "order", "value"), [
    ("2026-12-31", "DMY", "2026-12-31"), ("31.12.2026", "DMY", "2026-12-31"), ("03/04/26", "MDY", "2026-03-04"),
    ("03/04/26", "DMY", "2026-04-03"), ("1st March 2026", "DMY", "2026-03-01"), ("March 12, 2026", "DMY", "2026-03-12"),
    ("12-Mar-2026", "MDY", "2026-03-12"), ("Sept 3 2026", "DMY", "2026-09-03"), ("2026/1/5", "MDY", "2026-01-05"),
    ("12/25/2026", "DMY", None), ("30.02.2026", "DMY", None), ("May 2026", "DMY", None), ("soon", "DMY", None)])
def test_dates(text: str, order: str, value: str | None) -> None:
    assert day(text, order) == value


def test_text_is_only_tidied() -> None:
    assert (convert("STRING", "  Acme \n Ltd "), convert("STRING", " ")) == ("Acme Ltd", None)
