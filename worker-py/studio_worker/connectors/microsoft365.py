"""Outlook mail and SharePoint files through Microsoft Graph (ADR-0012).

The connection fixes one mailbox and one site; workflows cannot choose others. Requests Microsoft
turns away because it is busy (429, 503) are repeated after the time it names. Any other server
error after a change was sent leaves the outcome unknown: Graph is known to report errors for mail
it has sent.
"""

import base64
import binascii
import re
import ssl
import time
from collections.abc import Callable, Iterator
from datetime import date
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from studio_worker import __version__
from studio_worker.connectors.mail import _ADDRESS, _FILE_NAME, _html_to_text, check_domains
from studio_worker.connectors.sdk import Connector, ConnectorError, Session
from studio_worker.oauth2 import SignInError, TokenSource

MAX_RECIPIENTS = 100
MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024
MAX_FILE_BYTES = 1024 * 1024
MAX_COMPARED = 1000
MAX_ITEMS = 1000
MAX_IDS = 100
MAX_WAITS = 3
MAX_WAIT_SECONDS = 60
MAX_TEXT_CHARACTERS = 50_000
_WELL_KNOWN = {"inbox", "archive", "drafts", "sentitems", "deleteditems", "junkemail"}
_BAD_SEGMENT = re.compile(r'["*:<>?\\|\x00-\x1f]|^\.{1,2}$|^\s|\s$|^$')
_FIELDS = "id,subject,from,toRecipients,receivedDateTime,isRead,hasAttachments,internetMessageId"


