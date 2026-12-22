"""A STAND-IN for the Microsoft sign-in service and Microsoft Graph, written from Microsoft's
documentation. Passing against it does not prove that the connector works with the real service.

It refuses what the documentation says Microsoft refuses: requests without a valid token, sorting by
a field that is not filtered first, and tokens sent to download addresses.
"""

import base64
import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

import jwt
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding

CLIENT, SECRET, SCOPE = "app-1", "s3cret~value-1", "https://graph.microsoft.com/.default"
BOX = "/v1.0/users/robot@contoso.example"


class StandIn:
    def __init__(self, port: int = 0) -> None:
        self.certificate = ""
        self.tokens: set[str] = set()
        self.signed_in = 0
        self.sent: list[dict[str, Any]] = []
        self.answers: list[tuple[int, dict[str, str]]] = []  # given instead of the next Graph answers
        self.requests: list[str] = []
        self.folders = {"inbox": ("Inbox", ""), "f-done": ("Done", "inbox"), "f-odd": ("It's", "")}
        self.mail = {f"m{n}==": {
            "id": f"m{n}==", "subject": f"Invoice {n}" if n % 2 else "Grüße", "isRead": n > 3, "folder": "inbox",
            "receivedDateTime": f"2026-12-{n + 1:02}T08:00:00Z", "hasAttachments": n == 1,
            "from": {"emailAddress": {"name": "Ann Müller", "address": f"ann{n}@example.com"}},
            "toRecipients": [{"emailAddress": {"address": "robot@contoso.example"}}],
            "internetMessageId": f"<{n}@example.com>"} for n in range(60 // 10 + 1)}
        self.files: dict[str, bytes] = {"Invoices/a b#1.csv": "id;ü\n1;2\n".encode(), "Invoices/raw.bin": b"\xff\x00"}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def handle_one(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                status, headers, content = owner.answer(self.command, self.path, dict(self.headers), body)
                if status == 0:  # goes away without an answer
                    self.close_connection = True
                    return
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            do_GET = do_POST = do_PATCH = do_PUT = handle_one

            def log_message(self, *_: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.token_url = f"{self.url}/contoso/oauth2/v2.0/token"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, method: str, target: str, headers: dict[str, str], body: bytes
               ) -> tuple[int, dict[str, str], bytes]:
        parts = urlsplit(target)
        path, query = unquote(parts.path), {k: v[0] for k, v in parse_qs(parts.query).items()}
        if parts.path == "/contoso/oauth2/v2.0/token":
            return self.reply(*self.sign_in({k: v[0] for k, v in parse_qs(body.decode()).items()}))
        if path.startswith("/download/"):
            if "Authorization" in headers:
                return 400, {}, b"a token must not be sent here"
            return 200, {}, self.files[path.removeprefix("/download/")]
        self.requests.append(f"{method} {path}")
        if self.answers:
            status, more = self.answers.pop(0)
            if status != 200:
                return self.reply(status, {"error": {"code": "serviceError", "message": "as\nplanned"}}, more)
        if headers.get("Authorization", "").removeprefix("Bearer ") not in self.tokens:
            return self.reply(401, {"error": {"code": "InvalidAuthenticationToken", "message": "expired"}})
        status, answer = self.graph(method, path, query, headers, body)
        if status == 302:
            return 302, {"Location": f"{self.url}/download/{quote(answer['file'])}"}, b""
        return self.reply(status, answer)

    @staticmethod
    def reply(status: int, answer: dict[str, Any], headers: dict[str, str] | None = None
              ) -> tuple[int, dict[str, str], bytes]:
        content = b"" if status in (202, 204) else json.dumps(answer).encode()
        return status, {"Content-Type": "application/json", **(headers or {})}, content

    def sign_in(self, form: dict[str, str]) -> tuple[int, dict[str, Any]]:
        def refuse(why: str) -> tuple[int, dict[str, Any]]:
            return 401, {"error": "invalid_client", "error_description": f"AADSTS7000215: {why}\r\nTrace ID: 1"}

        if (form.get("grant_type"), form.get("client_id"), form.get("scope")) != ("client_credentials", CLIENT, SCOPE):
            return refuse("wrong request")
        if "client_assertion" in form:
            certificate = x509.load_pem_x509_certificate(self.certificate.encode())
            digest = hashlib.sha256(certificate.public_bytes(Encoding.DER)).digest()
            thumbprint = base64.urlsafe_b64encode(digest).decode().rstrip("=")
            if form["client_assertion_type"] != "urn:ietf:params:oauth:client-assertion-type:jwt-bearer" or \
                    jwt.get_unverified_header(form["client_assertion"]).get("x5t#S256") != thumbprint:
                return refuse("unknown certificate")
            claims = jwt.decode(form["client_assertion"], certificate.public_key(),  # type: ignore[arg-type]
                                algorithms=["PS256"], audience=self.token_url,
                                options={"require": ["exp", "nbf", "jti"]})
            if claims["iss"] != CLIENT or claims["sub"] != CLIENT or claims["exp"] - claims["nbf"] > 660:
                return refuse("wrong claims")
        elif form.get("client_secret") != SECRET:
            return refuse(f"Invalid client secret provided: {form.get('client_secret')}")
        self.signed_in += 1
        token = f"token-value-{self.signed_in}"
        self.tokens.add(token)
        return 200, {"token_type": "Bearer", "expires_in": 3599, "access_token": token}

    def graph(self, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes
              ) -> tuple[int, dict[str, Any]]:
        missing = 404, {"error": {"code": "ErrorItemNotFound", "message": "not found"}}
        if path.startswith("/v1.0/users/") and not path.startswith(BOX):
            return 403, {"error": {"code": "ErrorAccessDenied", "message": "Access is denied."}}
        if path.startswith(BOX):
            return self.mailbox(method, path.removeprefix(BOX), query, headers, body) or missing
        return self.site(method, path.removeprefix("/v1.0"), query, body) or missing

    def mailbox(self, method: str, path: str, query: dict[str, str], headers: dict[str, str], body: bytes
                ) -> tuple[int, dict[str, Any]] | None:
        if (method, path) == ("POST", "/sendMail"):
            self.sent.append(json.loads(body))
            return 202, {}
        if (method, path) == ("GET", "/mailFolders/inbox"):
            return 200, {"totalItemCount": len(self.mail)}
        if found := re.fullmatch(r"/mailFolders(?:/([^/]+)/childFolders)?", path):
            name = query["$filter"].removeprefix("displayName eq '").removesuffix("'").replace("''", "'")
            return 200, {"value": [{"id": i} for i, (n, parent) in self.folders.items()
                                   if n == name and parent == (found[1] or "")]}
        if found := re.fullmatch(r"/mailFolders/([^/]+)/messages", path):
            condition = re.fullmatch(r"receivedDateTime ge (\S+?)( and isRead eq false)?", query["$filter"])
            if not condition or query["$orderby"] != "receivedDateTime desc":
                return 400, {"error": {"code": "InefficientFilter", "message": "too complex"}}
            matching = sorted((m for m in self.mail.values() if m["folder"] == found[1]
                               and m["receivedDateTime"] >= condition[1] and not (condition[2] and m["isRead"])),
                              key=lambda m: m["receivedDateTime"], reverse=True)
            start = int(query.get("$skip", 0))
            page: dict[str, Any] = {"value": matching[start:start + 2]}
            if len(matching) > start + 2:
                again = "&".join(f"{k}={v.replace(' ', '%20')}" for k, v in {**query, "$skip": str(start + 2)}.items())
                page["@odata.nextLink"] = f"{self.url}/v1.0/users/robot@contoso.example{path}?{again}"
            return 200, page
        message = self.mail.get(path.split("/")[2]) if path.startswith("/messages/") else None
        if message is None:
            return None
        match method, path.split("/")[3:]:
            case "GET", []:
                assert 'outlook.body-content-type="text"' in headers["Prefer"]
                return 200, {"body": {"contentType": "text", "content": f"Text of {message['subject']}\r\n"}}
            case "GET", ["attachments"]:
                return 200, {"value": [{"name": "a.pdf", "contentType": "application/pdf", "size": 9}]}
            case "PATCH", []:
                message.update(json.loads(body))
                return 200, {}
            case "POST", ["move"]:
                message["folder"] = json.loads(body)["destinationId"]
                return 201, {"id": message["id"]}
        return None

    def site(self, method: str, path: str, query: dict[str, str], body: bytes) -> tuple[int, dict[str, Any]] | None:
        site = "contoso.sharepoint.com,1,2"
        if path == "/sites/contoso.sharepoint.com:/sites/Finance":
            return 200, {"id": site, "displayName": "Finance"}
        if path == f"/sites/{site}/drives":
            return 200, {"value": [{"id": "b!1", "name": "Documents"}, {"id": "b!2", "name": "Archive"}]}
        for root in (f"/sites/{site}/drive/root", "/drives/b!1/root"):
            if path == f"{root}/children":
                return 200, {"value": [{"name": "Invoices", "folder": {}, "size": 0}]}
            if not path.startswith(f"{root}:/"):
                continue
            name, _, action = path.removeprefix(f"{root}:/").partition(":/")
            if (method, action) == ("PUT", "content"):
                if name in self.files and query["@microsoft.graph.conflictBehavior"] == "fail":
                    return 409, {"error": {"code": "nameAlreadyExists", "message": "exists"}}
                self.files[name] = body
                return 201, {"name": name.rpartition("/")[2], "webUrl": "https://contoso.sharepoint.com/x"}
            if action == "children":
                return 200, {"value": [{"name": f.removeprefix(name + "/"), "file": {}, "size": len(c)}
                                       for f, c in self.files.items() if f.startswith(name + "/")]}
            if name in self.files:
                if action == "content":
                    return 302, {"file": name}
                return 200, {"name": name.rpartition("/")[2], "file": {}, "size": len(self.files[name])}
        return None
