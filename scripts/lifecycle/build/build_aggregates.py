"""Anonymous, precomputed aggregates for the npm data package.

The registry holds about 57,000 distributors (mediadores), most of them
natural persons. Their records are never shipped. Instead this module counts
them into small flat tables that a frontend can chart without the raw rows:
by province, by registration year, by insurer, and so on. Insurer (company)
datasets are counted the same way.

Every dataset is a list of flat rows. Keys are stable codes, not display
names: two-digit INE province codes (matching ``es-atlas`` ids), insurer
``company_key`` values, branch codes. Rows never contain names,
accreditation numbers, addresses, or any other field of a natural person.

Suppression (k-anonymity)
-------------------------
Distributor-derived datasets apply a small-cell rule. A cell whose count is
greater than zero and below the threshold ``k`` is kept, but its count is
replaced with ``null`` and ``suppressed`` is ``true``. Cells are kept rather
than dropped so a frontend can tell "fewer than k" from "none". The default
is ``k = 5``. Set it with ``--suppression-threshold`` on
``scripts.lifecycle.build.build_npm`` or with the ``IPDS_SUPPRESSION_THRESHOLD`` environment
variable (the flag wins). The value in use is recorded per dataset in
``manifest.json``.

Insurer datasets describe legal entities in a public register and are not
suppressed. Their rows carry no ``suppressed`` field.

Limits of the rule: it is primary suppression only. No complementary
suppression is applied and no totals are published, but a reader who
combines several datasets can bound some suppressed cells (for example by
subtracting published cells from a published margin). Treat ``k`` as a
guard against casual re-identification, not as a formal privacy guarantee.

Time series are survivors-only: the registry lists only currently active
entities, so no deregistrations and no historical snapshots exist.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from insurance_product_data_sp.schemas import InsuranceCompanyDetails, InsuranceDistributorDetails
from scripts.constants.mediators import PersonType, person_type_for_class
from scripts.constants.provinces import province_to_ine

DEFAULT_SUPPRESSION_THRESHOLD = 5
SUPPRESSION_ENV_VAR = "IPDS_SUPPRESSION_THRESHOLD"

DISTRIBUTORS_SOURCE = "data/insurance_distributors.jsonl"
COMPANIES_SOURCE = "data/insurance_companies.jsonl"

# Registration-year bands for distributors_by_province_period. Each entry is
# (label, first year, last year); ``None`` means open-ended.
YEAR_BANDS: tuple[tuple[str, int | None, int | None], ...] = (
    ("<2000", None, 1999),
    ("2000-2009", 2000, 2009),
    ("2010-2014", 2010, 2014),
    ("2015-2019", 2015, 2019),
    ("2020+", 2020, None),
)

CountryGroup = Literal["spain", "other", "unknown"]

# Field names that must never appear in an aggregate row. Guards the models
# against someone adding a natural-person field later.
FORBIDDEN_AGGREGATE_FIELDS = frozenset(
    {
        "accreditation",
        "acreditacion",
        "address",
        "agencies",
        "branch_address",
        "denomination",
        "distributor_key",
        "email",
        "executives",
        "fax",
        "lei_code",
        "manager_key",
        "municipality",
        "name",
        "nif",
        "phone",
        "postal_code",
        "registration_key",
        "shareholders",
        "website",
    }
)

_DATE_DMY = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_YEAR_ISO = re.compile(r"^(\d{4})-\d{2}-\d{2}")


# ---------------------------------------------------------------------------
# Row models. These feed both the JSON output and the generated TypeScript.
# ---------------------------------------------------------------------------


class DistributorsByProvinceRow(BaseModel):
    """Distributors per province and mediator class. Counts under the suppression threshold are null."""

    province_ine: str | None = Field(description="Two-digit INE province code; null when missing or unmapped")
    mediator_class: str | None = Field(description="DGSFP mediator class as published; null when missing")
    person_type: PersonType = Field(description="natural, legal or unknown, derived from mediator_class")
    count: int | None = Field(description="Number of distributors; null when suppressed")
    suppressed: bool = Field(description="True when the cell has fewer distributors than the threshold")


class DistributorsByYearRow(BaseModel):
    """Distributors per registration year and mediator class. Survivors only: active registrations."""

    year: int | None = Field(description="Registration year; null when the date is missing")
    mediator_class: str | None = Field(description="DGSFP mediator class as published; null when missing")
    person_type: PersonType = Field(description="natural, legal or unknown, derived from mediator_class")
    count: int | None = Field(description="Number of distributors; null when suppressed")
    suppressed: bool = Field(description="True when the cell has fewer distributors than the threshold")


class DistributorsByProvincePeriodRow(BaseModel):
    """Distributors per province, registration-year band and person type."""

    province_ine: str | None = Field(description="Two-digit INE province code; null when missing or unmapped")
    period: str | None = Field(description="Registration-year band: <2000, 2000-2009, 2010-2014, 2015-2019, 2020+")
    person_type: PersonType = Field(description="natural, legal or unknown, derived from mediator_class")
    count: int | None = Field(description="Number of distributors; null when suppressed")
    suppressed: bool = Field(description="True when the cell has fewer distributors than the threshold")


class DistributorsByInsurerRow(BaseModel):
    """Distributors with an agency contract with each insurer, by person type."""

    company_key: str | None = Field(description="Insurer key (claveDGSFP) from the agency contract; null when missing")
    known_company: bool = Field(description="True when company_key exists in companies.json")
    person_type: PersonType = Field(description="natural, legal or unknown, derived from mediator_class")
    count: int | None = Field(description="Distinct distributors with a contract; null when suppressed")
    suppressed: bool = Field(description="True when the cell has fewer distributors than the threshold")


class DistributorsByScopeRow(BaseModel):
    """Distributors per operation scope and mediator class."""

    operation_scope: str | None = Field(description="Operation scope as published (e.g. N/Nacional); null when missing")
    mediator_class: str | None = Field(description="DGSFP mediator class as published; null when missing")
    count: int | None = Field(description="Number of distributors; null when suppressed")
    suppressed: bool = Field(description="True when the cell has fewer distributors than the threshold")


class CompaniesByCountryRow(BaseModel):
    """Insurers per country of origin."""

    country_of_origin: str | None = Field(description="Country of origin as published; null when missing")
    count: int = Field(description="Number of insurers")


class CompaniesByProvinceRow(BaseModel):
    """Insurers per province of their Spanish branch address. Most EU insurers have no province."""

    province_ine: str | None = Field(description="Two-digit INE province code; null when missing or unmapped")
    count: int = Field(description="Number of insurers")


class CompaniesByAuthorizationYearRow(BaseModel):
    """Insurers per authorization year and country group. Survivors only: active insurers."""

    year: int | None = Field(description="Authorization year; null when the date is missing")
    country_group: CountryGroup = Field(description="spain, other (any other country) or unknown")
    count: int = Field(description="Number of insurers")


class CompaniesByBranchRow(BaseModel):
    """Insurers authorised in each branch (ramo) by branch status."""

    branch_code: str = Field(description="Two-digit branch code. 22 is reinsurance, which branches.json omits")
    status: str | None = Field(description="Branch status as published (estado); null when missing")
    count: int = Field(description="Distinct insurers with this branch")


class BranchApprovalsByYearRow(BaseModel):
    """Branch approvals per year of the earliest approval date of each insurer and branch."""

    year: int | None = Field(description="Year of the approval date (fechaAlta); null when missing")
    branch_code: str = Field(description="Two-digit branch code. 22 is reinsurance, which branches.json omits")
    count: int = Field(description="Distinct insurer and branch pairs approved in the year")


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def year_from_dmy(value: str | None) -> int | None:
    """Return the year of a ``dd/mm/yyyy`` date, or ``None`` if missing or malformed."""
    if not value:
        return None
    match = _DATE_DMY.match(value.strip())
    return int(match.group(3)) if match else None


def year_from_iso(value: str | None) -> int | None:
    """Return the year of an ISO ``yyyy-mm-dd...`` date, or ``None`` if missing or malformed."""
    if not value:
        return None
    match = _YEAR_ISO.match(value.strip())
    return int(match.group(1)) if match else None


def year_band(year: int | None) -> str | None:
    """Return the :data:`YEAR_BANDS` label for ``year``, or ``None`` for a missing year."""
    if year is None:
        return None
    for label, first, last in YEAR_BANDS:
        if (first is None or year >= first) and (last is None or year <= last):
            return label
    return None


def country_group(country: str | None) -> CountryGroup:
    """Group a country of origin into Spain versus other."""
    if not country or not country.strip():
        return "unknown"
    return "spain" if country.strip().casefold() in {"españa", "espana"} else "other"


def resolve_suppression_threshold(cli_value: int | None = None, env: Mapping[str, str] | None = None) -> int:
    """Pick the suppression threshold: CLI value, else environment, else the default."""
    source = os.environ if env is None else env
    if cli_value is not None:
        threshold = cli_value
    elif source.get(SUPPRESSION_ENV_VAR, "").strip():
        raw = source[SUPPRESSION_ENV_VAR].strip()
        try:
            threshold = int(raw)
        except ValueError as exc:
            raise ValueError(f"{SUPPRESSION_ENV_VAR} must be an integer, got {raw!r}") from exc
    else:
        threshold = DEFAULT_SUPPRESSION_THRESHOLD
    if threshold < 1:
        raise ValueError(f"suppression threshold must be at least 1 (1 disables suppression), got {threshold}")
    return threshold


def suppress(count: int, threshold: int) -> tuple[int | None, bool]:
    """Apply the small-cell rule to one positive count."""
    if 0 < count < threshold:
        return None, True
    return count, False


def _sort_key(values: tuple[Any, ...]) -> tuple[tuple[int, str], ...]:
    """Order keys with ``None`` last and mixed int/str values stable."""
    return tuple(
        (1, "") if value is None else (0, f"{value:>12}" if isinstance(value, int) else str(value)) for value in values
    )


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


@dataclass
class AggregateResult:
    """Rows for one dataset plus the facts the manifest records."""

    name: str
    model: type[BaseModel]
    source: str
    rows: list[dict[str, Any]]
    suppression_threshold: int | None
    suppressed_rows: int = 0
    unmapped_province_values: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AggregateSpec:
    """Static description of one aggregate dataset."""

    name: str
    model: type[BaseModel]
    source: str
    distributor_derived: bool

    @property
    def relative_path(self) -> str:
        """Path of the JSON file inside the npm dist directory."""
        return f"aggregates/{self.name}.json"

    @property
    def export_key(self) -> str:
        """Key of this dataset in package.json ``exports``."""
        return f"./aggregates/{self.name}.json"


AGGREGATE_SPECS: tuple[AggregateSpec, ...] = (
    AggregateSpec("distributors_by_province", DistributorsByProvinceRow, DISTRIBUTORS_SOURCE, True),
    AggregateSpec("distributors_by_year", DistributorsByYearRow, DISTRIBUTORS_SOURCE, True),
    AggregateSpec("distributors_by_province_period", DistributorsByProvincePeriodRow, DISTRIBUTORS_SOURCE, True),
    AggregateSpec("distributors_by_insurer", DistributorsByInsurerRow, DISTRIBUTORS_SOURCE, True),
    AggregateSpec("distributors_by_scope", DistributorsByScopeRow, DISTRIBUTORS_SOURCE, True),
    AggregateSpec("companies_by_country", CompaniesByCountryRow, COMPANIES_SOURCE, False),
    AggregateSpec("companies_by_province", CompaniesByProvinceRow, COMPANIES_SOURCE, False),
    AggregateSpec("companies_by_authorization_year", CompaniesByAuthorizationYearRow, COMPANIES_SOURCE, False),
    AggregateSpec("companies_by_branch", CompaniesByBranchRow, COMPANIES_SOURCE, False),
    AggregateSpec("branch_approvals_by_year", BranchApprovalsByYearRow, COMPANIES_SOURCE, False),
)
AGGREGATE_SPECS_BY_NAME: dict[str, AggregateSpec] = {spec.name: spec for spec in AGGREGATE_SPECS}


class _ProvinceMapper:
    """Map registry province spellings to INE codes and remember what failed."""

    def __init__(self) -> None:
        self.unmapped: set[str] = set()

    def __call__(self, value: str | None) -> str | None:
        code = province_to_ine(value)
        if code is None and value is not None and value.strip():
            self.unmapped.add(value)
        return code


def _distributor_rows(
    counts: Counter[tuple[Any, ...]],
    columns: Sequence[str],
    threshold: int,
    extra: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Turn counted cells into suppressed, sorted rows."""
    rows: list[dict[str, Any]] = []
    suppressed_rows = 0
    for key in sorted(counts, key=_sort_key):
        count, is_suppressed = suppress(counts[key], threshold)
        row: dict[str, Any] = dict(zip(columns, key, strict=True))
        if extra is not None:
            row.update(extra(row))
        row["count"] = count
        row["suppressed"] = is_suppressed
        suppressed_rows += int(is_suppressed)
        rows.append(row)
    return rows, suppressed_rows


