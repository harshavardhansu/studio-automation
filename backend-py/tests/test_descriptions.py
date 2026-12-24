"""The written descriptions fit the program. ``STUDIO_UPDATE_DOCS=1 pytest tests/test_descriptions.py`` renews those
that are made from the code."""

import json
import os
import re
from pathlib import Path
from typing import Any

import psycopg
import pytest

from studio.app import Platform
from studio.shared.settings import Settings
from studio.workflow import WorkflowDefinition

DOCS = Path(__file__).resolve().parents[2] / "docs"


def _same(file: Path, current: Any) -> None:
    text = json.dumps(current, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
    if os.environ.get("STUDIO_UPDATE_DOCS"):
        file.write_text(text, encoding="utf-8", newline="\n")
    assert file.read_text(encoding="utf-8") == text, f"{file.name} is out of date; see the head of this file"


def test_the_contract_of_the_api_is_current() -> None:
    """Whoever changes an endpoint sees the change of the contract in the same commit."""
    _same(DOCS / "api" / "openapi.json", Platform(Settings()).web.openapi())


def test_the_schema_of_workflows_is_current() -> None:
    _same(DOCS / "api" / "workflow.schema.json", WorkflowDefinition.model_json_schema(by_alias=True))


def test_every_table_is_described(platform: Platform, api: Any, postgres: str) -> None:
    described = set(re.findall(r"`([a-z_]+)`", (DOCS / "architecture" / "database.md").read_text(encoding="utf-8")))
    with psycopg.connect(postgres) as connection:
        tables = {name for (name,) in connection.execute(
            "select relname from pg_class where relnamespace = 'public'::regnamespace and relkind = 'r'")}
        open_ = {name for (name,) in connection.execute("""
            select c.relname from pg_class c join pg_attribute a on a.attrelid = c.oid and a.attname = 'tenant_id'
             where relnamespace = 'public'::regnamespace and relkind = 'r' and not relrowsecurity""")}
    assert tables - described == set() and tables
    # Tables with a tenant that row-level security does not guard. Each needs a reason in the document.
    text = (DOCS / "architecture" / "database.md").read_text(encoding="utf-8")
    section = text[text.index("## Tables without row-level security"):]
    assert {name for name in open_ if f"`{name}`" not in section} == set()


@pytest.mark.parametrize("file", sorted(p for p in DOCS.rglob("*.md")), ids=lambda p: p.relative_to(DOCS).as_posix())
def test_links_between_documents_lead_somewhere(file: Path) -> None:
    text = re.sub(r"```.*?```", "", file.read_text(encoding="utf-8"), flags=re.S)
    for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
        if "://" not in target and not target.startswith("mailto:"):
            assert (file.parent / target).resolve().exists(), f"{file.name}: {target}"
