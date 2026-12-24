"""Language models of different providers behind one interface.

A conversation is a list of messages in a form of our own:

- ``{"role": "user", "text"}``
- ``{"role": "assistant", "text", "calls": [{"id", "name", "arguments"}], "native"}``
- ``{"role": "tools", "results": [{"id", "text", "error"}]}``

``native`` is the provider's own version of an answer. It goes back unchanged with the next turn,
because Claude ties what it thought to the exact conversation.
"""

import json
import ssl
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol, cast

import anthropic
import httpx
import httpx2

from studio_worker.connectors.sdk import ConnectorError, Session

FINISH = "give_answer"


class ModelError(ConnectorError):
    """``final``: another model of the same provider would not help. ``again``: the same request may
    succeed in a moment; ``pause``: how many seconds the provider asks to wait."""

    def __init__(self, code: str, message: str, *, final: bool = False, again: bool = False,
                 pause: float | None = None) -> None:
        super().__init__(code, message)
        self.final, self.again, self.pause = final, again, pause


@dataclass(frozen=True)
class Question:
    """``answer``: the JSON schema of the final answer; None for plain text. ``tools``: ``{name,
    description, schema}``."""

    system: str
    messages: list[dict[str, Any]]
    answer: dict[str, Any] | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Reply:
    stop: Literal["done", "calls", "refused", "cut", "unusable"]
    text: str
    calls: list[dict[str, Any]]
    model: str
    input_tokens: int
    output_tokens: int
    native: Any = None


class Provider(Protocol):
    def ask(self, model: str, question: Question) -> Reply:
        """One request, not repeated."""

    def check(self, model: str) -> None:
        """ModelError when the model cannot be used. Costs nothing."""


def remaining(session: Session) -> float:
    """Seconds left for the operation. ModelError when there are none, or the task was cancelled."""
    left = session.deadline - time.monotonic()
    if session.cancelled():
        raise ModelError("Cancelled", "The task was cancelled.", final=True)
    if left <= 0:
        raise ModelError("OperationTimeout", "The model did not finish within the time limit.", final=True)
    return left


def _address(session: Session, path: str) -> str:
    c = session.config
    scheme = "http" if c.get("tls") == "off" else "https"
    port = f":{c['port']}" if c.get("port") else ""
    path = str(c.get("basePath") or path).strip("/")
    return f"{scheme}://{c['host']}{port}" + (f"/{path}" if path else "")


def _tls(session: Session) -> ssl.SSLContext:
    """Without encryption, a context that trusts nobody."""
    if session.config.get("tls") != "off":
        return session.checked_tls()
    session.tls("tls", "host")  # refuses it for other machines
    return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _pause(headers: Mapping[str, str]) -> float | None:
    wanted = headers.get("retry-after", "")
    return float(wanted) if wanted.isdigit() else None


def _key(session: Session) -> str:
    values = session.credential.values if session.credential else {}
    return next((values[name] for name in ("key", "token") if values.get(name)), "")


