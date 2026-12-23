"""Files on an SFTP server (ADR-0013).

Before anything secret is sent, the server has to prove that it holds the key whose fingerprint is
set on the connection. New files are written under a temporary name and then renamed, so a partner
who watches the folder never picks up half a file.
"""

import base64
import errno
import fnmatch
import io
import logging
import posixpath
import re
import secrets
import socket
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from typing import Any

import paramiko
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
    load_ssh_private_key,
)

from studio_worker.connectors.sdk import Connector, ConnectorError, Session, decode_base64
from studio_worker.results import Credential

# Its messages come back as errors of the operation; its own log would repeat them with stack traces.
logging.getLogger("paramiko").setLevel(logging.CRITICAL + 1)

MAX_FILE_BYTES = 1024 * 1024
MAX_ITEMS = 1000
_CHUNK = 32_768
_FINGERPRINT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")
_KEY_TYPES = (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey)
# Broken or outdated: SHA-1 and MD5 signatures and checksums, CBC and 3DES encryption.
_WEAK = re.compile(r"sha1(?:$|-)|md5|cbc|3des|^ssh-rsa|^ssh-dss|arcfour")


class SftpConnector(Connector):
    key, version = "sftp", 1
    host_settings = ("host",)
    operations = ("listFiles", "readFile", "writeFile", "moveFile", "deleteFile")
    repeatable = frozenset(["listFiles", "readFile"])

    def test(self, session: Session) -> str:
        with self._folder(session) as folder:
            count = len(folder.entries(""))
        return f"Signed in. The folder has {count} item(s)."

    def listFiles(self, session: Session, folder: str = "", pattern: str = "*") -> dict[str, Any]:
        with self._folder(session) as base:
            found = [e for e in base.entries(folder) if fnmatch.fnmatchcase(e.filename, pattern)]
        items = [{"name": e.filename, "isFolder": stat.S_ISDIR(e.st_mode or 0), "sizeBytes": e.st_size,
                  "modified": datetime.fromtimestamp(e.st_mtime, UTC).isoformat() if e.st_mtime else None}
                 for e in sorted(found, key=lambda e: e.filename)]
        session.note(f"Folder '{folder}': {len(items)} item(s) match")
        return {"items": items[:MAX_ITEMS], "more": len(items) > MAX_ITEMS}

    def readFile(self, session: Session, path: str, asText: bool = True) -> dict[str, Any]:
        with self._folder(session) as base:
            content = base.read(path)
        session.note(f"File '{path}': read {len(content)} bytes")
        if asText:
            try:
                text = content.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ConnectorError("InvalidInput", f"'{path}' is not UTF-8 text. Read it as Base64 instead."
                                     ) from None
        else:
            text = base64.b64encode(content).decode()
        return {"name": posixpath.basename(path), "content": text, "sizeBytes": len(content)}

    def writeFile(self, session: Session, path: str, content: str, isBase64: bool = False,
                  overwrite: bool = False) -> dict[str, Any]:
        data = decode_base64(content, path) if isBase64 else content.encode()
        if len(data) > MAX_FILE_BYTES:
            raise ConnectorError("InvalidInput", "The content is larger than 1 MB.")
        with self._folder(session) as base:
            base.write(path, data, overwrite)
        session.note(f"File '{path}': wrote {len(data)} bytes")
        return {"name": posixpath.basename(path), "sizeBytes": len(data)}

    def moveFile(self, session: Session, path: str, target: str, overwrite: bool = False
                 ) -> dict[str, Any]:
        with self._folder(session) as base:
            source = base.existing_file(path)
            base.rename(source, base.resolve(target), target, overwrite)
        session.note(f"Moved '{path}' to '{target}'")
        return {"path": target.strip("/")}

    def deleteFile(self, session: Session, path: str) -> dict[str, Any]:
        with self._folder(session) as base:
            base.delete(path)
        session.note(f"Deleted '{path}'")
        return {"deleted": True}

    @contextmanager
    def _folder(self, session: Session) -> Iterator["_Folder"]:
        with _connected(session) as transport:
            try:
                client = paramiko.SFTPClient.from_transport(transport)
                channel = client.get_channel() if client else None
                if client is None or channel is None:
                    raise ConnectorError("ConnectionFailed", "The server does not offer SFTP.")
                channel.settimeout(session.timeout)
                yield _Folder(session, client)
            except (OSError, EOFError, paramiko.SSHException) as e:
                raise _failure(e, "The operation failed") from None


