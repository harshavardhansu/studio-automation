"""Mail servers with user name and password: SMTP to send, IMAP to read and file."""

import base64
import imaplib
import re
import smtplib
import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import date
from email import message_from_bytes, policy
from email.errors import MessageError
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parseaddr
from html.parser import HTMLParser
from typing import Any

from studio_worker.connectors.sdk import Connector, ConnectorError, Session, decode_base64

MAX_RECIPIENTS = 100
MAX_ATTACHMENTS = 20
MAX_MESSAGE_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARACTERS = 50_000
MAX_COMPARED = 1000
_ADDRESS = re.compile(r"[^\s@<>,;:\"\\()\[\]]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")
_FILE_NAME = re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,150}")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class EmailConnector(Connector):
    key, version = "email", 1
    host_settings = ("smtpHost", "imapHost")
    operations = ("send", "search", "markRead", "move")
    repeatable = frozenset(["search", "markRead"])

    def test(self, session: Session) -> str:
        with self._smtp(session) as smtp:
            smtp.noop()
        if not session.config.get("imapHost"):
            return "Signed in to the SMTP server. No IMAP server is set, so mail cannot be read."
        with self._imap(session) as imap:
            count = _select(imap, "INBOX", True)[1]
        return f"Signed in to the SMTP and IMAP servers. INBOX has {count} message(s)."

    # Sending

    def send(self, session: Session, to: list[Any], subject: str, text: str, cc: list[Any] | None = None,
             bcc: list[Any] | None = None, html: str | None = None, attachments: list[Any] | None = None
             ) -> dict[str, Any]:
        visible = {"To": _addresses("To", to), "Cc": _addresses("Cc", cc or [])}
        recipients = list(dict.fromkeys([*visible["To"], *visible["Cc"], *_addresses("Bcc", bcc or [])]))
        if not recipients or len(recipients) > MAX_RECIPIENTS:
            raise ConnectorError("InvalidInput", f"A message needs 1 to {MAX_RECIPIENTS} recipients.")
        check_domains(session, recipients)
        sender = parseaddr(session.config["fromAddress"])[1]
        message = _compose(session.config["fromAddress"], visible, subject, text, html, attachments or [])
        content = message.as_bytes(policy=policy.SMTP)
        if len(content) > MAX_MESSAGE_BYTES:
            raise ConnectorError("InvalidInput", "The message is larger than 10 MB.")
        session.note(f"Message {message['Message-ID']} to {len(recipients)} recipient(s), {len(content)} bytes, "
                     f"{len(attachments or [])} attachment(s)")
        with self._smtp(session) as smtp:
            try:
                code, answer = smtp.mail(sender)
                if code != 250:
                    raise ConnectorError("MailError", f"The server refused the sender: {_text(answer)}")
                for recipient in recipients:
                    code, answer = smtp.rcpt(recipient)
                    if code not in (250, 251):
                        # Nothing has been sent yet; leaving now cancels the message for everybody.
                        raise ConnectorError("RecipientRefused", f"The server refused {recipient}: {_text(answer)} "
                                             "Nothing was sent.")
            except (smtplib.SMTPException, OSError) as e:
                raise ConnectorError("MailError", f"{_text(e)} Nothing was sent.") from None
            try:
                code, answer = smtp.data(content)
            except smtplib.SMTPDataError as e:  # refused before the content
                raise ConnectorError("MailError", f"The server refused the message: {_text(e.smtp_error)}") from None
            except (smtplib.SMTPException, OSError) as e:
                raise ConnectorError("MailError", f"The server did not confirm the message: {_text(e)}",
                                     unknown=True) from None
            if code != 250:
                raise ConnectorError("MailError", f"The server refused the message: {_text(answer)}")
            session.note(f"Accepted by the server: {_text(answer)}")
        return {"messageId": str(message["Message-ID"]), "recipients": len(recipients)}

    @contextmanager
    def _smtp(self, session: Session) -> Iterator[smtplib.SMTP]:
        config, context = session.config, session.tls("smtpSecurity", "smtpHost")
        host, implicit = config["smtpHost"], config["smtpSecurity"] == "tls"
        port = config.get("smtpPort") or (465 if implicit else 587)
        smtp: smtplib.SMTP | None = None
        try:
            if implicit:
                smtp = smtplib.SMTP_SSL(host, port, timeout=session.timeout, context=context)
            else:
                smtp = smtplib.SMTP(host, port, timeout=session.timeout)
                if context:
                    smtp.starttls(context=context)
            smtp.login(session.secret("username"), session.secret("password"))
        except (smtplib.SMTPException, OSError, ValueError) as e:
            if smtp:
                smtp.close()
            raise _not_connected("SMTP", e) from None
        try:
            yield smtp
        finally:
            with suppress(smtplib.SMTPException, OSError):
                smtp.quit()
            smtp.close()

    # Mailbox

    def search(self, session: Session, folder: str = "INBOX", unreadOnly: bool = False, sender: str = "",
               subject: str = "", since: str = "", limit: int = 20) -> dict[str, Any]:
        criteria: list[tuple[str, str]] = [("UNSEEN", "")] if unreadOnly else [("ALL", "")]
        texts = [(name, value) for name, value in (("FROM", sender), ("SUBJECT", subject)) if value]
        criteria += [t for t in texts if t[1].isascii()]
        # Servers disagree about searching other letters, so the worker compares those itself.
        compare = [t for t in texts if not t[1].isascii()]
        if since:
            try:
                day = date.fromisoformat(since[:10])
            except ValueError:
                raise ConnectorError("InvalidInput", f"'{since}' is not a date such as 2026-12-31.") from None
            criteria.append((f"SINCE {day.day}-{_MONTHS[day.month - 1]}-{day.year}", ""))
        with self._imap(session) as imap:
            validity, _ = _select(imap, folder, True)
            matches = set.intersection(*(_search(imap, name, value) for name, value in criteria))
            if compare:
                matches = _compare(imap, matches, compare)
            messages = []
            for uid in sorted(matches, reverse=True)[:limit]:
                if session.cancelled():
                    raise ConnectorError("Cancelled", "The task was cancelled.")
                if found := _fetch(imap, uid):
                    messages.append({"id": f"{validity}:{uid}", **found})
        session.note(f"Folder {folder}: {len(matches)} message(s) found, {len(messages)} returned")
        return {"messages": messages, "total": len(matches)}

    def markRead(self, session: Session, ids: list[Any], folder: str = "INBOX") -> dict[str, Any]:
        with self._imap(session) as imap:
            uids = _own_ids(imap, folder, ids)
            if uids:
                _ok(imap.uid("STORE", ",".join(uids), "+FLAGS.SILENT", r"(\Seen)"))
        session.note(f"Folder {folder}: marked {len(uids)} message(s) as read")
        return {"changed": len(uids)}

    def move(self, session: Session, ids: list[Any], target: str, folder: str = "INBOX") -> dict[str, Any]:
        with self._imap(session) as imap:
            if "MOVE" not in imap.capabilities:
                raise ConnectorError("MailError", "The mail server cannot move messages (IMAP MOVE is missing).")
            uids = _own_ids(imap, folder, ids)
            if uids:
                try:
                    status, answer = imap.uid("MOVE", ",".join(uids), _quoted(_folder(target)))
                except (imaplib.IMAP4.error, OSError) as e:
                    raise ConnectorError("MailError", f"The server did not confirm the move: {_text(e)}",
                                         unknown=True) from None
                if status != "OK":
                    raise ConnectorError("MailError", f"The server refused the move: {_text(answer[0])}")
        session.note(f"Moved {len(uids)} message(s) from {folder} to {target}")
        return {"moved": len(uids)}

    @contextmanager
    def _imap(self, session: Session) -> Iterator[imaplib.IMAP4]:
        config = session.config
        if not config.get("imapHost"):
            raise ConnectorError("ConnectionFailed", "The connection has no IMAP server, so mail cannot be read.")
        context = session.tls("imapSecurity", "imapHost")
        host, implicit = config["imapHost"], config["imapSecurity"] == "tls"
        port: int = config.get("imapPort") or (993 if implicit else 143)
        imap: imaplib.IMAP4 | None = None
        try:
            if implicit:
                imap = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=session.timeout)
            else:
                imap = imaplib.IMAP4(host, port, timeout=session.timeout)
                if context:
                    imap.starttls(context)
            imap.login(_quoted(session.secret("username")), session.secret("password"))
            _ok(imap.capability())
        except (imaplib.IMAP4.error, OSError, ValueError) as e:
            if imap:
                with suppress(Exception):
                    imap.shutdown()
            raise _not_connected("IMAP", e) from None
        try:
            yield imap
        except (imaplib.IMAP4.error, OSError) as e:
            raise ConnectorError("OperationTimeout" if isinstance(e, TimeoutError) else "MailError", _text(e)) from None
        finally:
            with suppress(Exception):
                imap.logout()