class Microsoft365Connector(Connector):
    """``base`` turns the configured server into the address of the API."""

    key, version = "microsoft365", 1
    host_settings = ("graphHost",)
    operations = ("sendMail", "searchMail", "markRead", "moveMail", "listFiles", "readFile", "writeFile")
    repeatable = frozenset(["searchMail", "markRead", "listFiles", "readFile"])

    def __init__(self, base: Callable[[str], str] = "https://{}/v1.0".format,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._base = base
        self._sleep = sleep
        self._tokens = TokenSource()

    def test(self, session: Session) -> str:
        with self._graph(session) as graph:
            graph.sign_in()
            found = []
            if session.config.get("mailbox"):
                inbox = graph.get(f"{_mailbox(session)}/mailFolders/inbox", {"$select": "totalItemCount"})
                found.append(f"Inbox of {session.config['mailbox']} has {inbox.get('totalItemCount')} message(s).")
            if session.config.get("site"):
                found.append(f"Site: {_site(graph, session).get('displayName') or session.config['site']}.")
                _drive(graph, session)
        return "Signed in. " + (" ".join(found) or "No mailbox or site is set, so no operation can be used yet.")

    # Mail

    def sendMail(self, session: Session, to: list[Any], subject: str, text: str,
                 html: str | None = None, cc: list[Any] | None = None, bcc: list[Any] | None = None,
                 attachments: list[Any] | None = None) -> dict[str, Any]:
        groups = {"toRecipients": to, "ccRecipients": cc or [], "bccRecipients": bcc or []}
        everybody = []
        for values in groups.values():
            for value in values:
                if not isinstance(value, str) or not _ADDRESS.fullmatch(value.strip()):
                    raise ConnectorError("InvalidInput", f"'{str(value)[:100]}' is not an email address.")
                everybody.append(value.strip())
        if not to or len(everybody) > MAX_RECIPIENTS:
            raise ConnectorError("InvalidInput", f"A message needs 1 to {MAX_RECIPIENTS} recipients.")
        if not subject.isprintable() or len(subject) > 255:
            raise ConnectorError("InvalidInput", "The subject must be a single line of at most 255 characters.")
        check_domains(session, everybody)
        files = _attachments(attachments or [])
        message = {"subject": subject, "body": {"contentType": "HTML" if html else "Text", "content": html or text},
                   "attachments": files,
                   **{name: [{"emailAddress": {"address": v.strip()}} for v in values]
                      for name, values in groups.items()}}
        session.note(f"Message from {session.config.get('mailbox')} to {len(everybody)} recipient(s), "
                     f"{len(files)} attachment(s)")
        with self._graph(session) as graph:
            graph.change("POST", f"{_mailbox(session)}/sendMail", json={"message": message, "saveToSentItems": True})
        session.note("Accepted by Microsoft for delivery")
        return {"recipients": len(everybody)}

    def searchMail(self, session: Session, folder: str = "Inbox", unreadOnly: bool = False,
                   sender: str = "", subject: str = "", since: str = "", limit: int = 20) -> dict[str, Any]:
        try:
            first = date.fromisoformat(since[:10]) if since else date(1970, 1, 1)
        except ValueError:
            raise ConnectorError("InvalidInput", f"'{since}' is not a date such as 2026-12-31.") from None
        # Graph sorts only by what it filters, and refuses filters on texts as too complex. So it
        # filters by date and state, and the worker compares sender and subject.
        condition = f"receivedDateTime ge {first.isoformat()}T00:00:00Z" + (" and isRead eq false" if unreadOnly
                                                                             else "")
        messages: list[dict[str, Any]] = []
        compared, more = 0, False
        with self._graph(session) as graph:
            box = _mailbox(session)
            path = f"{box}/mailFolders/{_folder(graph, box, folder)}/messages"
            for m in graph.pages(path, {"$filter": condition, "$orderby": "receivedDateTime desc", "$top": "50",
                                        "$select": _FIELDS}):
                compared += 1
                if len(messages) == limit or compared > MAX_COMPARED:
                    more = True
                    break
                person = (m.get("from") or {}).get("emailAddress") or {}
                name = f"{person.get('name') or ''} <{person.get('address') or ''}>"
                if sender.casefold() in name.casefold() and subject.casefold() in (m.get("subject") or "").casefold():
                    messages.append(self._message(graph, box, m, name, person))
        session.note(f"Folder {folder}: {compared} message(s) compared, {len(messages)} returned")
        return {"messages": messages, "more": more}

    @staticmethod
    def _message(graph: "_Graph", box: str, m: dict[str, Any], name: str, person: dict[str, Any]) -> dict[str, Any]:
        path = f"{box}/messages/{quote(m['id'], safe='')}"
        body = (graph.get(path, {"$select": "body"}).get("body") or {})
        text = str(body.get("content") or "")
        if str(body.get("contentType")).lower() == "html":
            text = _html_to_text(text)
        files = graph.get(f"{path}/attachments", {"$select": "name,contentType,size"}).get(
            "value", []) if m.get("hasAttachments") else []
        return {"id": m["id"], "unread": not m.get("isRead"), "from": name.strip(),
                "fromAddress": person.get("address") or "",
                "to": [(r.get("emailAddress") or {}).get("address") for r in m.get("toRecipients") or []],
                "subject": m.get("subject") or "", "date": m.get("receivedDateTime"),
                "messageId": m.get("internetMessageId") or "",
                "text": text.replace("\0", "").replace("\r\n", "\n")[:MAX_TEXT_CHARACTERS],
                "attachments": [{"name": f.get("name"), "contentType": f.get("contentType"),
                                 "sizeBytes": f.get("size")} for f in files]}

    def markRead(self, session: Session, ids: list[Any]) -> dict[str, Any]:
        changed = 0
        with self._graph(session) as graph:
            for message in _ids(ids):
                try:
                    graph.change("PATCH", f"{_mailbox(session)}/messages/{message}", json={"isRead": True},
                                 repeatable=True)
                    changed += 1
                except ConnectorError as e:
                    if e.code != "NotFound":
                        raise
        session.note(f"Marked {changed} message(s) as read")
        return {"changed": changed}

    def moveMail(self, session: Session, ids: list[Any], target: str) -> dict[str, Any]:
        moved = 0
        with self._graph(session) as graph:
            box = _mailbox(session)
            destination = _folder(graph, box, target)
            for message in _ids(ids):
                try:
                    graph.change("POST", f"{box}/messages/{message}/move", json={"destinationId": destination})
                except ConnectorError as e:
                    raise ConnectorError(e.code, f"{e} {moved} of {len(ids)} message(s) had been moved before.",
                                         e.unknown) from None
                moved += 1
        session.note(f"Moved {moved} message(s) to {target}")
        return {"moved": moved}

    # Files

    def listFiles(self, session: Session, folder: str = "") -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        more = False
        with self._graph(session) as graph:
            root = f"{_drive(graph, session)}/root"
            path = f"{root}:/{_path(folder.strip('/ '))}:/children" if folder.strip("/ ") else f"{root}/children"
            for f in graph.pages(path, {"$select": "name,size,file,folder,lastModifiedDateTime,webUrl", "$top": "200"}):
                if len(items) == MAX_ITEMS:
                    more = True
                    break
                items.append({"name": f.get("name"), "isFolder": "folder" in f, "sizeBytes": f.get("size"),
                              "modified": f.get("lastModifiedDateTime"), "url": f.get("webUrl")})
        session.note(f"Folder '{folder}': {len(items)} item(s)")
        return {"items": items, "more": more}

    def readFile(self, session: Session, path: str, asText: bool = True) -> dict[str, Any]:
        with self._graph(session) as graph:
            item = f"{_drive(graph, session)}/root:/{_path(path)}"
            found = graph.get(item, {"$select": "name,size,file"})
            if "file" not in found:
                raise ConnectorError("NotFound", f"'{path}' is not a file.")
            if int(found.get("size") or 0) > MAX_FILE_BYTES:
                raise ConnectorError("InvalidInput", f"'{path}' is larger than 1 MB.")
            content = graph.download(f"{item}:/content")
        session.note(f"File '{path}': {len(content)} bytes")
        if asText:
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ConnectorError("InvalidInput", f"'{path}' is not UTF-8 text. Read it as Base64 instead."
                                     ) from None
        else:
            text = base64.b64encode(content).decode()
        return {"name": found.get("name"), "content": text, "sizeBytes": len(content)}

    def writeFile(self, session: Session, path: str, content: str, isBase64: bool = False,
                  overwrite: bool = False) -> dict[str, Any]:
        data = _decoded(content, path) if isBase64 else content.encode()
        if len(data) > MAX_FILE_BYTES:
            raise ConnectorError("InvalidInput", "The content is larger than 1 MB.")
        with self._graph(session) as graph:
            saved = graph.change(
                "PUT", f"{_drive(graph, session)}/root:/{_path(path)}:/content",
                {"@microsoft.graph.conflictBehavior": "replace" if overwrite else "fail"}, content=data,
                repeatable=overwrite)
        session.note(f"File '{path}': wrote {len(data)} bytes")
        return {"name": saved.get("name"), "sizeBytes": len(data), "url": saved.get("webUrl") or ""}

    def _graph(self, session: Session) -> "_Graph":
        return _Graph(session, self._base(session.config["graphHost"]), self._tokens, self._sleep)


class _Graph:
    """Microsoft Graph for one operation: tokens, waiting, paging and errors."""

    def __init__(self, session: Session, base: str, tokens: TokenSource, sleep: Callable[[float], None]) -> None:
        self._session, self._base, self._tokens, self._sleep = session, base, tokens, sleep
        self._deadline = time.monotonic() + session.timeout
        self._client = httpx.Client(verify=ssl.create_default_context(), timeout=session.timeout,
                                    follow_redirects=False,
                                    headers={"User-Agent": f"studio-worker/{__version__}",
                                             # Ids that stay the same when a message is moved.
                                             "Prefer": 'IdType="ImmutableId", outlook.body-content-type="text"'})

    def __enter__(self) -> "_Graph":
        return self

    def __exit__(self, *_: object) -> None:
        self._client.close()

    def sign_in(self, refused: str | None = None) -> str:
        if self._session.credential is None:
            raise ConnectorError("SignInFailed", "The connection has no credential.")
        try:
            return self._tokens.token(self._session.credential, refused)
        except SignInError as e:
            raise ConnectorError("SignInFailed", str(e)) from None

    def get(self, path: str, query: dict[str, str] | None = None) -> dict[str, Any]:
        return _json(self._send("GET", self._base + path, query, True))

    def change(self, method: str, path: str, query: dict[str, str] | None = None, *, json: Any = None,
               content: bytes | None = None, repeatable: bool = False) -> dict[str, Any]:
        return _json(self._send(method, self._base + path, query, repeatable, json=json, content=content))

    def pages(self, path: str, query: dict[str, str]) -> Iterator[dict[str, Any]]:
        url, parameters = self._base + path, query
        while True:
            page = _json(self._send("GET", url, parameters, True))
            yield from page.get("value", [])
            following = page.get("@odata.nextLink")
            if not following:
                return
            # The token goes along, so the next page must come from the same server.
            if urlsplit(following)[:2] != urlsplit(self._base)[:2]:
                raise ConnectorError("GraphError", "Microsoft Graph named another server for the next page.")
            url, parameters = following, {}

    def download(self, path: str) -> bytes:
        """File content comes from a second, already authorized address, which gets no token."""
        response = self._send("GET", self._base + path, None, True)
        if response.status_code == 302:
            target = httpx.URL(response.headers.get("Location", ""))
            if target.scheme != "https" and target.host not in ("localhost", "127.0.0.1"):
                raise ConnectorError("GraphError", "The file would be downloaded without encryption.")
            try:
                with self._client.stream("GET", target) as answer:
                    if answer.status_code != 200:
                        raise ConnectorError("GraphError", f"The download failed with HTTP {answer.status_code}.")
                    content = bytearray()
                    for chunk in answer.iter_bytes():
                        content += chunk
                        if len(content) > MAX_FILE_BYTES:
                            raise ConnectorError("InvalidInput", "The file is larger than 1 MB.")
                    return bytes(content)
            except httpx.HTTPError as e:
                raise ConnectorError("ConnectionFailed", f"The download failed: {type(e).__name__}.") from None
        return response.content

    def _send(self, method: str, url: str, query: dict[str, str] | None, repeatable: bool, **body: Any
              ) -> httpx.Response:
        token, waits, renewed = self.sign_in(), 0, False
        while True:
            if self._session.cancelled():
                raise ConnectorError("Cancelled", "The task was cancelled.")
            if time.monotonic() > self._deadline:
                raise ConnectorError("ConnectionFailed", f"The operation took longer than "
                                     f"{self._session.timeout:g} s and was stopped.")
            try:
                response = self._client.request(method, url, params=query or None, **body,
                                                headers={"Authorization": f"Bearer {token}"})
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                raise ConnectorError("ConnectionFailed", f"Microsoft Graph cannot be reached: {type(e).__name__}. "
                                     "Nothing was sent.") from None
            except httpx.HTTPError as e:
                raise ConnectorError("ConnectionFailed", f"Microsoft Graph did not answer: {type(e).__name__}.",
                                     unknown=not repeatable) from None
            status = response.status_code
            if status < 400:
                return response
            if status == 401 and not renewed:  # refused before doing anything, for example a revoked token
                token, renewed = self.sign_in(refused=token), True
                continue
            if status in (429, 503):
                delay = _wait_seconds(response, waits)
                if waits == MAX_WAITS or delay > MAX_WAIT_SECONDS or time.monotonic() + delay > self._deadline:
                    raise ConnectorError("RateLimited", f"Microsoft is busy (HTTP {status}) and asked to wait "
                                         f"{delay:g} s. Nothing was changed by this request.")
                waits += 1
                self._session.note(f"Microsoft asked to wait {delay:g} s (HTTP {status})")
                self._sleep(delay)
                continue
            raise _error(response, unknown=status >= 500 and not repeatable)


def _wait_seconds(response: httpx.Response, waits: int) -> float:
    given = response.headers.get("Retry-After", "")
    return float(given) if given.isdigit() else float(2 ** (waits + 1))


def _error(response: httpx.Response, unknown: bool) -> ConnectorError:
    status = response.status_code
    error: Any = {}
    try:
        error = response.json().get("error") or {}
    except (ValueError, AttributeError):
        pass
    code = str(error.get("code", "")) if isinstance(error, dict) else ""
    message = str(error.get("message", "")) if isinstance(error, dict) else ""
    detail = f"HTTP {status} {code}: {' '.join(message.split())[:300]}".strip(": ")
    if status == 403 or status == 401:
        return ConnectorError("AccessDenied", f"Microsoft Graph did not allow this ({detail}). Check the app's "
                              "permissions for this mailbox or site.")
    if status == 404:
        return ConnectorError("NotFound", f"Microsoft Graph did not find it ({detail}).")
    if status == 409 or code == "nameAlreadyExists":
        return ConnectorError("AlreadyExists", f"It exists already ({detail}).")
    return ConnectorError("GraphError", f"Microsoft Graph refused the request ({detail}).", unknown)


def _json(response: httpx.Response) -> dict[str, Any]:
    if not response.content:
        return {}
    try:
        parsed = response.json()
    except ValueError:
        raise ConnectorError("GraphError", "Microsoft Graph sent an answer that is not JSON.") from None
    return parsed if isinstance(parsed, dict) else {}


# Addresses within Graph

def _mailbox(session: Session) -> str:
    mailbox = str(session.config.get("mailbox") or "")
    if not _ADDRESS.fullmatch(mailbox):
        raise ConnectorError("InvalidInput", "The connection has no valid mailbox, so mail cannot be used.")
    return f"/users/{quote(mailbox, safe='@')}"


def _folder(graph: _Graph, box: str, path: str) -> str:
    """The id of a mail folder given by name or path."""
    names = [n.strip() for n in path.split("/") if n.strip()] or ["inbox"]
    first = names[0].casefold().replace(" ", "")
    folder = first if first in _WELL_KNOWN else ""
    for name in names[1:] if folder else names:
        parent = f"{box}/mailFolders/{folder}/childFolders" if folder else f"{box}/mailFolders"
        condition = "displayName eq '{}'".format(name.replace("'", "''"))
        found = graph.get(parent, {"$filter": condition, "$select": "id"}).get("value", [])
        if not found:
            raise ConnectorError("NotFound", f"There is no mail folder '{path}'.")
        folder = quote(str(found[0]["id"]), safe="")
    return folder


def _ids(values: list[Any]) -> list[str]:
    if len(values) > MAX_IDS or not all(isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9_=+/-]{1,500}", v)
                                        for v in values):
        raise ConnectorError("InvalidInput", f"Give at most {MAX_IDS} message ids, as 'Find mail' returned them.")
    return [quote(v, safe="") for v in dict.fromkeys(values)]


