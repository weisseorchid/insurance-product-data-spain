"""Tests for the anonymous npm aggregates: provinces, suppression and privacy."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from insurance_product_data_sp.schemas import InsuranceCompanyDetails, InsuranceDistributorDetails
from scripts.constants.mediators import (
    LEGAL_MEDIATOR_CLASSES,
    NATURAL_MEDIATOR_CLASSES,
    person_type_for_class,
)
from scripts.constants.provinces import INE_PROVINCES, PROVINCE_NAME_TO_INE, province_to_ine
from scripts.lifecycle.build.build_aggregates import (
    AGGREGATE_SPECS,
    DEFAULT_SUPPRESSION_THRESHOLD,
    FORBIDDEN_AGGREGATE_FIELDS,
    SUPPRESSION_ENV_VAR,
    YEAR_BANDS,
    compute_aggregates,
    country_group,
    resolve_suppression_threshold,
    suppress,
    year_band,
    year_from_dmy,
    year_from_iso,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def _distributor(key: str, **fields) -> InsuranceDistributorDetails:
    return InsuranceDistributorDetails.model_validate({"distributor_key": key, **fields})


def _company(key: str, **fields) -> InsuranceCompanyDetails:
    return InsuranceCompanyDetails.model_validate({"company_key": key, **fields})


def _by_name(results):
    return {result.name: result for result in results}


def _read_jsonl(name: str) -> list[dict]:
    with (DATA_DIR / name).open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


# --- provinces ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("spelling", "code"),
    [
        ("Madrid", "28"),
        ("Vizcaya", "48"),
        ("Bizkaia", "48"),
        ("Alava", "01"),
        ("Álava", "01"),
        ("Alicante", "03"),
        ("Alicante/Alacant", "03"),
        ("Illes Balears", "07"),
        ("Islas Baleares", "07"),
        ("Palmas (Las)", "35"),
        ("Las Palmas", "35"),
        ("Coruña, A", "15"),
        ("Rioja (La)", "26"),
        ("Guipúzcoa", "20"),
        ("Santa Cruz de Tenerife", "38"),
        ("Ceuta", "51"),
        ("Melilla", "52"),
        ("  cádiz ", "11"),
        ("CACERES", "10"),
    ],
)
def test_province_spellings_map_to_zero_padded_ine_codes(spelling: str, code: str) -> None:
    assert province_to_ine(spelling) == code


@pytest.mark.parametrize("value", [None, "", "   ", "Atlantis"])
def test_missing_or_unknown_province_maps_to_none(value: str | None) -> None:
    assert province_to_ine(value) is None


def test_ine_table_is_complete_and_every_province_has_an_alias() -> None:
    assert sorted(INE_PROVINCES) == [f"{number:02d}" for number in range(1, 53)]
    assert set(PROVINCE_NAME_TO_INE.values()) == set(INE_PROVINCES)


def test_every_province_value_in_the_data_maps() -> None:
    values = {row.get("province") for row in _read_jsonl("insurance_distributors.jsonl")}
    values |= {row.get("province") for row in _read_jsonl("insurance_companies.jsonl")}
    unmapped = sorted(value for value in values if value and province_to_ine(value) is None)
    assert unmapped == [], f"add these registry spellings to scripts/constants/provinces.py: {unmapped}"


# --- parsing and configuration ----------------------------------------------


def test_year_parsing() -> None:
    assert year_from_dmy("21/01/2008") == 2008
    assert year_from_dmy("1/2/1999") == 1999
    assert year_from_dmy(None) is None
    assert year_from_dmy("") is None
    assert year_from_dmy("2008-01-21") is None
    assert year_from_iso("2008-07-15T00:00:00") == 2008
    assert year_from_iso("21/01/2008") is None
    assert year_from_iso(None) is None


def test_year_bands_cover_every_year_without_gaps() -> None:
    assert [label for label, _, _ in YEAR_BANDS] == ["<2000", "2000-2009", "2010-2014", "2015-2019", "2020+"]
    assert year_band(None) is None
    expected = {
        1963: "<2000",
        1999: "<2000",
        2000: "2000-2009",
        2009: "2000-2009",
        2010: "2010-2014",
        2014: "2010-2014",
        2015: "2015-2019",
        2019: "2015-2019",
        2020: "2020+",
        2026: "2020+",
    }
    for year, label in expected.items():
        assert year_band(year) == label, year
    assert all(year_band(year) for year in range(1900, 2100))


def test_country_group() -> None:
    assert country_group("España") == "spain"
    assert country_group("Alemania") == "other"
    assert country_group(None) == "unknown"
    assert country_group(" ") == "unknown"


def test_suppression_rule_keeps_cells_and_nulls_small_counts() -> None:
    assert suppress(4, 5) == (None, True)
    assert suppress(1, 5) == (None, True)
    assert suppress(5, 5) == (5, False)
    assert suppress(100, 5) == (100, False)
    assert suppress(1, 1) == (1, False)


def test_threshold_resolution_prefers_flag_then_env_then_default() -> None:
    assert resolve_suppression_threshold(None, {}) == DEFAULT_SUPPRESSION_THRESHOLD == 5
    assert resolve_suppression_threshold(None, {SUPPRESSION_ENV_VAR: "7"}) == 7
    assert resolve_suppression_threshold(3, {SUPPRESSION_ENV_VAR: "7"}) == 3
    with pytest.raises(ValueError, match="at least 1"):
        resolve_suppression_threshold(0, {})
    with pytest.raises(ValueError, match="integer"):
        resolve_suppression_threshold(None, {SUPPRESSION_ENV_VAR: "many"})


def test_person_type_matches_mediator_class_sets() -> None:
    assert {person_type_for_class(item) for item in NATURAL_MEDIATOR_CLASSES} == {"natural"}
    assert {person_type_for_class(item) for item in LEGAL_MEDIATOR_CLASSES} == {"legal"}
    assert person_type_for_class(None) == "unknown"
    assert person_type_for_class("Something new") == "unknown"


def test_every_mediator_class_in_the_data_is_classified() -> None:
    classes = {
        row["mediator_class"] for row in _read_jsonl("insurance_distributors.jsonl") if row.get("mediator_class")
    }
    unclassified = sorted(item for item in classes if person_type_for_class(item) == "unknown")
    assert unclassified == []


# --- aggregation on a small fixture -------------------------------------------


def _fixture_distributors() -> list[InsuranceDistributorDetails]:
    people = []
    # 6 natural persons in Madrid (visible), 2 in Sevilla (suppressed), 1 with no province.
    for index in range(6):
        people.append(
            _distributor(
                f"M{index}",
                name=f"PERSONA MADRID {index}",
                accreditation=f"1234567{index}Z",
                address="Calle Secreta 1",
                mediator_class="Agente exclusivo PF",
                province="Madrid",
                registration_date="05/03/2008",
                operation_scope="N/Nacional",
                agency_contracts=[
                    {"idContrato": 0, "claveDGSFP": "C0001", "fechaAlta": "0001-01-01T00:00:00", "tipo": "Principal"},
                    {"idContrato": 0, "claveDGSFP": "C0001", "fechaAlta": "0001-01-01T00:00:00", "tipo": "Otro"},
                ],
            )
        )
    for index in range(2):
        people.append(
            _distributor(
                f"S{index}",
                name=f"PERSONA SEVILLA {index}",
                mediator_class="Agente exclusivo PF",
                province="Sevilla",
                registration_date="01/01/2024",
                agency_contracts=[{"idContrato": 0, "claveDGSFP": "X9999", "fechaAlta": "x", "tipo": "Principal"}],
            )
        )
    people.append(_distributor("N0", name="SIN PROVINCIA", mediator_class="Agente exclusivo PF"))
    for index in range(5):
        people.append(
            _distributor(
                f"L{index}",
                name=f"EMPRESA {index} SL",
                mediator_class="Corredor de Seguros PJ",
                province="Vizcaya",
                registration_date="10/10/1995",
            )
        )
    people.append(_distributor("U0", province="Atlantis", mediator_class="Rare class"))
    return people


def _fixture_companies() -> list[InsuranceCompanyDetails]:
    branch = {"codigo": "01", "estado": "Activo", "fechaAlta": "2008-07-15T00:00:00", "fechaBaja": None}
    return [
        _company(
            "C0001",
            denomination="Aseguradora Uno",
            province="Madrid",
            country_of_origin="España",
            authorization_date="19/02/1947",
            insurance_branches=[
                branch,
                {**branch, "modalidad": "otra", "fechaAlta": "2005-01-01T00:00:00"},
                {**branch, "codigo": "22", "fechaAlta": "2020-02-02T00:00:00"},
            ],
        ),
        _company("C0002", country_of_origin="Alemania", authorization_date="01/01/1999", insurance_branches=[branch]),
        _company("C0003", country_of_origin="Alemania", province="Narnia"),
    ]


def _run(threshold: int = 5):
    return _by_name(compute_aggregates(_fixture_companies(), _fixture_distributors(), suppression_threshold=threshold))


def test_results_follow_the_spec_order_and_models() -> None:
    results = compute_aggregates(_fixture_companies(), _fixture_distributors())
    assert [result.name for result in results] == [spec.name for spec in AGGREGATE_SPECS]
    assert len(AGGREGATE_SPECS) == 10
    for result, spec in zip(results, AGGREGATE_SPECS, strict=True):
        assert result.model is spec.model
        assert result.source == spec.source
        assert (result.suppression_threshold is not None) == spec.distributor_derived


def test_suppressed_cells_are_kept_with_null_count() -> None:
    result = _run()["distributors_by_province"]
    rows = {(row["province_ine"], row["mediator_class"]): row for row in result.rows}
    madrid = rows[("28", "Agente exclusivo PF")]
    assert madrid == {
        "province_ine": "28",
        "mediator_class": "Agente exclusivo PF",
        "person_type": "natural",
        "count": 6,
        "suppressed": False,
    }
    sevilla = rows[("41", "Agente exclusivo PF")]
    assert sevilla["count"] is None
    assert sevilla["suppressed"] is True
    # Exactly at the threshold is published.
    assert rows[("48", "Corredor de Seguros PJ")]["count"] == 5
    assert result.suppressed_rows == sum(1 for row in result.rows if row["suppressed"])
    assert result.suppressed_rows == 3  # Sevilla, no-province singleton, the "Rare class" singleton
    assert all(row["count"] is None or row["count"] >= 5 for row in result.rows)
    assert all((row["count"] is None) == row["suppressed"] for row in result.rows)


def test_threshold_is_configurable() -> None:
    low = _run(1)["distributors_by_province"]
    assert low.suppression_threshold == 1
    assert low.suppressed_rows == 0
    assert all(row["count"] for row in low.rows)
    high = _run(6)["distributors_by_province"]
    assert high.suppression_threshold == 6
    assert any(row["count"] == 6 and not row["suppressed"] for row in high.rows)
    assert any(row["province_ine"] == "48" and row["suppressed"] for row in high.rows)
    with pytest.raises(ValueError):
        compute_aggregates([], [], suppression_threshold=0)


def test_missing_and_unmapped_provinces_go_to_the_null_bucket_and_are_reported() -> None:
    result = _run(1)
    by_province = result["distributors_by_province"]
    null_bucket = [row for row in by_province.rows if row["province_ine"] is None]
    assert sum(row["count"] for row in null_bucket) == 2  # missing province + Atlantis
    assert by_province.unmapped_province_values == ["Atlantis"]
    assert result["distributors_by_province_period"].unmapped_province_values == ["Atlantis"]
    assert result["distributors_by_year"].unmapped_province_values == []
    assert result["companies_by_province"].unmapped_province_values == ["Narnia"]


def test_person_type_is_derived_from_mediator_class() -> None:
    rows = _run(1)["distributors_by_province"].rows
    for row in rows:
        assert row["person_type"] == person_type_for_class(row["mediator_class"])
    assert {row["person_type"] for row in rows} == {"natural", "legal", "unknown"}


def test_year_and_period_datasets() -> None:
    result = _run(1)
    years = {(row["year"], row["person_type"]): row["count"] for row in result["distributors_by_year"].rows}
    assert years[(2008, "natural")] == 6
    assert years[(2024, "natural")] == 2
    assert years[(1995, "legal")] == 5
    assert years[(None, "natural")] == 1
    periods = {
        (row["province_ine"], row["period"], row["person_type"]): row["count"]
        for row in result["distributors_by_province_period"].rows
    }
    assert periods[("28", "2000-2009", "natural")] == 6
    assert periods[("41", "2020+", "natural")] == 2
    assert periods[("48", "<2000", "legal")] == 5
    assert periods[(None, None, "natural")] == 1


def test_insurer_dataset_counts_each_distributor_once_per_insurer() -> None:
    rows = {(row["company_key"], row["person_type"]): row for row in _run(1)["distributors_by_insurer"].rows}
    assert rows[("C0001", "natural")]["count"] == 6  # two contracts each, counted once
    assert rows[("C0001", "natural")]["known_company"] is True
    assert rows[("X9999", "natural")]["known_company"] is False
    assert ("C0001", "legal") not in rows


def test_company_datasets_are_not_suppressed() -> None:
    result = _run()
    for name in ("companies_by_country", "companies_by_province", "companies_by_authorization_year"):
        assert result[name].suppression_threshold is None
        assert all("suppressed" not in row for row in result[name].rows)
    countries = {row["country_of_origin"]: row["count"] for row in result["companies_by_country"].rows}
    assert countries == {"Alemania": 2, "España": 1}
    auth = {(row["year"], row["country_group"]): row["count"] for row in result["companies_by_authorization_year"].rows}
    assert auth == {(1947, "spain"): 1, (1999, "other"): 1, (None, "other"): 1}
    assert [row["province_ine"] for row in result["companies_by_province"].rows] == ["28", None]


def test_branch_datasets_count_each_company_and_branch_once() -> None:
    result = _run()
    status = {(row["branch_code"], row["status"]): row["count"] for row in result["companies_by_branch"].rows}
    assert status == {("01", "Activo"): 2, ("22", "Activo"): 1}
    approvals = {(row["year"], row["branch_code"]): row["count"] for row in result["branch_approvals_by_year"].rows}
    # C0001 branch 01 has two modalidad rows (2008 and 2005): the earliest year wins.
    assert approvals == {(2005, "01"): 1, (2008, "01"): 1, (2020, "22"): 1}


def test_output_has_no_natural_person_fields_or_values() -> None:
    results = compute_aggregates(_fixture_companies(), _fixture_distributors(), suppression_threshold=1)
    for result in results:
        assert set(result.model.model_fields).isdisjoint(FORBIDDEN_AGGREGATE_FIELDS), result.name
        for row in result.rows:
            assert set(row) == set(result.model.model_fields)
    text = json.dumps([result.rows for result in results], ensure_ascii=False)
    for secret in (
        "PERSONA MADRID",
        "PERSONA SEVILLA",
        "SIN PROVINCIA",
        "12345670Z",
        "Calle Secreta",
        "Aseguradora Uno",
    ):
        assert secret not in text
    assert '"M0"' not in text  # distributor keys never appear


def test_real_data_aggregates_hold_no_natural_person_values() -> None:
    distributors = [
        InsuranceDistributorDetails.model_validate(row) for row in _read_jsonl("insurance_distributors.jsonl")
    ]
    companies = [InsuranceCompanyDetails.model_validate(row) for row in _read_jsonl("insurance_companies.jsonl")]
    results = compute_aggregates(companies, distributors)
    output_values = {
        str(value) for result in results for row in result.rows for value in row.values() if isinstance(value, str)
    }
    needles = {
        value
        for item in distributors
        for value in (item.name, item.accreditation, item.address, item.distributor_key)
        if value and len(value) >= 8  # shorter junk values such as "28" collide with province codes
    }
    assert output_values.isdisjoint(needles)
    assert all(result.unmapped_province_values == [] for result in results)
    by_province = {result.name: result for result in results}["distributors_by_province"]
    published = sum(row["count"] or 0 for row in by_province.rows)
    assert 0 < published <= len(distributors)
    assert all(row["count"] is None or row["count"] >= 5 for row in by_province.rows)