def check_domains(session: Session, recipients: list[str]) -> None:
    allowed = {d.lower() for d in re.split(r"[,;\s]+", session.config.get("recipientDomains") or "") if d}
    for recipient in recipients:
        if allowed and recipient.rpartition("@")[2].lower() not in allowed:
            raise ConnectorError("RecipientRefused", f"This connection may not send mail to {recipient}. Nothing was "
                                 "sent.")


# Composing

def _compose(sender: str, recipients: dict[str, list[str]], subject: str, text: str, html: str | None,
             attachments: list[Any]) -> EmailMessage:
    message = EmailMessage()
    try:
        message["From"] = sender
        for header, addresses in recipients.items():
            if addresses:
                message[header] = ", ".join(addresses)
        message["Subject"] = subject
    except ValueError:  # line breaks could add headers of their own
        raise ConnectorError("InvalidInput", "The subject and sender must be single lines.") from None
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=parseaddr(sender)[1].rpartition("@")[2] or None)
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
    if len(attachments) > MAX_ATTACHMENTS:
        raise ConnectorError("InvalidInput", f"A message may have at most {MAX_ATTACHMENTS} attachments.")
    for item in attachments:
        file: dict[str, Any] = item if isinstance(item, dict) else {}
        name, content = file.get("name"), file.get("content")
        if not isinstance(name, str) or not isinstance(content, str) or not _FILE_NAME.fullmatch(name):
            raise ConnectorError("InvalidInput", "Each attachment needs a file name and content as text.")
        data = decode_base64(content, name) if file.get("isBase64") is True else content.encode()
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return message


