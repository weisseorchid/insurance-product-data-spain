"""Tests for scripts.lifecycle.ingest.sync_data output format."""

from pathlib import Path

import scripts.lifecycle.ingest.sync_data as sync_data
from scripts.utils.jsonl import load_jsonl


def _patch_paths(monkeypatch, data_dir: Path, package_dir: Path) -> None:
    data_dir.mkdir()
    package_dir.mkdir()
    monkeypatch.setattr(sync_data, "INSURANCE_COMPANIES_JSONL", data_dir / "insurance_companies.jsonl")
    monkeypatch.setattr(sync_data, "INSURANCE_DISTRIBUTORS_JSONL", data_dir / "insurance_distributors.jsonl")


def _stub_fetchers(monkeypatch, *, companies, distributors) -> None:
    monkeypatch.setattr(sync_data, "get_insurance_companies", lambda: companies)
    monkeypatch.setattr(sync_data, "enrich_insurance_companies", lambda items, verbose=False: items)
    monkeypatch.setattr(sync_data, "get_insurance_distributors", lambda: distributors)
    monkeypatch.setattr(sync_data, "enrich_insurance_distributors", lambda items, verbose=False: items)


def test_sync_data_writes_jsonl_only(tmp_path, monkeypatch):
    """sync_data updates JSONL (and the DB) and does not write legacy .json files."""
    data_dir = tmp_path / "data"
    package_dir = tmp_path / "package-data"
    _patch_paths(monkeypatch, data_dir, package_dir)
    _stub_fetchers(
        monkeypatch,
        companies=[{"clave": "C0001", "denomination": "Foo Seguros"}],
        distributors=[{"clave": "D0001", "name": "Bar Mediacion"}],
    )
    db_path = package_dir / "insurance.db"
    monkeypatch.setattr(sync_data, "build_database", lambda: db_path)

    assert sync_data.run() == 0

    companies = load_jsonl(data_dir / "insurance_companies.jsonl")
    distributors = load_jsonl(data_dir / "insurance_distributors.jsonl")
    assert companies[0]["company_key"] == "C0001"
    assert distributors[0]["distributor_key"] == "D0001"

    assert not (data_dir / "insurance_companies.json").exists()
    assert not (data_dir / "insurance_distributors.json").exists()
    assert not (data_dir / "insurance_branches.json").exists()
    assert list(data_dir.glob("*.json")) == []
    assert list(package_dir.glob("*.json")) == []


def test_sync_data_skips_db_rebuild_when_validation_fails(tmp_path, monkeypatch):
    """Invalid records still go to JSONL only; the legacy JSON files are not created."""
    data_dir = tmp_path / "data"
    package_dir = tmp_path / "package-data"
    _patch_paths(monkeypatch, data_dir, package_dir)
    _stub_fetchers(
        monkeypatch,
        companies=[{"clave": "C0001", "company_key": "C0001", "is_synthetic": "not-a-bool"}],
        distributors=[{"clave": "D0001", "name": "Bar Mediacion"}],
    )
    built = {"called": False}

    def _should_not_build():
        built["called"] = True
        return package_dir / "insurance.db"

    monkeypatch.setattr(sync_data, "build_database", _should_not_build)

    assert sync_data.run() == 1
    assert built["called"] is False
    assert (data_dir / "insurance_companies.jsonl").exists()
    assert not (data_dir / "insurance_companies.json").exists()
    assert not (data_dir / "insurance_distributors.json").exists()