@contextmanager
def _connected(session: Session) -> Iterator[paramiko.Transport]:
    config, credential = session.config, session.credential
    if credential is None:
        raise ConnectorError("ConnectionFailed", "The connection has no credential.")
    limit = min(session.timeout, 20)
    try:
        connection = socket.create_connection((config["host"], config.get("port", 22)), limit)
    except OSError as e:
        raise ConnectorError("ConnectionFailed", f"The server cannot be reached: {_text(e)}") from None
    transport = None
    try:
        transport = paramiko.Transport(connection)
        transport.banner_timeout = transport.auth_timeout = transport.handshake_timeout = limit
        options = transport.get_security_options()
        for name in ("kex", "key_types", "ciphers", "digests"):
            setattr(options, name, [a for a in getattr(options, name) if not _WEAK.search(a)])
        transport.start_client(timeout=limit)
        _check_server(transport.get_remote_server_key(), str(config.get("hostKey") or ""))
        _sign_in(transport, credential)
        yield transport
    except ConnectorError:
        raise
    except paramiko.AuthenticationException:
        raise ConnectorError("ConnectionFailed", "The server refused the sign-in.") from None
    except (paramiko.SSHException, EOFError, OSError) as e:
        raise ConnectorError("ConnectionFailed", f"No secure connection to the server: {_text(e)}") from None
    finally:
        if transport:
            transport.close()
        connection.close()


def _check_server(key: paramiko.PKey, expected: str) -> None:
    """Without this check, the user name, password and files could go to an impostor."""
    given = key.fingerprint
    known = _FINGERPRINT.findall(expected)
    if not known:
        raise ConnectorError("ServerNotTrusted", f"The connection has no server fingerprint yet. This server presents "
                             f"{given} ({key.get_name()}). Compare it with what the server's owner tells you, then "
                             "enter it. Nothing was sent.")
    if given not in known:
        raise ConnectorError("ServerNotTrusted", f"The server presents {given} ({key.get_name()}), not the expected "
                             "fingerprint. It may be an impostor, or its key was replaced: ask the server's owner. "
                             "Nothing was sent.")


def _sign_in(transport: paramiko.Transport, credential: Credential) -> None:
    username = credential.values["username"]
    if credential.type == "SSH_KEY":
        transport.auth_publickey(username, load_key(credential.values["privateKey"]))
        return
    password = credential.values["password"]
    try:
        transport.auth_password(username, password, fallback=False)
    except paramiko.BadAuthenticationType as e:
        if "keyboard-interactive" not in e.allowed_types:
            raise
        # Some servers ask for the password as a question. Any other question gets no answer.
        transport.auth_interactive(username, lambda title, instructions, questions: [
            password if "password" in question.lower() and not echo else "" for question, echo in questions])


def load_key(text: str) -> paramiko.PKey:
    try:
        data = text.strip().encode()
        # One reader for all formats: "BEGIN OPENSSH PRIVATE KEY" and the PEM formats.
        read = load_ssh_private_key if b"BEGIN OPENSSH" in data else load_pem_private_key
        plain = read(data, None).private_bytes(Encoding.PEM, PrivateFormat.OpenSSH, NoEncryption()).decode()
    except TypeError:
        raise ConnectorError("ConnectionFailed", "The private key is protected by a passphrase. Store a key without "
                             "one; the secret store protects it.") from None
    except (ValueError, UnsupportedAlgorithm):
        plain = ""
    for kind in _KEY_TYPES if plain else ():
        with suppress(paramiko.SSHException, ValueError):
            return kind.from_private_key(io.StringIO(plain))
    raise ConnectorError("ConnectionFailed", "The private key cannot be read. Ed25519, ECDSA and RSA keys in OpenSSH "
                         "or PEM format are supported; convert PuTTY keys with PuTTYgen first.")


