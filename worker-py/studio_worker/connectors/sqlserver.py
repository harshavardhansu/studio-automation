"""Microsoft SQL Server, through python-tds.

Four parts of the driver are replaced here, which is why its version is pinned:

- **TLS** comes from Python's ``ssl`` module. The driver's own check of the server's name is home-made.
- **Its socket** never waits without a limit; the driver would wait for a commit forever.
- **One attempt** to connect. The driver repeats failed ones, such as a wrong database name, for 15 seconds.
- **Redirects** to another server are refused: the credential was not allowed to go there.
"""

import json
import re
import socket
import ssl
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from typing import Any

import pytds
import pytds.tds_base
import pytds.tls
import pytds.utils

from studio_worker.connectors.sdk import ConnectorError, Session


class _Transport:
    """The driver's view of the network."""

    def __init__(self, connection: socket.socket, limit: float) -> None:
        self._socket, self._limit = connection, limit
        self._tls: ssl.SSLObject | None = None
        self._incoming, self._outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        connection.settimeout(limit)

    def start_tls(self, context: ssl.SSLContext, host: str, exchange: Callable[[bytes], bytes]) -> None:
        """``exchange`` sends a part of the handshake inside the driver's packets and returns the answer."""
        channel = context.wrap_bio(self._incoming, self._outgoing, server_hostname=host)
        while True:
            try:
                channel.do_handshake()
                break
            except ssl.SSLWantReadError:
                self._incoming.write(exchange(self._outgoing.read()))
        self._tls = channel

    def sendall(self, data: Any, flags: int = 0) -> None:
        if self._tls:
            self._tls.write(bytes(data))
            data = self._outgoing.read()
        self._socket.sendall(data)

    def recv(self, size: int, flags: int = 0) -> bytes:
        if not self._tls:
            return self._socket.recv(size)
        while True:
            try:
                return self._tls.read(size)
            except ssl.SSLWantReadError:
                if waiting := self._outgoing.read():
                    self._socket.sendall(waiting)
                received = self._socket.recv(65_536)
                if not received:
                    return b""
                self._incoming.write(received)
            except ssl.SSLZeroReturnError:
                return b""

    def recv_into(self, buffer: bytearray | memoryview, size: int = 0, flags: int = 0) -> int:
        received = self.recv(size or len(buffer))
        buffer[:len(received)] = received
        return len(received)

    def settimeout(self, timeout: float | None) -> None:
        self._socket.settimeout(min(timeout or self._limit, self._limit))

    def gettimeout(self) -> float | None:
        return self._socket.gettimeout()

    def setsockopt(self, *args: int) -> None:
        self._socket.setsockopt(*args)

    def close(self) -> None:
        self._socket.close()


def _secure_channel(tds: Any) -> None:
    transport, login = tds.conn.sock, tds.conn._login
    if not isinstance(transport, _Transport):
        raise ConnectorError("ConnectionFailed", f"The server sent the connection on to {login.server_name}, which is "
                             "not supported. Enter that server in the connection if it is the right one.")

    def exchange(data: bytes) -> bytes:
        kind = pytds.tds_base.PacketType.PRELOGIN
        if data:
            tds._writer.begin_packet(kind)
            tds._writer.write(data)
            tds._writer.flush()
        if tds._reader.begin_response().type != kind:
            raise pytds.InterfaceError("The server did not answer the TLS handshake.")
        answer = b""
        while not tds._reader.stream_finished():
            answer += tds._reader.recv(4096)
        return answer

    transport.start_tls(login.tls_ctx, login.server_name, exchange)


def _once(work: Callable[[float], Any], ex_handler: Any, max_time_sec: float, first_attempt_time_sec: float) -> Any:
    return work(max_time_sec)


pytds.tls.OPENSSL_AVAILABLE = True
pytds.tls.create_context = lambda context: context  # the context is passed where the driver expects a file name
pytds.tls.establish_channel = _secure_channel
pytds.utils.exponential_backoff = _once


class SqlServer:
    tokens = re.compile(r"""(?P<skip>'(?:[^']|'')*'|"[^"]*"|\[(?:[^\]]|\]\])*\]|--[^\n]*|/\*.*?\*/|::)"""
                        r"|:(?P<name>[A-Za-z_]\w*)|(?P<end>;)|(?P<percent>%)", re.DOTALL)
    errors: tuple[type[Exception], ...] = (pytds.Error, OSError)
    version_query = "select @@version"
    # SQL Server has no read-only transactions. A query is never committed, and must not even try.
    refused_in_queries = frozenset(["insert", "update", "delete", "merge", "into", "exec", "execute"])

    @contextmanager
    def connect(self, session: Session, read_only: bool) -> Iterator[Any]:
        config, context = session.config, session.tls("tls", "host")
        if context:
            context.maximum_version = ssl.TLSVersion.TLSv1_2  # the protocol wraps TLS in its own packets up to 1.2
        limit, port = min(session.timeout, 15), config.get("port", 1433)
        connection = None
        try:
            transport = _Transport(socket.create_connection((config["host"], port), limit), session.timeout)
            connection = pytds.connect(
                dsn=config["host"], port=port, database=config["name"], user=session.secret("username"),
                password=session.secret("password"), appname="studio-worker", login_timeout=limit,
                timeout=session.timeout, autocommit=False, cafile=context, sock=transport)
            with connection.cursor() as cursor:
                cursor.execute("set xact_abort on")
        except self.errors as e:
            if connection:
                connection.close()
            raise ConnectorError("ConnectionFailed", self.text(e)) from None
        try:
            yield connection
        finally:
            with suppress(*self.errors):
                connection.close()  # what was not committed is rolled back by the server

    @staticmethod
    def reader(connection: Any, limit: int) -> Any:
        with connection.cursor() as cursor:
            cursor.execute(f"set rowcount {int(limit)}")
        return connection.cursor()

    @staticmethod
    def bind(value: Any) -> Any:
        return json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else value

    def error(self, e: Exception) -> ConnectorError:
        if isinstance(e, TimeoutError):
            return ConnectorError("OperationTimeout", "The statement took too long and was stopped. Nothing was "
                                  "changed.")
        return ConnectorError("SqlError", self.text(e))

    @staticmethod
    def lost(connection: Any, e: Exception) -> bool:
        return not isinstance(e, pytds.DatabaseError)  # which is an answer of the server

    @staticmethod
    def text(e: Exception) -> str:
        if isinstance(e, ssl.SSLCertVerificationError):
            return f"certificate verify failed: {e.verify_message}"
        if isinstance(e, TimeoutError):
            return "The server did not answer in time."
        return (str(getattr(e, "text", "") or e).strip() or type(e).__name__).splitlines()[0][:500]
