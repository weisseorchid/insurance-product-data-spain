"""Packaging metadata and build-hook contracts."""

from __future__ import annotations

from pathlib import Path

from scripts.lifecycle.build.hatch_build import (
    MIN_DB_BYTES,
    REQUIRED_TABLE_COLUMNS,
    db_has_required_schema,
    db_is_complete,
    missing_schema_columns,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _pyproject() -> str:
    return (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_core_dependencies_are_library_only() -> None:
    text = _pyproject()
    core_start = text.index("# The published library only needs these.")
    core = text[core_start : text.index("[project.optional-dependencies]")]
    assert "pydantic>=2.0.0" in core
    assert "sqlmodel>=0.0.22" in core
    assert "markitdown" not in core
    assert "requests" not in core
    assert "google-genai" not in core
    assert "mistralai" not in core

    pipeline = text[text.index("pipeline = [") : text.index("sync = [")]
    pipeline_packages = (
        "markitdown[pdf]",
        "google-genai",
        "mistralai",
        "requests",
        "beautifulsoup4",
        "loguru",
        "python-dotenv",
    )
    for name in pipeline_packages:
        assert name in pipeline


def test_project_urls_point_at_the_real_repo() -> None:
    text = _pyproject()
    urls = text[text.index("[project.urls]") : text.index("[tool.hatch.version]")]
    assert urls.count("github.com/weisseorchid/insurance-product-data-spain") >= 3
    assert "insurance-product-data-SP" not in urls


def test_notice_attributes_dgsfp_and_analyses() -> None:
    notice = (REPO_ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "DGSFP" in notice
    assert "https://rrpp.dgsfp.mineco.es/" in notice
    assert "AI-generated" in notice
    assert "not the insurers' official documents" in notice


def test_py_typed_marker_exists() -> None:
    assert (REPO_ROOT / "insurance_product_data_sp" / "py.typed").is_file()


def test_sdist_includes_product_tree_and_excludes_runs() -> None:
    text = _pyproject()
    sdist = text[text.index("[tool.hatch.build.targets.sdist]") : text.index("[tool.ruff]")]
    assert '"data/products_by_insurance_company/**"' in sdist
    assert '"NOTICE"' in sdist
    assert '"data/runs.jsonl"' in sdist
    assert '"data/*.jsonl"' in sdist
    assert "exclude" in sdist


def test_hatch_hook_is_configured() -> None:
    text = _pyproject()
    assert 'path = "scripts/lifecycle/build/hatch_build.py"' in text
    build_system = text[text.index("[build-system]") : text.index("[project]")]
    assert "pydantic>=2.0.0" in build_system
    assert "sqlmodel>=0.0.22" in build_system


def _write_schema(path: Path, omit: dict[str, set[str]] | None = None) -> None:
    import sqlite3

    with sqlite3.connect(path) as conn:
        for table, columns in REQUIRED_TABLE_COLUMNS.items():
            keep = columns if omit is None else columns - omit.get(table, set())
            defs = ", ".join(f'"{column}" TEXT' for column in sorted(keep))
            conn.execute(f"CREATE TABLE {table} ({defs})")
        conn.commit()


def test_db_is_complete_rejects_missing_tiny_and_stale_files(tmp_path: Path) -> None:
    missing = tmp_path / "insurance.db"
    assert db_is_complete(missing) is False
    assert db_has_required_schema(missing) is False

    tiny = tmp_path / "tiny.db"
    tiny.write_bytes(b"0" * 1024)
    assert db_is_complete(tiny) is False

    large_without_schema = tmp_path / "large.db"
    large_without_schema.write_bytes(b"0" * MIN_DB_BYTES)
    assert db_is_complete(large_without_schema) is False
    assert db_has_required_schema(large_without_schema) is False

    current_but_tiny = tmp_path / "current.db"
    _write_schema(current_but_tiny)
    assert db_has_required_schema(current_but_tiny) is True
    assert db_is_complete(current_but_tiny) is False


def test_missing_schema_columns_reports_promoted_fields(tmp_path: Path) -> None:
    stale = tmp_path / "stale.db"
    _write_schema(stale, omit={"companies": {"status", "province"}, "branches": {"category"}})
    missing = missing_schema_columns(stale)
    assert missing["companies"] == frozenset({"status", "province"})
    assert missing["branches"] == frozenset({"category"})
    assert "distributors" not in missing
    assert "products" not in missing


def test_prepare_build_rebuilds_outdated_schema(tmp_path, monkeypatch) -> None:
    import scripts.lifecycle.build.prepare_build as prepare_build

    _write_schema(tmp_path / "insurance.db", omit={"companies": {"status"}})
    called: list[Path] = []

    def fake_build() -> Path:
        built = tmp_path / "insurance.db"
        called.append(built)
        return built

    monkeypatch.setattr(prepare_build, "PACKAGE_DATA_PATH", tmp_path)
    monkeypatch.setattr(prepare_build, "build_database", fake_build)
    assert prepare_build.main() == 0
    assert called