def _addresses(field: str, values: list[Any]) -> list[str]:
    for value in values:
        if not isinstance(value, str) or not _ADDRESS.fullmatch(value.strip()):
            raise ConnectorError("InvalidInput", f"{field}: '{str(value)[:100]}' is not an email address.")
    return [v.strip() for v in values]


# IMAP

def _ok(answer: tuple[str, list[Any]]) -> list[Any]:
    status, data = answer
    if status != "OK":
        raise ConnectorError("MailError", _text(data[0] if data else status))
    return data


def _select(imap: imaplib.IMAP4, folder: str, read_only: bool) -> tuple[str, int]:
    """Opens a folder. Returns its validity, which changes when message numbers are given out anew."""
    status, data = imap.select(_quoted(_folder(folder)), read_only)
    if status != "OK":
        raise ConnectorError("MailError", f"The folder '{folder}' cannot be opened: {_text(data[0])}")
    validity = imap.response("UIDVALIDITY")[1][0] or b"0"
    return validity.decode(), int(data[0] or 0)


def _search(imap: imaplib.IMAP4, criterion: str, value: str) -> set[int]:
    data = _ok(imap.uid("SEARCH", criterion, *([_quoted(value)] if value else [])))
    return {int(n) for part in data if part for n in part.split()}


def _compare(imap: imaplib.IMAP4, uids: set[int], texts: list[tuple[str, str]]) -> set[int]:
    if len(uids) > MAX_COMPARED:
        raise ConnectorError("InvalidInput", f"More than {MAX_COMPARED} messages would have to be compared. Narrow the "
                             "search with 'since' or 'unreadOnly'.")
    found = set()
    for uid in uids:
        data = _ok(imap.uid("FETCH", str(uid), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])"))
        headers = _read(next((d[1] for d in data if isinstance(d, tuple)), b""))
        if all(value.casefold() in headers[name.lower()].casefold() for name, value in texts):
            found.add(uid)
    return found


def _own_ids(imap: imaplib.IMAP4, folder: str, ids: list[Any]) -> list[str]:
    """The ids that still exist. Ids of an earlier numbering are refused: they could mean other mail."""
    validity, _ = _select(imap, folder, False)
    uids = set()
    for value in ids:
        given, _, uid = str(value).partition(":")
        if not re.fullmatch(r"[0-9]{1,10}", uid):
            raise ConnectorError("InvalidInput", f"'{str(value)[:50]}' is not a message id.")
        if given != validity:
            raise ConnectorError("MailError", "The mail server has renumbered this folder. Search again.")
        uids.add(int(uid))
    return [str(n) for n in sorted(uids & _search(imap, "ALL", ""))] if uids else []


