"""build_database writes promoted search columns from a small fixture."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlmodel import Session, create_engine, select

from insurance_product_data_sp.core.db import reload_stores
from insurance_product_data_sp.core.engine import set_database_path
from insurance_product_data_sp.models import BranchTable, CompanyTable, DistributorTable
from scripts.lifecycle.build.build_db import build_database


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def built_fixture_db(tmp_path, monkeypatch):
    """Run build_database() against a tiny JSONL fixture in a temp tree."""
    data_dir = tmp_path / "data"
    package_dir = tmp_path / "pkg_data"
    data_dir.mkdir()
    package_dir.mkdir()

    _write_jsonl(
        data_dir / "insurance_companies.jsonl",
        [
            {
                "company_key": "C0001",
                "denomination": "Fixture Insurer",
                "nif": "A11111111",
                "status": "Activa",
                "province": "Madrid",
            }
        ],
    )
    _write_jsonl(
        data_dir / "insurance_distributors.jsonl",
        [
            {
                "distributor_key": "D0001",
                "name": "Fixture Mediator",
                "status": "Activa",
                "province": "Sevilla",
                "mediator_class": "Corredor de Seguros PJ",
            }
        ],
    )
    _write_jsonl(
        data_dir / "insurance_branches.jsonl",
        [
            {"code": "00", "name_es": "Vida", "name_en": "Life", "category": "life"},
            {
                "code": "09",
                "name_es": "Incendio y elementos naturales",
                "name_en": "Fire and natural forces",
                "category": "non_life",
            },
        ],
    )

    import scripts.lifecycle.build.build_db as build_mod
    import scripts.utils.companies as companies_mod

    monkeypatch.setattr(build_mod, "BASE_STORAGE_PATH", data_dir)
    monkeypatch.setattr(build_mod, "PACKAGE_DATA_PATH", package_dir)
    monkeypatch.setattr(build_mod, "INSURANCE_DISTRIBUTORS_JSONL", data_dir / "insurance_distributors.jsonl")
    monkeypatch.setattr(build_mod, "INSURANCE_BRANCHES_JSONL", data_dir / "insurance_branches.jsonl")
    monkeypatch.setattr(companies_mod, "INSURANCE_COMPANIES_JSONL", data_dir / "insurance_companies.jsonl")
    monkeypatch.setattr(companies_mod, "INSURANCE_COMPANIES_JSON", data_dir / "missing_companies.json")

    db_path = package_dir / "insurance.db"
    set_database_path(db_path)
    reload_stores()
    assert build_database() == db_path
    reload_stores()
    yield db_path
    set_database_path(None)
    reload_stores()


def test_build_database_fills_promoted_columns(built_fixture_db: Path) -> None:
    """Promoted columns are written and stay in sync with details_json."""
    engine = create_engine(f"sqlite:///{built_fixture_db}")
    with Session(engine) as session:
        company = session.exec(select(CompanyTable)).one()
        assert company.denomination == "Fixture Insurer"
        assert company.denomination == company.details_json["denomination"]
        assert company.status == company.details_json["status"]
        assert company.province == company.details_json["province"]

        distributor = session.exec(select(DistributorTable)).one()
        assert distributor.name == "Fixture Mediator"
        assert distributor.name == distributor.details_json["name"]
        assert distributor.mediator_class == "Corredor de Seguros PJ"
        assert distributor.mediator_class == distributor.details_json["mediator_class"]

        branches = {row.code: row for row in session.exec(select(BranchTable)).all()}
        assert set(branches) == {"00", "09"}
        assert branches["00"].category == "life"
        assert branches["00"].name_es == "Vida"
        assert branches["00"].name_en == "Life"
        assert branches["09"].category == "non_life"
        assert branches["09"].name_es == "Incendio y elementos naturales"
        assert branches["09"].name_en == "Fire and natural forces"
        for row in branches.values():
            assert row.category == row.details_json["category"]
            assert row.name_es == row.details_json["name_es"]
            assert row.name_en == row.details_json["name_en"]

    from insurance_product_data_sp import branches as branch_store

    life = branch_store.list_life()
    non_life = branch_store.list_non_life()
    assert {branch.code for branch in life} == {"00"}
    assert all(branch.category == "life" and branch.is_life for branch in life)
    assert {branch.code for branch in non_life} == {"09"}
    assert all(branch.category == "non_life" and branch.is_non_life for branch in non_life)
