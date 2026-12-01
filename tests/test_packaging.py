"""Packaging metadata and build-hook contracts."""

from __future__ import annotations

from pathlib import Path

from scripts.hatch_build import MIN_DB_BYTES, db_is_complete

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
    assert 'path = "scripts/hatch_build.py"' in text
    build_system = text[text.index("[build-system]") : text.index("[project]")]
    assert "pydantic>=2.0.0" in build_system
    assert "sqlmodel>=0.0.22" in build_system


def test_db_is_complete_rejects_missing_and_tiny_files(tmp_path: Path) -> None:
    missing = tmp_path / "insurance.db"
    assert db_is_complete(missing) is False

    tiny = tmp_path / "tiny.db"
    tiny.write_bytes(b"0" * 1024)
    assert db_is_complete(tiny) is False

    complete = tmp_path / "complete.db"
    complete.write_bytes(b"0" * MIN_DB_BYTES)
    assert db_is_complete(complete) is True