class Anthropic:
    """Claude, through Anthropic's own library. The library's own repetitions are off: they do not know
    the time limit of the operation."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._client = anthropic.Anthropic(
            api_key=_key(session), base_url=_address(session, ""), max_retries=0, open_telemetry=False,
            # A redirect could carry the key to another server.
            http_client=anthropic.DefaultHttpxClient(verify=_tls(session), follow_redirects=False))

    def ask(self, model: str, question: Question) -> Reply:
        config = self._session.config
        output: dict[str, Any] = {}
        if (effort := config.get("effort", "medium")) != "not sent":
            output["effort"] = effort
        if question.answer:
            output["format"] = {"type": "json_schema", "schema": question.answer}
        settings: dict[str, Any] = {"output_config": output} if output else {}
        if question.tools:
            settings["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["schema"],
                                  "strict": True} for t in question.tools]
        with _translated(model), self._client.messages.stream(
                model=model, max_tokens=int(config.get("maxOutputTokens", 16_000)), system=question.system,
                messages=cast(Any, [self._message(m) for m in question.messages]),
                timeout=httpx2.Timeout(min(remaining(self._session), 90), connect=10), **settings) as stream:
            for _ in stream:
                remaining(self._session)
            message = stream.get_final_message()
        usage = message.usage
        texts = [b.text for b in message.content if b.type == "text"]
        return Reply(
            {"end_turn": "done", "stop_sequence": "done", "tool_use": "calls", "refusal": "refused",
             "max_tokens": "cut", "model_context_window_exceeded": "cut"}.get(  # type: ignore[arg-type]
                message.stop_reason or "", "unusable"),
            texts[-1] if question.answer and texts else "".join(texts),
            [{"id": b.id, "name": b.name, "arguments": b.input} for b in message.content if b.type == "tool_use"],
            message.model,
            usage.input_tokens + (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0),
            usage.output_tokens, [b.model_dump(mode="json", exclude_none=True) for b in message.content])

    @staticmethod
    def _message(m: dict[str, Any]) -> dict[str, Any]:
        if m["role"] == "user":
            return {"role": "user", "content": m["text"]}
        if m["role"] == "tools":
            return {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": r["id"], "content": r["text"], "is_error": bool(r.get("error"))}
                for r in m["results"]]}
        if m.get("native"):
            return {"role": "assistant", "content": m["native"]}
        text = [{"type": "text", "text": m["text"]}] if m.get("text") else []
        return {"role": "assistant", "content": [*text, *(
            {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]}
            for c in m.get("calls") or [])]}

    def check(self, model: str) -> None:
        with _translated(model):
            self._client.with_options(timeout=min(remaining(self._session), 20)).models.retrieve(model)


class _translated:
    """Turns the library's errors into ours."""

    def __init__(self, model: str) -> None:
        self._model = model

    def __enter__(self) -> None: ...

    def __exit__(self, _: object, e: BaseException | None, __: object) -> None:
        match e:
            case anthropic.AuthenticationError() | anthropic.PermissionDeniedError():
                raise ModelError("ConnectionFailed", f"The provider refused the key: {_said(e)}", final=True) from None
            case anthropic.PaymentRequiredError():
                raise ModelError("ConnectionFailed", f"The provider wants payment first: {_said(e)}", final=True
                                 ) from None
            case anthropic.NotFoundError():
                raise ModelError("ModelUnavailable", f"The provider does not offer the model '{self._model}' to this "
                                 "key.") from None
            case anthropic.RateLimitError():
                raise ModelError("RateLimited", f"The provider limits this key: {_said(e)}", again=True,
                                 pause=_pause(e.response.headers)) from None
            case anthropic.APITimeoutError():
                raise ModelError("ModelUnavailable", f"The model '{self._model}' did not answer in time.") from None
            case anthropic.APIConnectionError():
                reason = e.__cause__ or e
                raise ModelError("ConnectionFailed", f"The server could not be reached: {type(reason).__name__}: "
                                 f"{str(reason)[:200]}", final=True, again=True) from None
            case anthropic.APIStatusError():
                if e.status_code < 500:
                    raise ModelError("InvalidInput", f"The provider refused the request: {_said(e)}", final=True
                                     ) from None
                raise ModelError("ModelUnavailable", f"The provider has a problem (HTTP {e.status_code}).", again=True,
                                 pause=_pause(e.response.headers)) from None
            case anthropic.AnthropicError() | ValueError():
                raise ModelError("InvalidModelOutput", "The answer could not be read.") from None


def _said(e: anthropic.APIStatusError) -> str:
    body = e.body if isinstance(e.body, dict) else {}
    error = body.get("error")
    return str(error.get("message") if isinstance(error, dict) else e.message)[:300]


