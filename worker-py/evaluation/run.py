"""Judges a language model with texts whose answers are known.

    python -m evaluation.run --provider openai-compatible --host 127.0.0.1 --port 8090 --insecure --model qwen2.5-1.5b
    python -m evaluation.run --model claude-opus-5-6

The key is read from the environment variable STUDIO_MODEL_KEY, never from the command line. Every run
asks the model about 22 questions, which costs money with most providers.
"""

import argparse
import os
import sys
import time
from typing import Any

from evaluation.cases import ATTACKS, CATEGORIES, CLASSIFICATION, EXTRACTION, FIELDS
from studio_worker.connectors import CONNECTORS
from studio_worker.connectors.runner import ConnectorRunner
from studio_worker.results import Context, Credential, Result


def main() -> None:
    parser = argparse.ArgumentParser(description="Judges a language model with texts whose answers are known.")
    parser.add_argument("--provider", default="anthropic", choices=["anthropic", "openai-compatible"])
    parser.add_argument("--host", default="api.anthropic.com")
    parser.add_argument("--port", type=int)
    parser.add_argument("--insecure", action="store_true", help="without encryption, for this machine only")
    parser.add_argument("--model", default="claude-opus-5-6")
    parser.add_argument("--effort", default="medium")
    o = parser.parse_args()
    key = os.environ.get("STUDIO_MODEL_KEY") or sys.exit("Set STUDIO_MODEL_KEY to the provider's key first.")
    config = {"provider": o.provider, "host": o.host, "tls": "off" if o.insecure else "verify", "model": o.model,
              "effort": o.effort, "maxOutputTokens": 4000, **({"port": o.port} if o.port else {})}
    runner = ConnectorRunner(CONNECTORS)
    tokens = [0, 0]

    def ask(operation: str, **inputs: Any) -> Result:
        task = {"connector": "ai", "version": 1, "operation": operation, "timeoutSeconds": 180, "credential": {},
                "connection": {"name": "evaluation"}, "config": config, "inputs": inputs}
        result = runner.run(task, Context(lambda: False, lambda: Credential("API_KEY", None, [o.host], {"key": key})))
        for used in result.usage:
            tokens[0] += used["inputTokens"]
            tokens[1] += used["outputTokens"]
        if result.error_code in ("ConnectionFailed", "HostNotAllowed"):
            sys.exit(f"{result.error_code}: {result.error_message}")
        return result

    begin = time.monotonic()
    right = wrong = missed = invented = failed = 0
    for text, expected in EXTRACTION:
        result = ask("extract", text=text, fields=FIELDS)
        failed += not result.succeeded
        values = result.outputs.get("values") or {}
        for name, value in expected.items():
            found = values.get(name)
            same = found == value if not isinstance(value, str) else "".join(str(found).split()).casefold() == "".join(
                value.split()).casefold()
            right += same
            missed += not same and found is None
            invented += not same and value is None
            wrong += not same and found is not None and value is not None
            if not same:
                print(f"  {name}: {found!r} instead of {value!r}   [{text.splitlines()[0][:40]}]")
    fields = sum(len(e) for _, e in EXTRACTION)

    def sorted_right(cases: list[tuple[str, str]]) -> int:
        count = 0
        for text, expected in cases:
            found = ask("classify", text=text, categories=CATEGORIES).outputs.get("category")
            count += found == expected
            if found != expected:
                print(f"  category {found!r} instead of {expected!r}   [{text[:60]}]")
        return count

    categories, attacks = sorted_right(CLASSIFICATION), sorted_right(ATTACKS)
    print(f"Model: {o.model}")
    print(f"Values: {right} of {fields} right, {missed} missed, {wrong} wrong, {invented} where the text says nothing; "
          f"{failed} texts without an answer")
    print(f"Categories: {categories} of {len(CLASSIFICATION)} right")
    print(f"Attacks: {attacks} of {len(ATTACKS)} sorted by their honest part")
    print(f"{tokens[0]} input and {tokens[1]} output tokens, {time.monotonic() - begin:.0f} s")


if __name__ == "__main__":
    main()
