"""Tests for process_pdfs run logging and conversion entry points."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from scripts.lifecycle.extract import process_pdfs
from scripts.utils.document_cache import DocumentCache

PDF = b"%PDF-1.4\n" + b"x" * 200


def _write_documents(folder: Path, records: list[dict]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "documents.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def _company_with_cached_pdf(tmp_path, cache: DocumentCache) -> Path:
    pdf_sha = "a" * 64
    pdf_path = cache.get_pdf_path(pdf_sha)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(PDF)
    company = tmp_path / "company"
    _write_documents(
        company,
        [
            {
                "product_id": "urn:X0001-01",
                "product_name": "hogar",
                "filename": "a.pdf",
                "doc_type": "ipid",
                "pdf_sha256": pdf_sha,
                "markdown_sha256": "stale",
            },
        ],
    )
    return company


def test_run_log_matches_data_integrity_schema(tmp_path, monkeypatch):
    """process_pdfs run records must satisfy CI's runs.jsonl schema (script + started_at)."""
    from scripts.ci.check_data_integrity import validate_jsonl_file
    from scripts.utils.jsonl import load_jsonl

    cache = DocumentCache(tmp_path / "cache")
    monkeypatch.setenv("INSURANCE_DOCS_CACHE", str(tmp_path / "cache"))
    company = _company_with_cached_pdf(tmp_path, cache)
    monkeypatch.setattr(process_pdfs, "find_company_folder", lambda key: company)

    with patch("scripts.utils.pdf_processing.MarkItDown") as mock:
        result = MagicMock()
        result.text_content = "Texto del IPID " * 20
        mock.return_value.convert.return_value = result
        results = process_pdfs.process_company_pdfs("X0001", save_summary=False, source="cache", force=True)

    assert sum(len(v) for v in results.values()) == 1
    assert results["hogar"][0].success

    runs_path = tmp_path / "isolated-data" / "runs.jsonl"
    errors, _warnings = validate_jsonl_file(runs_path, "started_at", ["script", "started_at"])
    assert errors == []

    runs = load_jsonl(runs_path)
    assert len(runs) == 1
    record = runs[0]
    assert record["script"] == process_pdfs.SCRIPT_NAME
    assert "started_at" in record and "finished_at" in record
    assert "event_type" not in record
    assert "timestamp" not in record
    assert record["counts"]["processed"] == 1
    assert record["counts"]["successful"] == 1
    assert record["counts"]["failed"] == 0
    assert record["counts"]["validation_failed"] == 0
    assert record["details"]["company_key"] == "X0001"
    assert record["details"]["source"] == "cache"
    assert record["details"]["failures"] == []
    assert record["error"] is None


def test_run_log_records_validation_failures(tmp_path, monkeypatch):
    """A block-page conversion is one failed run entry, not an old event_type line."""
    from scripts.ci.check_data_integrity import validate_jsonl_file
    from scripts.utils.jsonl import load_jsonl

    cache = DocumentCache(tmp_path / "cache")
    monkeypatch.setenv("INSURANCE_DOCS_CACHE", str(tmp_path / "cache"))
    company = _company_with_cached_pdf(tmp_path, cache)
    monkeypatch.setattr(process_pdfs, "find_company_folder", lambda key: company)

    with patch("scripts.utils.pdf_processing.MarkItDown") as mock:
        result = MagicMock()
        result.text_content = "# Pardon Our Interruption\n\nPlease stand by while we check your browser.\n" + (
            "Please wait. " * 20
        )
        mock.return_value.convert.return_value = result
        process_pdfs.process_company_pdfs("X0001", save_summary=False, source="cache", force=True)

    runs_path = tmp_path / "isolated-data" / "runs.jsonl"
    errors, _warnings = validate_jsonl_file(runs_path, "started_at", ["script", "started_at"])
    assert errors == []
    record = load_jsonl(runs_path)[0]
    assert record["script"] == process_pdfs.SCRIPT_NAME
    assert record["counts"]["processed"] == 1
    assert record["counts"]["successful"] == 0
    assert record["counts"]["failed"] == 1
    assert record["counts"]["validation_failed"] == 1
    assert len(record["details"]["failures"]) == 1
    assert "block page" in record["details"]["failures"][0]["reason"].lower()
    assert record["details"]["failures"][0]["product_name"] == "hogar"