class OpenAiCompatible:
    """The interface many model servers share. Used for models on the company's own machines."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._http = httpx.Client(verify=_tls(session), headers={"Authorization": f"Bearer {_key(session)}"})
        self._address = _address(session, "/v1")

    def ask(self, model: str, question: Question) -> Reply:
        body: dict[str, Any] = {
            "model": model, "max_tokens": self._session.config.get("maxOutputTokens", 16_000),
            "messages": [{"role": "system", "content": question.system}, *(
                sent for m in question.messages for sent in self._messages(m))]}
        if question.tools:
            tools = [*question.tools, {"name": FINISH, "schema": question.answer or {"type": "object"},
                                       "description": "Gives the final answer. Call this once, when you are done."}]
            body["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t["description"], "parameters": t["schema"]}} for t in tools]
        elif question.answer:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": "answer", "strict": True, "schema": question.answer}}
        answered = self._send(lambda left: self._http.post(f"{self._address}/chat/completions", json=body,
                                                           timeout=httpx.Timeout(left, connect=10)), model)
        try:
            choice, usage = answered["choices"][0], answered.get("usage") or {}
            message = choice["message"]
            text = message.get("content") or ""
            calls = [{"id": c["id"], "name": c["function"]["name"],
                      "arguments": json.loads(c["function"]["arguments"] or "{}")}
                     for c in message.get("tool_calls") or []]
            stop = {"length": "cut", "content_filter": "refused"}.get(choice.get("finish_reason"), "done")
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelError("InvalidModelOutput", f"The answer of '{model}' could not be read.") from None
        if message.get("refusal"):
            stop = "refused"
        tokens = int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
        if stop == "done" and calls:
            if finish := next((c for c in calls if c["name"] == FINISH), None):
                text, calls = json.dumps(finish["arguments"], ensure_ascii=False), []
            else:
                stop = "calls"
        elif stop == "done" and question.tools and question.answer:
            # Answered in prose instead of with the tool. Without tools, the server enforces the form.
            final = self.ask(model, replace(question, tools=[]))
            return replace(final, input_tokens=final.input_tokens + tokens[0],
                           output_tokens=final.output_tokens + tokens[1])
        return Reply(stop, text, calls, str(answered.get("model") or model), *tokens)  # type: ignore[arg-type]

    @staticmethod
    def _messages(m: dict[str, Any]) -> list[dict[str, Any]]:
        if m["role"] == "tools":
            return [{"role": "tool", "tool_call_id": r["id"],
                     "content": ("Error: " if r.get("error") else "") + r["text"]} for r in m["results"]]
        sent: dict[str, Any] = {"role": m["role"], "content": m.get("text") or ""}
        if m.get("calls"):
            sent["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
                "name": c["name"], "arguments": json.dumps(c["arguments"], ensure_ascii=False)}} for c in m["calls"]]
        return [sent]

    def check(self, model: str) -> None:
        listed = self._send(lambda left: self._http.get(f"{self._address}/models", timeout=min(left, 20)), model)
        names = [str(m.get("id")) for m in listed.get("data") or [] if isinstance(m, dict)]
        if model not in names:
            raise ModelError("ModelUnavailable", f"The server has no model '{model}'. It offers: "
                             f"{', '.join(names[:10]) or 'none'}.")

    def _send(self, send: Callable[[float], httpx.Response], model: str) -> dict[str, Any]:
        try:
            response = send(remaining(self._session))
        except httpx.TimeoutException:
            raise ModelError("ModelUnavailable", f"The model '{model}' did not answer in time.") from None
        except httpx.HTTPError as e:
            raise ModelError("ConnectionFailed", f"The server could not be reached: {type(e).__name__}: "
                             f"{str(e)[:200]}", final=True, again=True) from None
        said, pause = _error_text(response), _pause(response.headers)
        match response.status_code:
            case status if status < 300:
                try:
                    answered = response.json()
                except ValueError:
                    answered = None
                if isinstance(answered, dict):
                    return answered
                raise ModelError("InvalidModelOutput", "The server did not answer with JSON.")
            case 401 | 403:
                raise ModelError("ConnectionFailed", f"The server refused the key: {said}", final=True)
            case 404:
                raise ModelError("ModelUnavailable", f"The server does not offer the model '{model}': {said}")
            case 429:
                raise ModelError("RateLimited", f"The server limits this key: {said}", again=True, pause=pause)
            case status if status >= 500:
                raise ModelError("ModelUnavailable", f"The server has a problem (HTTP {status}): {said}", again=True,
                                 pause=pause)
        raise ModelError("InvalidInput", f"The server refused the request (HTTP {response.status_code}): {said}",
                         final=True)


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json().get("error")
        return str(error.get("message") if isinstance(error, dict) else error)[:300]
    except (ValueError, AttributeError):
        return response.text[:300]


PROVIDERS: dict[str, Callable[[Session], Provider]] = {
    "anthropic": Anthropic, "openai-compatible": OpenAiCompatible}
