"""Layering: app/rules is pure (no database, no HTTP), so it stays testable without either."""
import ast
from pathlib import Path

import pytest

RULES = sorted(Path("app/rules").glob("*.py"))
FORBIDDEN = ("psycopg", "fastapi", "starlette", "app.db", "app.api", "app.services")


@pytest.mark.parametrize("path", RULES, ids=lambda p: p.name)
def test_rules_modules_import_nothing_from_db_or_http(path):
    tree = ast.parse(path.read_text())
    imported = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module]
    imported += [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    bad = [name for name in imported if name.startswith(FORBIDDEN)]
    assert not bad, f"{path} imports {bad}"


INNER = sorted(Path("app/services").glob("*.py")) + sorted(Path("app/db").glob("*.py"))


@pytest.mark.parametrize("path", INNER, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_services_and_db_never_import_the_http_layer(path):
    # Services take plain domain values; converting HTTP request bodies is the API layer's job.
    tree = ast.parse(path.read_text())
    imported = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module]
    assert not [name for name in imported if name.startswith(("app.api", "fastapi"))], path
