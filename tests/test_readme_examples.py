"""Run every Python snippet in the README against the bundled database."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from insurance_product_data_sp.core.db import (
    BranchDatabase,
    CompanyDatabase,
    DistributorDatabase,
    ProductDatabase,
    reload_stores,
)
from insurance_product_data_sp.core.engine import get_database_path, set_database_path

README_PATH = Path(__file__).resolve().parents[1] / "README.md"
_PYTHON_FENCE = re.compile(r"```python\n(.*?)```", re.DOTALL)
_ELLIPSIS_SUITE = re.compile(r"^(\s*.*:)\s*\.\.\.\s*$")


def _normalize_snippet(source: str) -> str:
    """Turn README placeholders such as ``for company in companies: ...`` into valid Python."""
    lines: list[str] = []
    for line in source.splitlines():
        stripped = line.strip()
        if stripped == "...":
            lines.append(line.replace("...", "pass", 1))
            continue
        matched = _ELLIPSIS_SUITE.match(line)
        if matched:
            lines.append(f"{matched.group(1)} pass")
            continue
        lines.append(line)
    return "\n".join(lines)


def _readme_python_snippets() -> list[tuple[int, str, str]]:
    text = README_PATH.read_text(encoding="utf-8")
    snippets: list[tuple[int, str, str]] = []
    for index, raw in enumerate(_PYTHON_FENCE.findall(text), start=1):
        snippets.append((index, raw, _normalize_snippet(raw)))
    return snippets


README_SNIPPETS = _readme_python_snippets()


@pytest.fixture
def bundled_db():
    """Point the stores at the packaged database built by scripts.lifecycle.build.build_db."""
    set_database_path(None)
    reload_stores()
    db_path = get_database_path()
    if not db_path.exists():
        pytest.fail(
            f"Bundled database not found at {db_path}. Build it with: uv run python -m scripts.lifecycle.build.build_db"
        )
    yield db_path
    set_database_path(None)
    reload_stores()


def test_readme_contains_python_examples():
    """Guard against the extractor accidentally matching nothing."""
    assert len(README_SNIPPETS) >= 4
    joined = "\n".join(raw for _, raw, _ in README_SNIPPETS)
    assert 'companies.search(status="Activa")' in joined
    assert 'companies.get(company_key="C0001")' in joined
    assert 'products.search_by_company("C0737")' in joined


@pytest.mark.parametrize(
    ("index", "raw", "source"),
    README_SNIPPETS,
    ids=[f"snippet-{index}" for index, _, _ in README_SNIPPETS],
)
def test_readme_python_snippet_runs(index: int, raw: str, source: str, bundled_db: Path) -> None:
    """Each README Python block runs against the bundled database without errors."""
    compile(source, f"<README.md snippet {index}>", "exec")
    namespace = {"__name__": f"readme_snippet_{index}"}
    exec("from insurance_product_data_sp import companies, distributors, branches, products", namespace)
    exec(source, namespace)


def _searchable_fields_rows(readme: str) -> dict[str, set[str]]:
    """Parse the searchable-fields table, not the rest of the README."""
    header = re.search(r"^\| Store \| Searchable fields \|", readme, re.MULTILINE)
    assert header is not None, "README is missing the searchable-fields table"
    rows: dict[str, set[str]] = {}
    field_re = re.compile(r"`([^`]+)`")
    for line in readme[header.start() :].splitlines()[1:]:
        stripped = line.strip()
        if not stripped.startswith("|"):
            break
        if re.match(r"^\|\s*-+", stripped):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 2:
            continue
        store = field_re.fullmatch(cells[0])
        if store is None:
            continue
        rows[store.group(1)] = set(field_re.findall(cells[1]))
    return rows


def test_readme_lists_every_searchable_field() -> None:
    """Each store's searchable-fields row stays in lockstep with the store API."""
    rows = _searchable_fields_rows(README_PATH.read_text(encoding="utf-8"))
    stores = {
        "companies": CompanyDatabase(),
        "distributors": DistributorDatabase(),
        "branches": BranchDatabase(),
        "products": ProductDatabase(),
    }
    assert set(rows) == set(stores)
    for name, store in stores.items():
        assert tuple(sorted(rows[name])) == store.searchable_fields(), f"README row for {name} does not match the API"
