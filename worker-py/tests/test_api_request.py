"""API requests: outcomes, credentials, limits. Uses a scripted transport, and a real local server
where the behaviour of real connections matters."""

import base64
import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest

from studio_worker.api_request import ApiRequestRunner
from studio_worker.results import Context, Credential, CredentialUnavailable, Result

URL = "https://api.example.com/v1/items?x=1"
TOKEN = 'tok"en-value-123'
Handler = Callable[[httpx.Request], httpx.Response]


def credential(type_: str = "BEARER_TOKEN", hosts: tuple[str, ...] = ("api.example.com",), **values: str) -> Credential:
    return Credential(type_, "X-Api-Key" if type_ == "API_KEY" else None, list(hosts), values or {"token": TOKEN})


def send(handler: Handler, method: str = "GET", found: Credential | None = None, sleeps: list[float] | None = None,
         **task: Any) -> Result:
    payload = {"method": method, "url": URL, "timeoutSeconds": 5, **({"credential": {"id": "c"}} if found else {}),
               **task}

    def fetch() -> Credential:
        assert found, "no credential may be fetched"
        return found

    def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)
        time.sleep(0.001)

    return ApiRequestRunner(httpx.MockTransport(handler), sleep).run(payload, Context(lambda: False, fetch))


def log(result: Result) -> str:
    return result.evidence[0].content.decode()


def test_sends_json_and_returns_the_parsed_response() -> None:
    seen: list[httpx.Request] = []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r)
        return httpx.Response(201, json={"id": 7, "ü": None}, headers={"X-Id": "7", "Set-Cookie": "session=abc"})

    result = send(handler, "POST", body={"name": "Ü", "n": 1.5}, headers={"X-Trace": "t1"})
    assert result.succeeded, result.error_message
    [request] = seen
    assert json.loads(request.content) == {"name": "Ü", "n": 1.5} and str(request.url) == URL
    assert (request.headers["Content-Type"], request.headers["X-Trace"]) == ("application/json", "t1")
    assert (result.outputs["status"], result.outputs["body"]) == (201, {"id": 7, "ü": None})
    assert result.outputs["headers"]["x-id"] == "7" and "abc" not in repr(result)
    assert "Request: POST https://api.example.com/v1/items?x=1" in log(result) and "t1" not in log(result)
    assert "Response: HTTP 201" in log(result) and "SHA-256" in log(result)


@pytest.mark.parametrize("found, header, value", [
    (credential(), "Authorization", f"Bearer {TOKEN}"),
    (credential("API_KEY", key="key-12345"), "X-Api-Key", "key-12345"),
    (credential("BASIC", username="ann", password="päss-word"), "Authorization",
     "Basic " + base64.b64encode("ann:päss-word".encode()).decode())])
def test_credentials_are_sent_but_never_recorded(found: Credential, header: str, value: str) -> None:
    def echo(r: httpx.Request) -> httpx.Response:
        assert r.headers[header] == value
        return httpx.Response(200, json={"you": dict(r.headers)}, headers={"X-Echo": value})

    result = send(echo, found=found, headers={header.lower(): "mine"})
    assert result.succeeded, result.error_message
    for text in (repr(result), json.dumps(result.body()), log(result)):
        for secret in found.values.values():
            assert secret == "ann" or (secret not in text and json.dumps(secret)[1:-1] not in text)
        assert value.split(" ")[-1] not in text


def test_credentials_do_not_go_to_other_hosts() -> None:
    def never(_: httpx.Request) -> httpx.Response:
        raise AssertionError("must not be sent")

    assert send(never, found=credential(hosts=("*.other.com",))).error_code == "HostNotAllowed"

    def refused() -> Credential:
        raise CredentialUnavailable("no")

    result = ApiRequestRunner(httpx.MockTransport(never)).run(
        {"method": "GET", "url": URL, "credential": {}}, Context(lambda: False, refused))
    assert result.error_code == "CredentialUnavailable"


@pytest.mark.parametrize("url", ["http://api.example.com/", "ftp://a.com/", "https://u:p@a.com/", "https:///x", "x",
                                 "file:///c:/x"])
