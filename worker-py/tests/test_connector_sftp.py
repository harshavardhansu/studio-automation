"""The SFTP connector against a real OpenSSH server."""

import io
import socket
import threading
from collections.abc import Iterator
from typing import Any

import paramiko
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from testcontainers.core.container import DockerContainer

from studio_worker.connectors import CONNECTORS
from studio_worker.connectors import sftp as module
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.connectors.sdk import ConnectorError
from studio_worker.connectors.sftp import SftpConnector, load_key
from studio_worker.results import Context, Credential, Result
from tests.containers import need_docker, server

PASSWORD = "sftp-pass-1"
KEYS = {"ed25519": ed25519.Ed25519PrivateKey.generate(), "ecdsa": ec.generate_private_key(ec.SECP256R1()),
        "rsa": rsa.generate_private_key(65537, 2048)}


def private(kind: str, pem: bool = False, password: bytes | None = None) -> str:
    encryption = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    form = serialization.PrivateFormat.PKCS8 if pem else serialization.PrivateFormat.OpenSSH
    return KEYS[kind].private_bytes(serialization.Encoding.PEM, form, encryption).decode()  # type: ignore[attr-defined, no-any-return]


def public(kind: str) -> str:
    return KEYS[kind].public_key().public_bytes(  # type: ignore[attr-defined, no-any-return]
        serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()


class Site:
    def __init__(self, container: DockerContainer) -> None:
        self.container, self.port, self.fingerprint = container, int(container.get_exposed_port(2222)), ""

    def shell(self, command: str) -> str:
        code, output = self.container.exec(["sh", "-c", command])
        assert code == 0, output
        text: str = output.decode()
        return text

    def payload(self, operation: str, config: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
        return {"connector": "sftp", "version": 1, "operation": operation, "timeoutSeconds": 10, "credential": {},
                "connection": {"name": "bank"}, "inputs": inputs, "config": {
                    "host": "127.0.0.1", "port": self.port, "hostKey": self.fingerprint, "folder": "/config/data",
                    **config}}

    @staticmethod
    def password(value: str = PASSWORD) -> Credential:
        return Credential("BASIC", None, ["127.0.0.1"], {"username": "robot", "password": value})

    @staticmethod
    def key(text: str) -> Credential:
        return Credential("SSH_KEY", None, ["127.0.0.1"], {"username": "robot", "privateKey": text})

    def run(self, operation: str, config: dict[str, Any] | None = None, **inputs: Any) -> Result:
        return ConnectorRunner(CONNECTORS).run(self.payload(operation, config or {}, inputs),
                                               Context(lambda: False, self.password))

    def ok(self, operation: str, **inputs: Any) -> dict[str, Any]:
        result = self.run(operation, **inputs)
        assert result.succeeded, result.error_message
        return result.outputs

    def check(self, credential: Credential | None = None, **config: Any) -> tuple[bool, str]:
        return ConnectorRunner(CONNECTORS).check(self.payload("", config, {}),
                                                 lambda: credential or self.password())


@pytest.fixture(scope="module")
def site() -> Iterator[Site]:
    need_docker()
    container = (DockerContainer("linuxserver/openssh-server:version-10.3_p1-r2").with_env("USER_NAME", "robot")
                 .with_env("USER_PASSWORD", PASSWORD).with_env("PASSWORD_ACCESS", "true")
                 .with_env("PUBLIC_KEY", "\n".join(public(k) for k in KEYS)).with_exposed_ports(2222))

    def ready(c: DockerContainer) -> None:
        with paramiko.Transport(("127.0.0.1", int(c.get_exposed_port(2222)))) as transport:
            transport.connect(None, "robot", PASSWORD)

    with server(container, ready) as c:
        s = Site(c)
        works, message = s.check(hostKey="")
        assert not works
        s.fingerprint = module._FINGERPRINT.findall(message)[0]
        yield s


@pytest.fixture(autouse=True)
def fresh(request: pytest.FixtureRequest) -> None:
    if "site" in request.fixturenames:
        request.getfixturevalue("site").shell(
            "rm -rf /config/data /config/secret; mkdir -p /config/data/in /config/data/done /config/secret; "
            "printf 'id;ü\\n1;2\\n' > '/config/data/in/a b.csv'; printf '\\377\\000' > /config/data/in/raw.bin; "
            "echo hidden > /config/secret/x; ln -s /config/secret /config/data/out; "
            "ln -s /config/secret/x /config/data/in/link; chown -R robot /config/data /config/secret")


def test_files_are_listed_read_written_moved_and_deleted(site: Site) -> None:
    items = site.ok("listFiles", folder="in", pattern="*.csv")["items"]
    assert [(i["name"], i["isFolder"], i["sizeBytes"]) for i in items] == [("a b.csv", False, 10)]
    assert {i["name"]: i["isFolder"] for i in site.ok("listFiles")["items"]} == {"in": True, "done": True, "out": False}
    assert site.ok("readFile", path="in/a b.csv") == {"name": "a b.csv", "content": "id;ü\n1;2\n", "sizeBytes": 10}
    assert site.run("readFile", path="in/raw.bin").error_code == "InvalidInput"
    assert site.ok("readFile", path="in/raw.bin", asText=False)["content"] == "/wA="

    written = site.run("writeFile", path="/in/new.txt", content="Zahlung ü")
    assert written.outputs == {"name": "new.txt", "sizeBytes": 10}
    log = written.evidence[0].content.decode()
    assert "in/new.txt" in log and "Zahlung" not in log and PASSWORD not in log
    assert site.shell("cat /config/data/in/new.txt") == "Zahlung ü"
    big = "x" * (1024 * 1024)
    site.ok("writeFile", path="big.txt", content=big)
    assert site.ok("readFile", path="big.txt")["content"] == big

    assert site.ok("moveFile", path="in/new.txt", target="done/new.txt") == {"path": "done/new.txt"}
    assert site.ok("deleteFile", path="done/new.txt") == {"deleted": True}
    assert site.shell("find /config/data -type f | sort").split("\n")[:-1] == [
        "/config/data/big.txt", "/config/data/in/a b.csv", "/config/data/in/raw.bin"]


def test_existing_files_are_replaced_only_on_request(site: Site) -> None:
    refused = site.run("writeFile", path="in/a b.csv", content="new")
    assert (refused.error_code, refused.unknown) == ("AlreadyExists", False)
    assert site.run("moveFile", path="in/raw.bin", target="in/a b.csv").error_code == "AlreadyExists"
    assert site.ok("readFile", path="in/a b.csv")["sizeBytes"] == 10
    site.ok("writeFile", path="in/a b.csv", content="bmV3", isBase64=True, overwrite=True)
    assert site.shell("cat '/config/data/in/a b.csv'; ls -A /config/data/in | wc -l") == "new3\n"
    assert site.run("writeFile", path="done", content="x", overwrite=True).error_code == "AlreadyExists"


def test_problems_are_explained(site: Site) -> None:
    for operation, inputs, code in [
            ("readFile", {"path": "none"}, "NotFound"), ("readFile", {"path": "none/x"}, "NotFound"),
            ("readFile", {"path": "in"}, "NotFound"), ("deleteFile", {"path": "in"}, "NotFound"),
            ("listFiles", {"folder": "none"}, "NotFound"),
            ("writeFile", {"path": "none/x", "content": ""}, "NotFound"),
            ("writeFile", {"path": "in/", "content": ""}, "InvalidInput"),
            ("writeFile", {"path": "x", "content": "x" * (1024 * 1024 + 1)}, "InvalidInput"),
            ("writeFile", {"path": "x", "content": "%", "isBase64": True}, "InvalidInput")]:
        result = site.run(operation, **inputs)
        assert (result.error_code, result.unknown) == (code, False), (operation, inputs, result.error_message)
    site.shell("chmod 555 /config/data/done; head -c 1100000 /dev/zero > /config/data/large")
    assert site.run("writeFile", path="done/x", content="").error_code == "AccessDenied"
    assert site.run("readFile", path="large").error_code == "InvalidInput"
    assert site.run("listFiles", {"folder": "/config/none"}).error_code == "NotFound"


def test_nothing_outside_the_folder_can_be_reached(site: Site) -> None:
    for path in ("../secret/x", "in/../../secret/x", "./x", "in//x", "a\nb"):
        assert site.run("readFile", path=path).error_code == "InvalidInput", path
    # Links set by somebody else on the server do not help either.
    for operation, inputs in [
            ("readFile", {"path": "out/x"}), ("readFile", {"path": "in/link"}), ("listFiles", {"folder": "out"}),
            ("writeFile", {"path": "out/new", "content": ""}), ("deleteFile", {"path": "out/x"}),
            ("moveFile", {"path": "in/raw.bin", "target": "out/x", "overwrite": True})]:
        assert site.run(operation, **inputs).error_code == "AccessDenied", (operation, inputs)
    assert site.run("writeFile", path="in/link", content="", overwrite=True).error_code == "AlreadyExists"
    assert site.shell("cat /config/secret/x; ls /config/secret") == "hidden\nx\n"


def test_signing_in(site: Site) -> None:
    assert site.check() == (True, "Signed in. The folder has 3 item(s).")
    for kind in KEYS:
        assert site.check(site.key(private(kind)))[0], kind
    for kind in KEYS:
        assert site.check(site.key(private(kind, pem=True)))[0], f"{kind} as PEM"
    refused, why = site.check(site.password("wrong-pass-1"))
    assert not refused and why == "The server refused the sign-in."
    assert "passphrase" in site.check(site.key(private("ed25519", password=b"pw")))[1]
    assert "cannot be read" in site.check(site.key("nonsense"))[1]
    assert "cannot be reached" in site.check(port=1)[1]


def test_the_server_is_checked_before_anything_is_sent(site: Site) -> None:
    other = "SHA256:" + "A" * 43
    assert site.check(hostKey=f"{other}, {site.fingerprint}")[0]
    for expected in ("", other, "MD5:aa:bb"):
        result = site.run("listFiles", {"hostKey": expected})
        assert result.error_code == "ServerNotTrusted" and site.fingerprint in str(result.error_message)


class Impostor(paramiko.ServerInterface):
    """Another server with its own key, which would accept and remember any password."""

    def __init__(self) -> None:
        self.passwords: list[str] = []

    def check_auth_password(self, username: str, password: str) -> int:
        self.passwords.append(password)
        return paramiko.AUTH_SUCCESSFUL

    def get_allowed_auths(self, username: str) -> str:
        return "password"


def test_an_impostor_learns_nothing() -> None:

    listener = socket.create_server(("127.0.0.1", 0))
    impostor = Impostor()

    def serve() -> None:
        transport = paramiko.Transport(listener.accept()[0])
        transport.add_server_key(paramiko.RSAKey.generate(2048))
        try:
            transport.start_server(server=impostor)
        except (paramiko.SSHException, EOFError, OSError):
            pass

    threading.Thread(target=serve, daemon=True).start()
    payload = {"connector": "sftp", "version": 1, "credential": {}, "timeoutSeconds": 5, "config": {
        "host": "127.0.0.1", "port": listener.getsockname()[1], "hostKey": "SHA256:" + "A" * 43}}
    works, why = ConnectorRunner(CONNECTORS).check(payload, Site.password)
    assert not works and "impostor" in why and impostor.passwords == []


def cut(site: Site) -> None:
    """Ends every session on the server."""
    site.shell("pkill -9 -f '^sshd-session.pam: robot'")


def test_a_transfer_that_breaks_off_leaves_the_target_alone(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    write = paramiko.SFTPFile.write

    def breaking(self: Any, data: bytes) -> None:
        write(self, data)
        cut(site)

    monkeypatch.setattr(paramiko.SFTPFile, "write", breaking)
    result = site.run("writeFile", path="in/a b.csv", content="y" * 200_000, overwrite=True)
    assert (result.error_code, result.unknown) == ("ConnectionFailed", False), result.error_message
    assert site.shell("cat '/config/data/in/a b.csv'") == "id;ü\n1;2\n"


@pytest.mark.parametrize("operation, inputs, name", [
    ("writeFile", {"path": "n", "content": "1"}, "rename"),
    ("writeFile", {"path": "n", "content": "1", "overwrite": True}, "posix_rename"),
    ("moveFile", {"path": "in/raw.bin", "target": "n"}, "rename"), ("deleteFile", {"path": "in/raw.bin"}, "remove")])
def test_a_lost_confirmation_is_unknown(site: Site, monkeypatch: pytest.MonkeyPatch, operation: str,
                                        inputs: dict[str, Any], name: str) -> None:
    original = getattr(paramiko.SFTPClient, name)

    def lost(self: Any, *args: Any) -> None:
        original(self, *args)
        raise EOFError

    monkeypatch.setattr(paramiko.SFTPClient, name, lost)
    result = site.run(operation, **inputs)
    assert (result.error_code, result.body()["status"]) == ("ConnectionFailed", "UNKNOWN")


def test_servers_that_cannot_replace_in_one_step(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    def unsupported(*_: Any) -> None:
        raise OSError("Operation unsupported")

    monkeypatch.setattr(paramiko.SFTPClient, "posix_rename", unsupported)
    site.ok("writeFile", path="in/a b.csv", content="new", overwrite=True)
    site.ok("writeFile", path="fresh", content="1", overwrite=True)
    assert site.shell("cat '/config/data/in/a b.csv' /config/data/fresh") == "new1"


def test_cancelling_removes_the_unfinished_file(site: Site) -> None:
    asked: list[int] = []

    def cancelled() -> bool:
        asked.append(1)
        return len(asked) > 3

    result = ConnectorRunner(CONNECTORS).run(site.payload("writeFile", {}, {"path": "n", "content": "x" * 500_000}),
                                             Context(cancelled, site.password))
    assert (result.error_code, result.unknown) == ("Cancelled", False)
    assert "part" not in site.shell("ls -A /config/data") and len(asked) > 3


def test_outdated_encryption_is_never_offered() -> None:

    a, b = socket.socketpair()
    transport = paramiko.Transport(a)
    options = transport.get_security_options()
    for name in ("kex", "key_types", "ciphers", "digests"):
        left = [x for x in getattr(options, name) if not module._WEAK.search(x)]
        assert left, name
        assert not [x for x in left if any(w in x for w in ("sha1", "md5", "cbc", "3des")) or x == "ssh-rsa"]
    transport.close()
    b.close()


def test_keys_are_read_or_explained() -> None:
    assert load_key(private("ecdsa")).get_name().startswith("ecdsa")
    buffer = io.StringIO()
    paramiko.RSAKey.generate(2048).write_private_key(buffer)
    assert "BEGIN RSA PRIVATE KEY" in buffer.getvalue() and load_key(buffer.getvalue()).get_name() == "ssh-rsa"
    for text in ("PuTTY-User-Key-File-3: ssh-ed25519", "", private("rsa")[:200], public("rsa")):
        with pytest.raises(ConnectorError, match="PuTTYgen"):
            load_key(text)
    with pytest.raises(ConnectorError, match="passphrase"):
        load_key(private("rsa", pem=True, password=b"pw"))
    assert SftpConnector().capability == "connector:sftp:1"