def _company_rows(counts: Counter[tuple[Any, ...]], columns: Sequence[str]) -> list[dict[str, Any]]:
    rows = []
    for key in sorted(counts, key=_sort_key):
        row: dict[str, Any] = dict(zip(columns, key, strict=True))
        row["count"] = counts[key]
        rows.append(row)
    return rows


def compute_aggregates(
    companies: Iterable[InsuranceCompanyDetails],
    distributors: Iterable[InsuranceDistributorDetails],
    *,
    suppression_threshold: int = DEFAULT_SUPPRESSION_THRESHOLD,
) -> list[AggregateResult]:
    """Count companies and distributors into the anonymous aggregate datasets.

    Returns one :class:`AggregateResult` per entry of :data:`AGGREGATE_SPECS`,
    in the same order. Only the fields named in the row models are read from
    distributors, and never name, accreditation or address.
    """
    if suppression_threshold < 1:
        raise ValueError("suppression_threshold must be at least 1")
    company_list = list(companies)
    known_keys = {company.company_key for company in company_list}

    # --- distributors ---
    province_map = _ProvinceMapper()
    by_province: Counter[tuple[Any, ...]] = Counter()
    by_year: Counter[tuple[Any, ...]] = Counter()
    by_period: Counter[tuple[Any, ...]] = Counter()
    by_insurer: Counter[tuple[Any, ...]] = Counter()
    by_scope: Counter[tuple[Any, ...]] = Counter()
    for distributor in distributors:
        mediator_class = distributor.mediator_class or None
        person_type = person_type_for_class(mediator_class)
        province = province_map(distributor.province)
        year = year_from_dmy(distributor.registration_date)
        by_province[(province, mediator_class, person_type)] += 1
        by_year[(year, mediator_class, person_type)] += 1
        by_period[(province, year_band(year), person_type)] += 1
        by_scope[(distributor.operation_scope or None, mediator_class)] += 1
        # A distributor counts once per insurer even with several contracts.
        for key in {contract.company_key or None for contract in distributor.agency_contracts}:
            by_insurer[(key, person_type)] += 1
    distributor_unmapped = sorted(province_map.unmapped)

    # --- companies ---
    company_province_map = _ProvinceMapper()
    by_country: Counter[tuple[Any, ...]] = Counter()
    company_by_province: Counter[tuple[Any, ...]] = Counter()
    by_auth_year: Counter[tuple[Any, ...]] = Counter()
    by_branch: Counter[tuple[Any, ...]] = Counter()
    approvals: Counter[tuple[Any, ...]] = Counter()
    for company in company_list:
        country = (company.country_of_origin or "").strip() or None
        by_country[(country,)] += 1
        company_by_province[(company_province_map(company.province),)] += 1
        by_auth_year[(year_from_dmy(company.authorization_date), country_group(country))] += 1
        # insurance_branches can list one branch several times (one row per modalidad).
        # Count each company and branch once: status is "Activo" if any row is, and
        # the approval year is the earliest fechaAlta.
        statuses: dict[str, set[str | None]] = {}
        earliest: dict[str, int | None] = {}
        for entry in company.insurance_branches:
            code = str(entry.get("codigo") or "").strip()
            if not code:
                continue
            statuses.setdefault(code, set()).add(entry.get("estado") or None)
            year = year_from_iso(entry.get("fechaAlta"))
            previous = earliest.get(code)
            earliest[code] = year if previous is None else (previous if year is None else min(previous, year))
        for code, seen in statuses.items():
            named = sorted(item for item in seen if item)
            status = "Activo" if "Activo" in named else (named[0] if named else None)
            by_branch[(code, status)] += 1
            approvals[(earliest[code], code)] += 1
    company_unmapped = sorted(company_province_map.unmapped)

    results: list[AggregateResult] = []

    def distributor_result(name: str, counts: Counter[tuple[Any, ...]], columns: Sequence[str], **kwargs: Any) -> None:
        spec = AGGREGATE_SPECS_BY_NAME[name]
        rows, suppressed_rows = _distributor_rows(counts, columns, suppression_threshold, **kwargs)
        results.append(
            AggregateResult(
                name=name,
                model=spec.model,
                source=spec.source,
                rows=rows,
                suppression_threshold=suppression_threshold,
                suppressed_rows=suppressed_rows,
                unmapped_province_values=distributor_unmapped if "province_ine" in columns else [],
            )
        )

    def company_result(
        name: str, counts: Counter[tuple[Any, ...]], columns: Sequence[str], unmapped: bool = False
    ) -> None:
        spec = AGGREGATE_SPECS_BY_NAME[name]
        results.append(
            AggregateResult(
                name=name,
                model=spec.model,
                source=spec.source,
                rows=_company_rows(counts, columns),
                suppression_threshold=None,
                unmapped_province_values=company_unmapped if unmapped else [],
            )
        )

    distributor_result("distributors_by_province", by_province, ("province_ine", "mediator_class", "person_type"))
    distributor_result("distributors_by_year", by_year, ("year", "mediator_class", "person_type"))
    distributor_result("distributors_by_province_period", by_period, ("province_ine", "period", "person_type"))
    distributor_result(
        "distributors_by_insurer",
        by_insurer,
        ("company_key", "person_type"),
        extra=lambda row: {"known_company": row["company_key"] in known_keys},
    )
    distributor_result("distributors_by_scope", by_scope, ("operation_scope", "mediator_class"))
    company_result("companies_by_country", by_country, ("country_of_origin",))
    company_result("companies_by_province", company_by_province, ("province_ine",), unmapped=True)
    company_result("companies_by_authorization_year", by_auth_year, ("year", "country_group"))
    company_result("companies_by_branch", by_branch, ("branch_code", "status"))
    company_result("branch_approvals_by_year", approvals, ("year", "branch_code"))

    for result in results:
        result.rows = [result.model.model_validate(row).model_dump(mode="json") for row in result.rows]
    return results