def test_urls_are_checked_again(url: str) -> None:
    assert send(lambda _: httpx.Response(200), url=url).error_code == "InvalidTask"


def test_unexpected_statuses_and_redirects_fail() -> None:
    failed = send(lambda _: httpx.Response(404, text="no such item"))
    assert failed.error_code == "HttpStatusError" and not failed.unknown
    assert "answered HTTP 404, expected 2xx. Response: no such item" in str(failed.error_message)
    assert send(lambda _: httpx.Response(404), expectedStatus=["200", "404"]).outputs["status"] == 404
    moved = send(lambda _: httpx.Response(302, headers={"Location": "https://evil.example/"}))
    assert moved.error_code == "HttpStatusError"


def test_response_types() -> None:
    assert send(lambda _: httpx.Response(200, text="{oops"), expectedType="json").error_code == "InvalidResponse"
    assert send(lambda _: httpx.Response(200, text="[1]"), expectedType="json").outputs["body"] == [1]
    assert send(lambda _: httpx.Response(200, json=[1]), expectedType="text").outputs["body"] == "[1]"
    assert send(lambda _: httpx.Response(200, text="[1]"), expectedType="any").outputs["body"] == "[1]"
    assert send(lambda _: httpx.Response(204)).outputs["body"] == ""
    assert send(lambda _: httpx.Response(200, text="a\0b")).outputs["body"] == "ab"
    big = send(lambda _: httpx.Response(200, content=b"x" * (1024 * 1024 + 1)), "POST")
    assert big.error_code == "ResponseTooLarge" and not big.unknown


def test_rate_limits_are_waited_for_and_then_given_up() -> None:
    answers = [httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200)]
    assert send(lambda _: answers.pop(0)).succeeded
    calls: list[int] = []

    def busy(_: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "0"})

    assert send(busy).error_code == "RateLimited" and len(calls) == 4
    for header in ({}, {"Retry-After": "61"}, {"Retry-After": "soon"}):
        calls.clear()

        def later(_: httpx.Request, h: dict[str, str] = header) -> httpx.Response:
            calls.append(1)
            return httpx.Response(429, headers=h)

        assert send(later).error_code == "RateLimited" and len(calls) == 1
    assert send(busy, expectedStatus=["429"]).outputs["status"] == 429


@pytest.mark.parametrize("method, code, unknown", [
    ("GET", "ApiRequestFailed", False), ("PUT", "ApiRequestFailed", False), ("DELETE", "ApiRequestFailed", False),
    ("POST", "OutcomeUnknown", True), ("PATCH", "OutcomeUnknown", True)])
def test_lost_answers_are_unknown_for_requests_that_must_not_be_repeated(method: str, code: str, unknown: bool) -> None:
    def lost(r: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("late", request=r)

    result = send(lost, method)
    assert (result.error_code, result.unknown) == (code, unknown)
    assert result.body()["status"] == ("UNKNOWN" if unknown else "FAILED")


# Real connections

class Slow(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/drip":
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            for _ in range(30):
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.2)
        elif self.path == "/hang":
            time.sleep(3)
        # /drop: closes the connection without an answer

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    s = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    s.daemon_threads = True
    s.handle_error = lambda *_: None  # type: ignore[method-assign]
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@pytest.mark.parametrize("path", ["/drip", "/hang", "/drop"])
def test_real_lost_answers_to_a_post_are_unknown_within_the_time_limit(server: str, path: str) -> None:
    begin = time.monotonic()
    result = ApiRequestRunner().run({"method": "POST", "url": server + path, "timeoutSeconds": 1, "body": {}},
                                    Context(lambda: False, credential))
    assert (result.error_code, result.unknown) == ("OutcomeUnknown", True)
    assert time.monotonic() - begin < 2.5


def test_a_refused_connection_sent_nothing() -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    result = ApiRequestRunner().run({"method": "POST", "url": f"http://127.0.0.1:{port}/", "timeoutSeconds": 5},
                                    Context(lambda: False, credential))
    assert (result.error_code, result.unknown) == ("ApiRequestFailed", False)
    assert "nothing was sent" in str(result.error_message)