def _site(graph: _Graph, session: Session) -> dict[str, Any]:
    address = urlsplit(str(session.config.get("site") or ""))
    if address.scheme != "https" or not re.fullmatch(r"[A-Za-z0-9.-]+", address.netloc) or address.query:
        raise ConnectorError("InvalidInput", "The connection has no valid SharePoint site, so files cannot be used.")
    path = address.path.rstrip("/")
    return graph.get(f"/sites/{address.netloc}" + (f":{quote(path)}" if path else ""), {"$select": "id,displayName"})


def _drive(graph: _Graph, session: Session) -> str:
    site = f"/sites/{quote(str(_site(graph, session).get('id')), safe=',')}"
    library = session.config.get("library")
    if not library:
        return f"{site}/drive"
    for drive in graph.pages(f"{site}/drives", {"$select": "id,name"}):
        if str(drive.get("name")).casefold() == str(library).casefold():
            return f"/drives/{quote(str(drive['id']), safe='!')}"
    raise ConnectorError("NotFound", f"The site has no document library '{library}'.")


def _path(path: str) -> str:
    parts = path.removeprefix("/").split("/")
    if any(_BAD_SEGMENT.search(p) for p in parts) or len(path) > 400:
        raise ConnectorError("InvalidInput", f"'{path[:100]}' is not a valid file path.")
    return "/".join(quote(p, safe="") for p in parts)


def _attachments(items: list[Any]) -> list[dict[str, Any]]:
    files, size = [], 0
    for item in items:
        file: dict[str, Any] = item if isinstance(item, dict) else {}
        name, text, encoded = file.get("name"), file.get("content"), file.get("contentBase64")
        if not isinstance(name, str) or not _FILE_NAME.fullmatch(name) or (
                isinstance(text, str) == isinstance(encoded, str)):
            raise ConnectorError("InvalidInput", "Each attachment needs a file name and either content or "
                                 "contentBase64.")
        data = text.encode() if isinstance(text, str) else _decoded(str(encoded), name)
        size += len(data)
        files.append({"@odata.type": "#microsoft.graph.fileAttachment", "name": name,
                      "contentBytes": base64.b64encode(data).decode()})
    if size > MAX_ATTACHMENT_BYTES:
        raise ConnectorError("InvalidInput", "The attachments are larger than 2 MB together.")
    return files


def _decoded(text: str, name: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise ConnectorError("InvalidInput", f"The content of '{name}' is not valid Base64.") from None