class _Folder:
    """The connection's folder. Nothing outside it can be reached, not even through links."""

    def __init__(self, session: Session, client: paramiko.SFTPClient) -> None:
        self._session = session
        self._client = client
        self._deadline = time.monotonic() + session.timeout
        configured = str(session.config.get("folder") or "").strip() or "."
        try:
            self._root = client.normalize(configured)
            if not stat.S_ISDIR(client.stat(self._root).st_mode or 0):
                raise ConnectorError("NotFound", f"'{configured}' is not a folder.")
        except OSError as e:
            raise _failure(e, f"The folder '{configured}' cannot be opened") from None

    def resolve(self, path: str) -> str:
        """The full path of a file or folder whose parent exists inside the connection's folder."""
        parts = [p for p in path.strip("/").split("/")] if path.strip("/") else []
        if len(path) > 1000 or any(p in ("", ".", "..") or not p.isprintable() for p in parts):
            raise ConnectorError("InvalidInput", f"'{path[:100]}' is not a valid path.")
        if not parts:
            return self._root
        try:
            parent = self._client.normalize(posixpath.join(self._root, *parts[:-1]))
            self._client.stat(parent)
        except OSError as e:
            raise _failure(e, f"The folder of '{path}' cannot be opened") from None
        if parent != self._root and not parent.startswith(self._root.rstrip("/") + "/"):
            raise ConnectorError("AccessDenied", f"'{path}' leads out of the connection's folder.")
        return posixpath.join(parent, parts[-1])

    def entries(self, folder: str) -> list[paramiko.SFTPAttributes]:
        path = self.resolve(folder)
        if self._is_link(path):
            raise ConnectorError("AccessDenied", f"'{folder}' is a link and is not followed.")
        try:
            return self._client.listdir_attr(path)
        except OSError as e:
            raise _failure(e, f"The folder '{folder}' cannot be listed") from None

    def existing_file(self, path: str) -> str:
        full = self.resolve(path)
        try:
            mode = self._client.lstat(full).st_mode or 0
        except OSError as e:
            raise _failure(e, f"'{path}' cannot be opened") from None
        if stat.S_ISLNK(mode):
            raise ConnectorError("AccessDenied", f"'{path}' is a link and is not followed.")
        if not stat.S_ISREG(mode):
            raise ConnectorError("NotFound", f"'{path}' is not a file.")
        return full

    def read(self, path: str) -> bytes:
        full, content = self.existing_file(path), bytearray()
        try:
            with self._client.open(full, "rb") as file:
                while chunk := file.read(_CHUNK):
                    self._check_time()
                    content += chunk
                    if len(content) > MAX_FILE_BYTES:
                        raise ConnectorError("InvalidInput", f"'{path}' is larger than 1 MB.")
        except (OSError, EOFError, paramiko.SSHException) as e:
            raise _failure(e, f"'{path}' cannot be read") from None
        return bytes(content)

    def write(self, path: str, data: bytes, overwrite: bool) -> None:
        full = self.resolve(path)
        if full == self._root or path.endswith("/"):
            raise ConnectorError("InvalidInput", "A file name is needed.")
        self._check_target(full, path, overwrite)
        folder, name = posixpath.split(full)
        temporary = posixpath.join(folder, f".{name[:100]}.{secrets.token_hex(6)}.part")
        try:
            with self._client.open(temporary, "wbx") as file:
                for start in range(0, len(data), _CHUNK):
                    self._check_time()
                    file.write(data[start:start + _CHUNK])
            if self._client.stat(temporary).st_size != len(data):
                raise OSError("the server stored a different number of bytes")
        except (OSError, EOFError, paramiko.SSHException, ConnectorError) as e:
            self._discard(temporary)
            if isinstance(e, ConnectorError):
                raise
            raise _failure(e, f"'{path}' cannot be written") from None
        try:
            self.rename(temporary, full, path, overwrite)
        except ConnectorError as e:
            if not e.unknown:
                self._discard(temporary)
            raise

    def rename(self, source: str, target: str, shown: str, overwrite: bool) -> None:
        if target == self._root:
            raise ConnectorError("InvalidInput", "A file name is needed.")
        self._check_target(target, shown, overwrite)
        try:
            if overwrite:
                self._replace(source, target)
            else:
                self._client.rename(source, target)
        except (OSError, EOFError, paramiko.SSHException) as e:
            raise _failure(e, f"'{shown}' cannot be put in place", change=True) from None

    def _replace(self, source: str, target: str) -> None:
        try:
            self._client.posix_rename(source, target)
            return
        except OSError as e:
            if e.errno is not None or isinstance(e, TimeoutError) or "unsupported" not in str(e).lower():
                raise
        # Servers without this extension cannot replace a file in one step.
        with suppress(FileNotFoundError):
            self._client.remove(target)
        try:
            self._client.rename(source, target)
        except (OSError, EOFError, paramiko.SSHException) as e:
            raise ConnectorError("SftpError", "The old file was removed, but the new one could not be put in its "
                                 f"place: {_text(e)}", unknown=True) from None

    def delete(self, path: str) -> None:
        full = self.existing_file(path)
        try:
            self._client.remove(full)
        except (OSError, EOFError, paramiko.SSHException) as e:
            raise _failure(e, f"'{path}' cannot be deleted", change=True) from None

    def _check_target(self, full: str, shown: str, overwrite: bool) -> None:
        try:
            mode = self._client.lstat(full).st_mode or 0
        except FileNotFoundError:
            return
        except OSError as e:
            raise _failure(e, f"'{shown}' cannot be checked") from None
        if not stat.S_ISREG(mode):
            raise ConnectorError("AlreadyExists", f"'{shown}' exists and is not a file. Nothing was changed.")
        if not overwrite:
            raise ConnectorError("AlreadyExists", f"'{shown}' exists already. Nothing was changed.")

    def _is_link(self, path: str) -> bool:
        try:
            return path != self._root and stat.S_ISLNK(self._client.lstat(path).st_mode or 0)
        except OSError:
            return False  # listing it reports the problem

    def _discard(self, temporary: str) -> None:
        with suppress(OSError, EOFError, paramiko.SSHException):
            self._client.remove(temporary)

    def _check_time(self) -> None:
        if self._session.cancelled():
            raise ConnectorError("Cancelled", "The task was cancelled.")
        if time.monotonic() > self._deadline:
            raise ConnectorError("OperationTimeout", f"The transfer took longer than {self._session.timeout:g} s and "
                                 "was stopped.")


def _failure(e: Exception, what: str, change: bool = False) -> ConnectorError:
    """``change``: the request would have changed something, so without an answer the outcome is unknown."""
    code = getattr(e, "errno", None)
    if code == errno.ENOENT:
        return ConnectorError("NotFound", f"{what}: it does not exist.")
    if code == errno.EACCES:
        return ConnectorError("AccessDenied", f"{what}: the server did not allow it.")
    if isinstance(e, TimeoutError):
        return ConnectorError("OperationTimeout", f"{what}: the server did not answer in time.", unknown=change)
    if isinstance(e, EOFError | ConnectionError | paramiko.SSHException) or "closed" in str(e).lower():
        return ConnectorError("ConnectionFailed", f"{what}: the connection was lost.", unknown=change)
    return ConnectorError("SftpError", f"{what}: {_text(e)}.")


def _text(e: Exception) -> str:
    return " ".join(str(e).split())[:300] or type(e).__name__
