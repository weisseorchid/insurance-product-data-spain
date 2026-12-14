"""Tests for the npm data package generator."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from sqlmodel import Session, create_engine

from insurance_product_data_sp import __version__
from insurance_product_data_sp.core.db import reload_stores
from insurance_product_data_sp.core.engine import init_database, set_database_path
from insurance_product_data_sp.models import BranchTable, CompanyTable, DistributorTable, ProductTable
from insurance_product_data_sp.models.products import ProductBranchAssociation
from insurance_product_data_sp.schemas.insurance_product import InsuranceProduct
from scripts.ci.check_npm_package import check_aggregates, check_forbidden_files, check_manifest
from scripts.lifecycle.build.build_aggregates import AGGREGATE_SPECS, SUPPRESSION_ENV_VAR
from scripts.lifecycle.build.build_npm import (
    FORBIDDEN_OUTPUT_NAMES,
    LEGAL_MEDIATOR_CLASSES,
    NATURAL_MEDIATOR_CLASSES,
    PACKAGE_NAME,
    assert_allowed_output_name,
    build_npm_package,
    collect_json_schema,
    emit_typescript,
    is_legal_person_distributor,
    json_dumps,
    sha256_bytes,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
NPM_PACKAGE_DIR = REPO_ROOT / "npm"

MINIMAL_ANALYSIS = {
    "product_summary": {
        "product_type": "Seguro de Hogar",
        "description_es": "Producto de prueba",
        "insurance_company": "Test Insurance Company 1",
    },
    "coverages": [],
    "exclusions": [],
    "limits_and_restrictions": [],
    "obligations": {},
    "contract_terms": {"duration": "Annual", "renewal_type": "automatic"},
    "geographic_coverage": {"primary_territory": "Spain"},
    "source_documents": [],
}


@pytest.fixture
def npm_fixture_db(tmp_path: Path):
    """Small store fixture covering companies, branches, products and distributors."""
    db_path = tmp_path / "test_insurance.db"
    set_database_path(db_path)
    init_database(db_path)
    engine = create_engine(f"sqlite:///{db_path}")
    with Session(engine) as session:
        companies = [
            {
                "company_key": "C0001",
                "nif": "A28000001",
                "denomination": "Test Insurance Company 1",
                "status": "Activa",
                "province": "Madrid",
                "details_json": {
                    "company_key": "C0001",
                    "denomination": "Test Insurance Company 1",
                    "nif": "A28000001",
                    "status": "Activa",
                    "province": "Madrid",
                    "autonomous_community": "Madrid",
                    "website": "https://test1.example.com",
                    "is_synthetic": False,
                },
            },
            {
                "company_key": "C0737",
                "nif": "A28007748",
                "denomination": "Test Insurance Company 737",
                "status": "Activa",
                "province": "Valencia",
                "details_json": {
                    "company_key": "C0737",
                    "denomination": "Test Insurance Company 737",
                    "nif": "A28007748",
                    "status": "Activa",
                    "province": "Valencia",
                    "is_synthetic": False,
                },
            },
        ]
        for row in companies:
            session.add(CompanyTable(**row))

        session.add(
            BranchTable(
                code="09",
                category="non_life",
                name_es="Incendios y elementos naturales",
                name_en="Fire and natural forces",
                details_json={
                    "code": "09",
                    "name_es": "Incendios y elementos naturales",
                    "name_en": "Fire and natural forces",
                    "category": "non_life",
                },
            )
        )

        distributors = [
            {
                "distributor_key": "D-LEGAL",
                "name": "Agencia Legal S.L.",
                "status": "Activa",
                "province": "Madrid",
                "mediator_class": "Agente exclusivo PJ",
                "details_json": {
                    "distributor_key": "D-LEGAL",
                    "name": "Agencia Legal S.L.",
                    "status": "Activa",
                    "province": "Madrid",
                    "mediator_class": "Agente exclusivo PJ",
                    "address": "Calle Mayor 1",
                },
            },
            {
                "distributor_key": "D-NATURAL",
                "name": "JUAN GARCIA",
                "status": "Activa",
                "province": "Sevilla",
                "mediator_class": "Agente exclusivo PF",
                "details_json": {
                    "distributor_key": "D-NATURAL",
                    "name": "JUAN GARCIA",
                    "status": "Activa",
                    "province": "Sevilla",
                    "mediator_class": "Agente exclusivo PF",
                    "address": "Calle Falsa 123",
                },
            },
            {
                "distributor_key": "D-UNKNOWN",
                "name": None,
                "status": None,
                "province": None,
                "mediator_class": None,
                "details_json": {
                    "distributor_key": "D-UNKNOWN",
                    "mediator_class": None,
                },
            },
        ]
        for row in distributors:
            session.add(DistributorTable(**row))

        analyzed = {
            "product_id": "urn:C0001-01",
            "company_key": "C0001",
            "product_name": "seguro_hogar",
            "branches": ["09"],
            "source_url": "https://example.com/hogar",
            "document_references": [],
            "analysis_path": "analysis/seguro_hogar.json",
            "fetched_at": "2026-01-01T00:00:00Z",
            "metadata": {},
            "source_urls": [],
            "analysis": MINIMAL_ANALYSIS,
        }
        bare = {
            "product_id": "urn:C0737-01",
            "company_key": "C0737",
            "product_name": "seguro_basico",
            "branches": ["09"],
            "source_url": None,
            "document_references": [],
            "analysis_path": None,
            "fetched_at": "2026-01-02T00:00:00Z",
            "metadata": {},
            "source_urls": [],
        }
        for payload in (analyzed, bare):
            product = InsuranceProduct.model_validate(payload)
            session.add(
                ProductTable(
                    product_id=product.product_id,
                    product_name=product.product_name,
                    company_key=product.company_key,
                    fetched_at=product.fetched_at,
                    details_json=product.model_dump(mode="json"),
                )
            )
            session.add(ProductBranchAssociation(product_id=product.product_id, branch_code="09"))
        session.commit()

    reload_stores()
    yield db_path
    set_database_path(None)
    reload_stores()


def _package_dir(tmp_path: Path) -> Path:
    """Copy committed npm package metadata into a temporary package directory."""
    package_dir = tmp_path / "npm"
    package_dir.mkdir(parents=True)
    shutil.copy(NPM_PACKAGE_DIR / "package.json", package_dir / "package.json")
    shutil.copy(NPM_PACKAGE_DIR / "LICENSE", package_dir / "LICENSE")
    shutil.copy(NPM_PACKAGE_DIR / "NOTICE", package_dir / "NOTICE")
    shutil.copytree(NPM_PACKAGE_DIR / "src", package_dir / "src")
    return package_dir


def _build(tmp_path: Path, **kwargs):
    package_dir = _package_dir(tmp_path)
    manifest = build_npm_package(
        package_dir=package_dir,
        generated_at=kwargs.pop("generated_at", "2026-12-01T00:00:00Z"),
        git_commit=kwargs.pop("git_commit", "deadbeef"),
        sync_version=kwargs.pop("sync_version", False),
        **kwargs,
    )
    return package_dir, package_dir / "dist", manifest


def test_output_is_deterministic(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, first_dist, _ = _build(tmp_path / "a")
    _, second_dist, _ = _build(tmp_path / "b")
    first_files = {path.relative_to(first_dist): path.read_bytes() for path in first_dist.rglob("*") if path.is_file()}
    second_files = {
        path.relative_to(second_dist): path.read_bytes() for path in second_dist.rglob("*") if path.is_file()
    }
    assert first_files.keys() == second_files.keys()
    for relative, content in first_files.items():
        assert content == second_files[relative], f"mismatch in {relative}"
    # Compacting with sorted keys is part of the contract.
    companies = json.loads((first_dist / "companies.json").read_text(encoding="utf-8"))
    raw = (first_dist / "companies.json").read_text(encoding="utf-8")
    assert raw == json_dumps(companies) + "\n"
    assert [row["company_key"] for row in companies] == ["C0001", "C0737"]


def test_manifest_matches_written_files(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, manifest = _build(tmp_path)
    assert manifest.name == PACKAGE_NAME
    assert manifest.version == __version__
    assert manifest.generated_at == "2026-12-01T00:00:00Z"
    assert manifest.git_commit == "deadbeef"
    assert manifest.include_distributors == "none"
    assert manifest.counts == {
        "companies": 2,
        "branches": 1,
        "products": 2,
        "products_with_analysis": 1,
        "distributors": 0,
    }
    errors: list[str] = []
    check_manifest(dist, errors)
    assert errors == []
    for relative, entry in manifest.files.items():
        data = (dist / relative).read_bytes()
        assert entry.bytes == len(data)
        assert entry.sha256 == sha256_bytes(data)
    assert "manifest.json" not in manifest.files
    assert (dist / "manifest.json").is_file()


def test_distributors_excluded_by_default(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, manifest = _build(tmp_path)
    assert not (dist / "distributors.json").exists()
    assert manifest.counts["distributors"] == 0
    tree = {path.name for path in dist.rglob("*") if path.is_file()}
    assert "distributors.json" not in tree


def test_include_distributors_legal_only(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, manifest = _build(tmp_path, include_distributors="legal-only")
    payload = json.loads((dist / "distributors.json").read_text(encoding="utf-8"))
    assert [row["distributor_key"] for row in payload] == ["D-LEGAL"]
    assert payload[0]["mediator_class"] == "Agente exclusivo PJ"
    assert manifest.counts["distributors"] == 1
    assert manifest.include_distributors == "legal-only"


def test_include_distributors_all(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, manifest = _build(tmp_path, include_distributors="all")
    payload = json.loads((dist / "distributors.json").read_text(encoding="utf-8"))
    assert [row["distributor_key"] for row in payload] == ["D-LEGAL", "D-NATURAL", "D-UNKNOWN"]
    assert manifest.counts["distributors"] == 3


def test_no_forbidden_files(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, _ = _build(tmp_path)
    errors: list[str] = []
    check_forbidden_files(dist, errors)
    assert errors == []
    names = {path.name for path in dist.rglob("*") if path.is_file()}
    assert names.isdisjoint(FORBIDDEN_OUTPUT_NAMES)
    assert not any(name.endswith((".pdf", ".md")) for name in names)
    for forbidden in ("runs.jsonl", "gaps.json", "documents.jsonl", "insurance.db", "notes.md", "policy.pdf"):
        with pytest.raises(ValueError, match="forbidden"):
            assert_allowed_output_name(forbidden)


def test_products_index_omits_analysis_body(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, _ = _build(tmp_path)
    index = json.loads((dist / "products/index.json").read_text(encoding="utf-8"))
    by_id = {row["product_id"]: row for row in index}
    assert "analysis" not in by_id["urn:C0001-01"]
    assert by_id["urn:C0001-01"]["has_analysis"] is True
    assert by_id["urn:C0737-01"]["has_analysis"] is False
    all_products = json.loads((dist / "products.json").read_text(encoding="utf-8"))
    analysed = next(row for row in all_products if row["product_id"] == "urn:C0001-01")
    assert analysed["analysis"]["product_summary"]["product_type"] == "Seguro de Hogar"
    by_company = json.loads((dist / "products/by-company/C0001.json").read_text(encoding="utf-8"))
    assert len(by_company) == 1
    assert by_company[0]["analysis"] is not None
    slim = json.loads((dist / "companies.slim.json").read_text(encoding="utf-8"))
    assert slim[0]["company_key"] == "C0001"
    assert "executives" not in slim[0]
    assert slim[0]["website"] == "https://test1.example.com"


def test_generated_types_use_python_field_names(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, _ = _build(tmp_path)
    dts = (dist / "types/index.d.ts").read_text(encoding="utf-8")
    for name in (
        "InsuranceCompanyDetails",
        "InsuranceCompanySlim",
        "InsuranceBranch",
        "InsuranceProduct",
        "InsuranceProductIndexEntry",
        "ProductAnalysis",
        "InsuranceDistributorDetails",
        "NpmManifest",
        "CoverageCategory",
    ):
        assert name in dts
    assert "company_key" in dts
    assert "distributor_key" in dts
    assert "has_analysis" in dts
    # Aliases must not replace the Python field names used in model_dump().
    assert "company_key: string" in dts
    schema = json.loads((dist / "types/schema.json").read_text(encoding="utf-8"))
    assert "InsuranceCompanyDetails" in schema["$defs"]
    assert "company_key" in schema["$defs"]["InsuranceCompanyDetails"]["properties"]
    assert "clave" not in schema["$defs"]["InsuranceCompanyDetails"]["properties"]


def test_emit_typescript_is_deterministic() -> None:
    schema = collect_json_schema("0.1.0")
    first = emit_typescript(schema, "0.1.0")
    second = emit_typescript(collect_json_schema("0.1.0"), "0.1.0")
    assert first == second
    assert first.endswith("\n")
    assert "export interface InsuranceCompanyDetails" in first
    assert 'export type CoverageCategory = "basic" | "optional" | "included_service"' in first


def test_helper_embeds_package_version(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, _ = _build(tmp_path)
    source = (dist / "index.js").read_text(encoding="utf-8")
    typings = (dist / "index.d.ts").read_text(encoding="utf-8")
    assert f'export const VERSION = "{__version__}"' in source
    assert "__VERSION__" not in source
    assert "loadCompanies" in typings
    assert "getCompany" in typings
    license_text = (dist / "LICENSE").read_text(encoding="utf-8")
    notice_text = (dist / "NOTICE").read_text(encoding="utf-8")
    assert license_text == (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "DGSFP" in notice_text


def test_legal_and_natural_mediator_classes_are_disjoint() -> None:
    assert LEGAL_MEDIATOR_CLASSES.isdisjoint(NATURAL_MEDIATOR_CLASSES)
    from insurance_product_data_sp.schemas.insurance_distributors import InsuranceDistributorDetails

    legal = InsuranceDistributorDetails.model_validate(
        {"distributor_key": "X", "mediator_class": "Corredor de Seguros PJ"}
    )
    natural = InsuranceDistributorDetails.model_validate(
        {"distributor_key": "Y", "mediator_class": "Agente exclusivo PF"}
    )
    unknown = InsuranceDistributorDetails.model_validate({"distributor_key": "Z"})
    assert is_legal_person_distributor(legal) is True
    assert is_legal_person_distributor(natural) is False
    assert is_legal_person_distributor(unknown) is False


def test_committed_package_json_is_in_lockstep_with_python() -> None:
    payload = json.loads((NPM_PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
    assert payload["name"] == PACKAGE_NAME
    assert payload["version"] == __version__
    assert payload["license"] == "Apache-2.0"
    assert payload["type"] == "module"
    assert payload["sideEffects"] is False
    assert payload["files"] == ["dist"]
    exports = payload["exports"]
    assert "./companies.json" in exports
    assert "./branches.json" in exports
    assert "./products.json" in exports
    assert "./manifest.json" in exports
    assert "./types" in exports
    assert "./distributors.json" not in exports
    for spec in AGGREGATE_SPECS:
        assert exports[spec.export_key] == {
            "types": f"./dist/types/aggregates.{spec.name}.json.d.ts",
            "import": f"./dist/{spec.relative_path}",
            "default": f"./dist/{spec.relative_path}",
        }
    assert (NPM_PACKAGE_DIR / "LICENSE").read_bytes() == (REPO_ROOT / "LICENSE").read_bytes()
    assert (NPM_PACKAGE_DIR / "NOTICE").read_bytes() == (REPO_ROOT / "NOTICE").read_bytes()


@pytest.mark.skipif(shutil.which("node") is None, reason="node is required to run the helper")
def test_helper_loads_json_in_node(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, _ = _build(tmp_path)
    package = tmp_path / "pkg"
    package.mkdir()
    shutil.copytree(dist, package / "dist")
    script = package / "run.mjs"
    script.write_text(
        "import { loadCompanies, getCompany, loadManifest, getPackageVersion, loadAggregate } from './dist/index.js';\n"
        "const companies = await loadCompanies();\n"
        "const company = await getCompany('C0001');\n"
        "const manifest = await loadManifest();\n"
        "if (companies.length !== 2) throw new Error('expected 2 companies');\n"
        "if (company?.company_key !== 'C0001') throw new Error('missing C0001');\n"
        "if (manifest.counts.companies !== 2) throw new Error('bad manifest');\n"
        "if (!getPackageVersion()) throw new Error('missing version');\n"
        "const byCountry = await loadAggregate('companies_by_country');\n"
        "if (!Array.isArray(byCountry)) throw new Error('bad aggregate');\n"
        "console.log(JSON.stringify({\n"
        "  companies: companies.length,\n"
        "  key: company.company_key,\n"
        "  version: getPackageVersion(),\n"
        "}));\n",
        encoding="utf-8",
    )
    result = subprocess.run(["node", str(script)], check=True, capture_output=True, text=True)
    payload = json.loads(result.stdout)
    assert payload == {"companies": 2, "key": "C0001", "version": __version__}


def _aggregate_rows(dist: Path, name: str) -> list[dict]:
    return json.loads((dist / "aggregates" / f"{name}.json").read_text(encoding="utf-8"))


def test_aggregates_are_written_listed_and_typed(npm_fixture_db: Path, tmp_path: Path) -> None:
    package_dir, dist, manifest = _build(tmp_path)
    assert set(manifest.aggregates) == {spec.name for spec in AGGREGATE_SPECS}
    for spec in AGGREGATE_SPECS:
        entry = manifest.aggregates[spec.name]
        assert entry.file == spec.relative_path
        assert entry.generated_at == "2026-12-01T00:00:00Z"
        assert entry.source == spec.source
        assert entry.rows == len(_aggregate_rows(dist, spec.name))
        assert manifest.files[spec.relative_path].sha256 == entry.sha256
        assert manifest.files[spec.relative_path].bytes == entry.bytes
        assert (dist / f"types/aggregates.{spec.name}.json.d.ts").is_file()
        assert spec.model.__name__ in (dist / "types/index.d.ts").read_text(encoding="utf-8")
    assert "AggregateDatasets" in (dist / "types/index.d.ts").read_text(encoding="utf-8")
    errors: list[str] = []
    check_manifest(dist, errors)
    package_json = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
    check_aggregates(dist, json.loads((dist / "manifest.json").read_text(encoding="utf-8")), package_json, errors)
    assert errors == []


def test_aggregates_suppress_small_distributor_cells_by_default(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, manifest = _build(tmp_path)
    entry = manifest.aggregates["distributors_by_province"]
    assert entry.suppression_threshold == 5
    rows = _aggregate_rows(dist, "distributors_by_province")
    assert len(rows) == 3  # one cell per fixture distributor, all below the threshold but kept
    assert all(row["count"] is None and row["suppressed"] for row in rows)
    assert entry.rows == 3 and entry.suppressed_rows == 3
    # Insurer datasets are never suppressed.
    assert manifest.aggregates["companies_by_province"].suppression_threshold is None
    assert manifest.aggregates["companies_by_province"].suppressed_rows == 0


def test_suppression_threshold_argument_and_environment(
    npm_fixture_db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, dist, manifest = _build(tmp_path / "arg", suppression_threshold=1)
    assert manifest.aggregates["distributors_by_province"].suppression_threshold == 1
    assert all(row["count"] == 1 and not row["suppressed"] for row in _aggregate_rows(dist, "distributors_by_province"))
    monkeypatch.setenv(SUPPRESSION_ENV_VAR, "2")
    _, _, from_env = _build(tmp_path / "env")
    assert from_env.aggregates["distributors_by_province"].suppression_threshold == 2
    _, _, flag_wins = _build(tmp_path / "flag", suppression_threshold=3)
    assert flag_wins.aggregates["distributors_by_province"].suppression_threshold == 3


def test_aggregates_never_contain_distributor_details(npm_fixture_db: Path, tmp_path: Path) -> None:
    _, dist, manifest = _build(tmp_path, suppression_threshold=1)
    assert manifest.counts["distributors"] == 0
    assert not (dist / "distributors.json").exists()
    for path in (dist / "aggregates").glob("*.json"):
        text = path.read_text(encoding="utf-8")
        for secret in ("JUAN GARCIA", "Calle Falsa", "Calle Mayor", "Agencia Legal", "D-NATURAL", "D-LEGAL"):
            assert secret not in text, f"{secret} leaked into {path.name}"


def test_check_aggregates_flags_inconsistent_suppression(npm_fixture_db: Path, tmp_path: Path) -> None:
    package_dir, dist, _ = _build(tmp_path)
    package_json = json.loads((package_dir / "package.json").read_text(encoding="utf-8"))
    manifest = json.loads((dist / "manifest.json").read_text(encoding="utf-8"))
    path = dist / "aggregates" / "distributors_by_province.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    rows[0]["count"] = 2  # a small count leaking through while still flagged suppressed
    path.write_text(json.dumps(rows), encoding="utf-8")
    errors: list[str] = []
    check_aggregates(dist, manifest, package_json, errors)
    assert any("suppressed row still carries a count" in message for message in errors)
    manifest_errors: list[str] = []
    check_manifest(dist, manifest_errors)  # the edited file no longer matches its recorded hash
    assert any("sha256" in message for message in manifest_errors)
