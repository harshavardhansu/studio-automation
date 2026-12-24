"""The email connector against GreenMail, a real SMTP and IMAP server made for testing, and against a
scripted server for failures a real one does not produce on request."""

import contextlib
import socket
import ssl
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12
from testcontainers.core.container import DockerContainer

from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.mail import _folder, _html_to_text, _read
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.results import Context, Credential, Result
from tests.containers import certificate, need_docker, server

PASSWORD = "mail-pass-1"


class Mailbox:
    def __init__(self, ports: dict[str, int]) -> None:
        self.ports = ports

    def payload(self, operation: str, config: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
        return {"connector": "email", "version": 1, "operation": operation, "timeoutSeconds": 5, "credential": {},
                "connection": {"name": "mail"}, "inputs": inputs, "config": {
                    "fromAddress": "Robot <robot@example.com>", "smtpHost": "localhost", "smtpSecurity": "off",
                    "smtpPort": self.ports["smtp"], "imapHost": "localhost", "imapPort": self.ports.get("imap"),
                    "imapSecurity": "off", **config}}

    def run(self, operation: str, config: dict[str, Any] | None = None, **inputs: Any) -> Result:
        return ConnectorRunner(CONNECTORS).run(self.payload(operation, config or {}, inputs),
                                               Context(lambda: False, self.credential))

    def ok(self, operation: str, **inputs: Any) -> dict[str, Any]:
        result = self.run(operation, **inputs)
        assert result.succeeded, result.error_message
        return result.outputs

    def check(self, password: str = PASSWORD, **config: Any) -> tuple[bool, str]:
        return ConnectorRunner(CONNECTORS).check(self.payload("", config, {}), lambda: self.credential(password))

    @staticmethod
    def credential(password: str = PASSWORD) -> Credential:
        return Credential("BASIC", None, ["localhost"], {"username": "robot@example.com", "password": password})


@pytest.fixture(scope="module")
def mail() -> Iterator[Mailbox]:
    need_docker()
    container = DockerContainer("greenmail/standalone:2.1.3").with_env(
        "GREENMAIL_OPTS", "-Dgreenmail.setup.test.all -Dgreenmail.hostname=0.0.0.0 -Dgreenmail.users.login=email "
        f"-Dgreenmail.users=robot:{PASSWORD}@example.com").with_exposed_ports(3025, 3143, 3465, 3993)

    def ports(c: DockerContainer) -> dict[str, int]:
        return {name: int(c.get_exposed_port(p)) for name, p in (("smtp", 3025), ("imap", 3143), ("smtps", 3465),
                                                                 ("imaps", 3993))}

    def ready(c: DockerContainer) -> None:
        works, message = Mailbox(ports(c)).check()
        assert works, message

    with server(container, ready) as c:
        yield Mailbox(ports(c))


ME = ["robot@example.com"]


def test_a_message_is_sent_found_read_and_filed(mail: Mailbox) -> None:
    sent = mail.run("send", to=ME, subject="Rechnung ü 42", text="Hello\n.\nBetrag: 5 €",
                    html="<p>Hello</p>", bcc=["hidden@example.com"], attachments=[
                        {"name": "r.csv", "content": "a;ü"}, {"name": "b.bin", "content": "AAEC", "isBase64": True}])
    assert sent.succeeded, sent.error_message
    assert sent.outputs["recipients"] == 2 and sent.outputs["messageId"].endswith("@example.com>")
    log = sent.evidence[0].content.decode()
    assert "2 recipient(s)" in log and "Rechnung" not in log and "robot@" not in log
    mail.ok("send", to=ME, subject="Other", text="x")

    found = mail.ok("search", subject="Rechnung ü", sender="robot@example.com", since="2026-01-01", unreadOnly=True)
    [message] = found["messages"]
    assert (found["total"], message["subject"], message["fromAddress"]) == (1, "Rechnung ü 42", "robot@example.com")
    assert message["text"].strip() == "Hello\n.\nBetrag: 5 €" and message["to"] == ME and message["unread"]
    assert message["attachments"] == [
        {"name": "r.csv", "contentType": "application/octet-stream", "sizeBytes": 4},
        {"name": "b.bin", "contentType": "application/octet-stream", "sizeBytes": 3}]
    assert "hidden" not in str(message)
    # Searching does not mark anything as read.
    assert mail.ok("search", unreadOnly=True)["total"] == 2
    assert mail.ok("search", limit=1)["messages"][0]["subject"] == "Other"

    assert mail.ok("markRead", ids=[message["id"]]) == {"changed": 1}
    assert mail.ok("search", unreadOnly=True)["total"] == 1
    assert mail.run("markRead", ids=["1:1"]).error_code == "MailError"
    assert mail.run("markRead", ids=["1 STORE"]).error_code == "InvalidInput"
    assert mail.run("move", ids=[message["id"]], target="Missing").error_code == "MailError"
    assert mail.run("search", folder="Missing").error_code == "MailError"


def test_unsafe_messages_are_refused_before_anything_is_sent(mail: Mailbox) -> None:
    before = mail.ok("search")["total"]
    for inputs in ({"to": []}, {"to": ["nobody"]}, {"to": ["a@b.c\r\nBcc: x@y.z"]}, {"to": [5]},
                   {"to": ["a@example.com, b@example.com"]}, {"subject": "a\r\nBcc: x@y.z"},
                   {"to": [f"a{n}@example.com" for n in range(101)]},
                   {"attachments": [{"name": "../a", "content": "x"}]}, {"attachments": ["x"]}):
        given: dict[str, Any] = {"to": ME, "subject": "s", "text": "t", **inputs}
        assert mail.run("send", **given).error_code == "InvalidInput", inputs
    limited = {"recipientDomains": "example.com, partner.org"}
    refused = mail.run("send", limited, to=[*ME, "x@evil.example.com"], subject="s", text="t")
    assert refused.error_code == "RecipientRefused"
    assert mail.ok("search")["total"] == before
    assert mail.run("send", limited, to=ME, subject="s", text="t").succeeded


def test_connection_tests_and_encryption(mail: Mailbox) -> None:
    works, message = mail.check()
    assert works and "INBOX has" in message
    assert "cannot be read" in mail.check(imapHost=None)[1]
    refused, why = mail.check(password="wrong-pass")
    assert not refused and "refused the sign-in" in why and "wrong-pass" not in why
    # GreenMail's certificate is its own, so it must not be trusted.
    secure = {"smtpSecurity": "tls", "smtpPort": mail.ports["smtps"]}
    assert "not trusted" in mail.check(**secure)[1]
    assert "not trusted" in mail.check(imapSecurity="tls", imapPort=mail.ports["imaps"])[1]
    assert not mail.check(smtpSecurity="starttls")[0]  # the server does not offer it: never fall back to plain text


class Encrypting:
    """Offers STARTTLS in front of GreenMail, which cannot do that itself: answers the first lines of the protocol,
    encrypts, and from then on passes everything through."""

    def __init__(self, behind: int, context: ssl.SSLContext, greeting: bytes, offers: bytes, agrees: bytes) -> None:
        self.behind, self.context, self.lines = behind, context, (greeting, offers, agrees)
        self.encrypted = 0
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                threading.Thread(target=self._client, args=(self.socket.accept()[0],), daemon=True).start()
            except OSError:
                return

    def _client(self, client: socket.socket) -> None:
        greeting, offers, agrees = self.lines
        client.sendall(greeting)
        while b"STARTTLS" not in (line := client.recv(1000).upper()):
            if not line:
                return
            client.sendall(offers.replace(b"TAG", line.split(b" ")[0]))
        client.sendall(agrees.replace(b"TAG", line.split(b" ")[0]))
        try:
            inside = self.context.wrap_socket(client, server_side=True)
        except OSError:  # the client did not trust the certificate
            return
        self.encrypted += 1
        server = socket.create_connection(("127.0.0.1", self.behind))
        server.recv(1000)  # its greeting; the client has had one
        for source, target in ((inside, server), (server, inside)):
            threading.Thread(target=self._pass_on, args=(source, target), daemon=True).start()

    @staticmethod
    def _pass_on(source: socket.socket, target: socket.socket) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                target.sendall(data)
            target.shutdown(socket.SHUT_WR)


def test_everything_works_over_encrypted_connections(mail: Mailbox, tmp_path: Path) -> None:
    """With a certificate of a company's own authority, which the connection names: at once (ports 465 and 993), and
    after STARTTLS (ports 587 and 143)."""
    authority, key = certificate(use_rsa=True)
    (tmp_path / "cert.pem").write_text(authority + key)
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(tmp_path / "cert.pem")
    store = tmp_path / "store.p12"
    store.write_bytes(pkcs12.serialize_key_and_certificates(
        b"mail", serialization.load_pem_private_key(key.encode(), None), x509.load_pem_x509_certificate(  # type: ignore[arg-type]
            authority.encode()), None, serialization.BestAvailableEncryption(b"changeit")))
    tmp_path.chmod(0o755)
    store.chmod(0o644)
    container = DockerContainer("greenmail/standalone:2.1.3").with_env(
        "GREENMAIL_OPTS", "-Dgreenmail.setup.test.all -Dgreenmail.hostname=0.0.0.0 -Dgreenmail.users.login=email "
        f"-Dgreenmail.users=robot:{PASSWORD}@example.com -Dgreenmail.tls.keystore.file=/store/store.p12 "
        "-Dgreenmail.tls.keystore.password=changeit").with_volume_mapping(str(tmp_path), "/store", "ro"
        ).with_exposed_ports(3465, 3993)

    def at_once(c: DockerContainer) -> dict[str, Any]:
        return {"smtpSecurity": "tls", "smtpPort": int(c.get_exposed_port(3465)), "imapSecurity": "tls",
                "imapPort": int(c.get_exposed_port(3993)), "caCertificate": authority}

    def ready(c: DockerContainer) -> None:
        works, message = mail.check(**at_once(c))
        assert works, message

    smtp = Encrypting(mail.ports["smtp"], context, b"220 front\r\n", b"250-front\r\n250 STARTTLS\r\n", b"220 go\r\n")
    imap = Encrypting(mail.ports["imap"], context, b"* OK front\r\n",
                      b"* CAPABILITY IMAP4rev1 STARTTLS\r\nTAG OK done\r\n", b"TAG OK go\r\n")
    later = {"smtpSecurity": "starttls", "smtpPort": smtp.port, "imapSecurity": "starttls", "imapPort": imap.port,
             "caCertificate": authority}
    with server(container, ready) as c:
        for config in (at_once(c), later):
            sent = mail.run("send", config, to=ME, subject="Encrypted", text="Geheim ü")
            assert sent.succeeded, sent.error_message
            found = mail.run("search", config, subject="Encrypted")
            assert found.succeeded and found.outputs["messages"][0]["text"].strip() == "Geheim ü", found.error_message
            # Without the authority nobody signs in, and nothing is sent.
            unknown = mail.run("send", {**config, "caCertificate": None}, to=ME, subject="Never", text="x")
            assert not unknown.succeeded and "not trusted" in unknown.error_message
            assert mail.run("search", config, subject="Never").outputs["total"] == 0
    assert smtp.encrypted >= 1 and imap.encrypted >= 2


class Scripted:
    """An SMTP server that refuses a recipient, or goes silent after the message."""

    def __init__(self, refuse: str = "", after_message: str = "") -> None:
        self.refuse, self.after_message, self.received = refuse, after_message, b""
        self.socket = socket.create_server(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        connection, _ = self.socket.accept()
        file = connection.makefile("rwb")

        def say(line: str) -> None:
            file.write(line.encode() + b"\r\n")
            file.flush()

        say("220 hi")
        while line := file.readline().decode().strip():
            verb = line.split()[0].upper()
            if verb == "EHLO":
                say("250-hi\r\n250 AUTH PLAIN")
            elif verb == "RCPT" and self.refuse and self.refuse in line:
                say("550 no such user")
            elif verb == "DATA":
                say("354 go on")
                while (part := file.readline()) != b".\r\n":
                    self.received += part
                if not self.after_message:
                    connection.shutdown(socket.SHUT_RDWR)
                    return
                say(self.after_message)
            else:
                say("235 ok" if verb == "AUTH" else "250 ok")


def test_one_refused_recipient_stops_the_whole_message() -> None:
    s = Scripted(refuse="bad@")
    result = Mailbox({"smtp": s.port}).run("send", to=["good@example.com", "bad@example.com"], subject="s", text="t")
    assert (result.error_code, result.unknown, s.received) == ("RecipientRefused", False, b"")


def test_an_unconfirmed_message_is_unknown_and_a_refused_one_is_not() -> None:
    lost = Mailbox({"smtp": Scripted().port}).run("send", to=ME, subject="s", text="t")
    assert (lost.error_code, lost.body()["status"]) == ("MailError", "UNKNOWN")
    refused = Mailbox({"smtp": Scripted(after_message="554 spam").port}).run("send", to=ME, subject="s", text="t")
    assert (refused.error_code, refused.body()["status"]) == ("MailError", "FAILED")


def test_odd_mail_and_folder_names() -> None:
    html = b"Content-Type: text/html; charset=utf-8\r\n\r\n<style>x</style><p>A&amp;B</p><br><script>y()</script>C"
    assert _read(html)["text"] == "A&B\nC"
    for raw in (b"", b"\xff\xfe\x00", b"Content-Type: text/plain; charset=nope\r\n\r\nx", b"From: \xff <a@b\r\n\r\nx",
                b"Content-Type: multipart/mixed\r\n\r\nx"):
        assert isinstance(_read(raw)["text"], str)
    assert _html_to_text("a  b") == "a b"
    assert (_folder("INBOX/R&D"), _folder("Gelöscht"), _folder("日本")) == ("INBOX/R&-D", "Gel&APY-scht", "&ZeVnLA-")
