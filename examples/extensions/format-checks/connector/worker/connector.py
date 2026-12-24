"""Runs on workers. An extension uses the same contract as the connectors of the platform."""

from typing import Any

from studio_worker.connectors.sdk import Connector, ConnectorError, Session


class FormatChecks(Connector):
    key, version = "format-checks", 1
    host_settings = ()
    operations = ("iban", "luhn")
    repeatable = frozenset(operations)

    def test(self, session: Session) -> str:
        return "Ready. This connector works without a server."

    def iban(self, session: Session, number: str) -> dict[str, Any]:
        text = "".join(number.split()).upper()
        if len(text) > 34 or not text.isascii():
            raise ConnectorError("InvalidInput", "An IBAN has at most 34 letters and digits.")
        allowed = str(session.config.get("countries") or "").upper().split()
        shape = len(text) >= 15 and text[:2].isalpha() and text[2:4].isdigit() and text.isalnum()
        digits = "".join(str(int(c, 36)) for c in text[4:] + text[:4]) if shape else "0"
        valid = shape and int(digits) % 97 == 1 and (not allowed or text[:2] in allowed)
        session.note("Checked one IBAN")
        return {"valid": valid, "country": text[:2] if shape else "",
                "formatted": " ".join(text[i:i + 4] for i in range(0, len(text), 4))}

    def luhn(self, session: Session, number: str) -> dict[str, Any]:
        digits = [int(c) for c in number if c.isdigit()]
        if not digits or len(digits) > 40:
            raise ConnectorError("InvalidInput", "The number has to have 1 to 40 digits.")
        doubled = [d if i % 2 == 0 else sum(divmod(2 * d, 10)) for i, d in enumerate(reversed(digits))]
        return {"valid": len(digits) > 1 and sum(doubled) % 10 == 0}


CONNECTOR = FormatChecks()
