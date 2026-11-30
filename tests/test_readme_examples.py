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
    """Point the stores at the packaged database built by scripts.build_db."""
    set_database_path(None)
    reload_stores()
    db_path = get_database_path()
    if not db_path.exists():
        pytest.fail(f"Bundled database not found at {db_path}. Build it with: uv run python -m scripts.build_db")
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


def test_readme_lists_every_searchable_field() -> None:
    """The searchable-fields table stays in lockstep with the store API."""
    readme = README_PATH.read_text(encoding="utf-8")
    stores = {
        "companies": CompanyDatabase(),
        "distributors": DistributorDatabase(),
        "branches": BranchDatabase(),
        "products": ProductDatabase(),
    }
    for name, store in stores.items():
        fields = store.searchable_fields()
        assert fields, f"{name} should expose searchable fields"
        for field in fields:
            assert f"`{field}`" in readme, f"README is missing searchable field {name}.{field}"
