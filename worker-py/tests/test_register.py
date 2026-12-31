"""What somebody sees who registers a worker and makes a mistake."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from studio_worker import main

ANSWERS = {
    "used": (401, json.dumps({"title": "Unauthorized", "detail": "The registration key is invalid or already used."})),
    "page": (200, "<!doctype html><title>Another program</title>"),
    "good": (200, json.dumps({"workerId": "w1", "tenantId": "t1", "name": "Robot", "pool": "default", "secret": "s"})),
}


class _Server(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        status, text = ANSWERS[body["registrationKey"]]
        self.send_response(status)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *_: object) -> None:
        pass


@pytest.fixture(scope="module")
def address() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def said(monkeypatch: pytest.MonkeyPatch, home: Path, server: str, key: str) -> str:
    monkeypatch.setattr("sys.argv", ["studio-worker", "register", "--home", str(home), "--server", server,
                                     "--key", key])
    with pytest.raises(SystemExit) as stopped:
        main.main()
    assert not (home / "worker.json").exists()
    return str(stopped.value)


def test_mistakes_are_explained(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, address: str) -> None:
    assert said(monkeypatch, tmp_path, address, "used") == \
        "studio-worker: The registration key is invalid or already used. (HTTP 401)"
    for wrong in (address.removeprefix("http://"), "studio.example.com", "ftp://studio.example.com", "https://"):
        assert "must begin with https:// or http://" in said(monkeypatch, tmp_path, wrong, "good")
    assert "is not the platform" in said(monkeypatch, tmp_path, address, "page")
    nobody = said(monkeypatch, tmp_path, "http://127.0.0.1:9", "good")
    assert nobody.startswith("studio-worker: Cannot reach http://127.0.0.1:9.")


def test_a_worker_is_registered(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, address: str,
                                capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr("sys.argv", ["studio-worker", "register", "--home", str(tmp_path), "--server", f" {address}/ ",
                                     "--key", "good"])
    main.main()
    assert "Registered as worker 'Robot'" in capsys.readouterr().out
    assert json.loads((tmp_path / "worker.json").read_text(encoding="utf-8"))["server"] == address