def _fetch(imap: imaplib.IMAP4, uid: int) -> dict[str, Any] | None:
    data = _ok(imap.uid("FETCH", str(uid), "(RFC822.SIZE FLAGS)"))
    info = b" ".join(d if isinstance(d, bytes) else b"".join(d) for d in data if d)
    size = re.search(rb"RFC822\.SIZE (\d+)", info)
    if not size:
        return None  # deleted meanwhile
    large = int(size[1]) > MAX_MESSAGE_BYTES
    data = _ok(imap.uid("FETCH", str(uid), "(BODY.PEEK[HEADER])" if large else "(BODY.PEEK[])"))
    raw = next((d[1] for d in data if isinstance(d, tuple)), b"")
    return {"unread": rb"\Seen" not in info, "sizeBytes": int(size[1]), "tooLarge": large, **_read(raw)}


def _read(raw: bytes) -> dict[str, Any]:
    """The parts of a message workflows need. Mail is untrusted and often malformed."""
    message = message_from_bytes(raw, policy=policy.default)

    def header(name: str) -> str:
        with suppress(Exception):
            return _printable(str(message.get(name) or ""))
        return ""

    text = ""
    attachments: list[dict[str, Any]] = []
    with suppress(MessageError, LookupError, ValueError, AttributeError, KeyError):
        body = message.get_body(("plain", "html"))
        if body is not None:
            text = str(body.get_content())
            if body.get_content_subtype() == "html":
                text = _html_to_text(text)
    with suppress(MessageError, LookupError, ValueError, AttributeError, KeyError):
        for part in message.iter_attachments():
            content = part.get_payload(decode=True)
            attachments.append({"name": _printable(part.get_filename() or ""), "contentType": part.get_content_type(),
                                "sizeBytes": len(content) if isinstance(content, bytes) else 0})
    return {"from": header("From"), "fromAddress": parseaddr(header("From"))[1],
            "to": [a for _, a in getaddresses([header("To")]) if a], "subject": header("Subject"),
            "date": header("Date"), "messageId": header("Message-ID"),
            "text": text.replace("\0", "").replace("\r\n", "\n")[:MAX_TEXT_CHARACTERS], "attachments": attachments}


class _TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self._hidden += tag in ("script", "style", "head")
        if tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        self._hidden -= tag in ("script", "style", "head")

    def handle_data(self, data: str) -> None:
        if self._hidden <= 0:
            self.parts.append(data)


def _html_to_text(html: str) -> str:
    parser = _TextOnly()
    parser.feed(html)
    return re.sub(r"[ \t]*\n\s*", "\n", re.sub(r"[ \t]+", " ", "".join(parser.parts))).strip()


def _folder(name: str) -> str:
    """IMAP's modified UTF-7 for folder names."""
    encoded = ""
    for part in re.findall(r"[ -~]+|[^ -~]+", name):
        if part.isascii() and part.isprintable():
            encoded += part.replace("&", "&-")
        elif part.isprintable():
            encoded += "&" + base64.b64encode(part.encode("utf-16-be")).decode().rstrip("=").replace(
                "/", ",") + "-"
        else:
            raise ConnectorError("InvalidInput", "A folder name must be a single line.")
    return encoded


def _quoted(text: str) -> str:
    if not text.isprintable():
        raise ConnectorError("InvalidInput", "Text for the mail server must be a single line.")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _printable(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text).strip()[:2000]


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    if isinstance(value, smtplib.SMTPResponseException):
        return _text(value.smtp_error)
    return _printable(str(value))[:300] or type(value).__name__


def _not_connected(server: str, e: Exception) -> ConnectorError:
    if isinstance(e, smtplib.SMTPAuthenticationError) or (isinstance(e, imaplib.IMAP4.error)
                                                          and not isinstance(e, imaplib.IMAP4.abort)):
        return ConnectorError("ConnectionFailed", f"The {server} server refused the sign-in: {_text(e)}")
    if isinstance(e, ssl.SSLCertVerificationError):
        return ConnectorError("ConnectionFailed", f"The {server} server's certificate is not trusted: "
                              f"{e.verify_message}")
    if isinstance(e, socket.gaierror):
        return ConnectorError("ConnectionFailed", f"The {server} server's name is unknown.")
    return ConnectorError("ConnectionFailed", f"The {server} server cannot be used: {_text(e)}")
