"""A stand-in for model servers, for what a real model does not do on request. It speaks both
protocols, written from the providers' documentation, and checks what is sent to it."""

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

KEY = "model-key-123"
Answer = dict[str, Any] | Callable[[dict[str, Any]], dict[str, Any]]


def said(text: str | dict[str, Any], stop: str = "end", **more: Any) -> dict[str, Any]:
    return {"text": text if isinstance(text, str) else json.dumps(text), "stop": stop, **more}


def called(name: str, arguments: dict[str, Any], identifier: str = "call_1") -> dict[str, Any]:
    return {"text": "", "stop": "tool", "calls": [{"id": identifier, "name": name, "arguments": arguments}]}


def failed(status: int, message: str = "overloaded", **headers: str) -> dict[str, Any]:
    return {"status": status, "message": message, "headers": headers}


class ModelServer:
    """``answers``: what to say next, in order. ``requests``: the bodies received."""

    def __init__(self) -> None:
        self.answers: list[Answer] = []
        self.requests: list[dict[str, Any]] = []
        self.models = ["main-model", "second-model"]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None: ...

            def reply(self, status: int, body: Any, headers: dict[str, str] | None = None,
                      kind: str = "application/json") -> None:
                content = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                for name, value in {"Content-Type": kind, "Content-Length": str(len(content)),
                                    **(headers or {})}.items():
                    self.send_header(name.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(content)

            def signed_in(self) -> bool:
                if self.headers.get("Authorization") == f"Bearer {KEY}" or self.headers.get("x-api-key") == KEY:
                    return True
                self.reply(401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid key"}})
                return False

            def do_GET(self) -> None:
                if not self.signed_in():
                    return
                name = self.path.split("?")[0].rsplit("/", 1)[-1]
                if name == "models":
                    self.reply(200, {"data": [{"id": m} for m in outer.models]})
                elif name in outer.models:
                    self.reply(200, {"id": name, "type": "model", "display_name": name,
                                     "created_at": "2026-01-01T00:00:00Z"})
                else:
                    self.reply(404, {"type": "error", "error": {"type": "not_found_error", "message": name}})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self.signed_in():
                    return
                outer.requests.append(body)
                if not outer.answers:
                    self.reply(500, {"error": {"message": "nothing prepared"}})
                    return
                prepared = outer.answers.pop(0)
                answer = prepared(body) if callable(prepared) else prepared
                if "status" in answer:
                    self.reply(answer["status"], {"type": "error", "error": {
                        "type": "api_error", "message": answer["message"]}}, answer["headers"])
                elif self.path.endswith("/v1/messages"):
                    self.reply(200, _stream(body, answer), kind="text/event-stream")
                else:
                    self.reply(200, _completion(body, answer))

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_port
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def _stream(body: dict[str, Any], answer: dict[str, Any]) -> bytes:
    """The events of Anthropic's Messages API."""
    if {"temperature", "top_p", "top_k"} & set(body):
        raise AssertionError("sampling settings are refused by current models")
    stop = {"end": "end_turn", "tool": "tool_use", "cut": "max_tokens", "refused": "refusal"}.get(
        answer["stop"], answer["stop"])
    events: list[dict[str, Any]] = [{"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"] + "-20260101", "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 1,
                                                             "cache_read_input_tokens": 5}}}]
    blocks: list[tuple[dict[str, Any], list[dict[str, Any]]]] = [
        ({"type": "thinking", "thinking": "", "signature": ""},
         [{"type": "signature_delta", "signature": "signed-thoughts"}])]
    if answer["text"]:
        blocks.append(({"type": "text", "text": ""}, [{"type": "text_delta", "text": answer["text"]}]))
    blocks += [({"type": "tool_use", "id": c["id"], "name": c["name"], "input": {}},
                [{"type": "input_json_delta", "partial_json": json.dumps(c["arguments"])}])
               for c in answer.get("calls", [])]
    for index, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        events += [{"type": "content_block_delta", "index": index, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": index})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                "usage": {"output_tokens": 40}}, {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def _completion(body: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    stop = {"end": "stop", "tool": "tool_calls", "cut": "length", "refused": "content_filter"}.get(
        answer["stop"], answer["stop"])
    calls = [{"id": c["id"], "type": "function", "function": {
        "name": c["name"], "arguments": json.dumps(c["arguments"])}} for c in answer.get("calls", [])]
    return {"model": body["model"], "choices": [{"finish_reason": stop, "message": {
        "role": "assistant", "content": answer["text"], **({"tool_calls": calls} if calls else {})}}],
        "usage": {"prompt_tokens": 105, "completion_tokens": 40}}
