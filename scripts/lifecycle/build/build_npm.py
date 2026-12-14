"""Generate the client-side npm data package from the bundled database.

The generator reads Pydantic models through the library stores and writes
deterministic JSON, a manifest, TypeScript types, and a tiny ESM helper
into ``npm/dist/``. It does not publish to npm.

Distributors are omitted by default: most rows are natural persons with
names and addresses. Pass ``--include-distributors=legal-only`` or ``all``
to include them. Legal-only keeps known legal-person mediator classes and
drops natural persons and unclassified rows.

Anonymous aggregates of distributors and companies are always written under
``aggregates/`` (see ``scripts/lifecycle/build/build_aggregates.py``). Distributor cells with
fewer than ``--suppression-threshold`` (default 5) entries are suppressed.

Usage::

    uv run python -m scripts.lifecycle.build.build_db
    uv run python -m scripts.lifecycle.build.build_npm
    uv run python -m scripts.lifecycle.build.build_npm --include-distributors=legal-only
    uv run python -m scripts.lifecycle.build.build_npm --suppression-threshold=10
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, Field

from insurance_product_data_sp import __version__
from insurance_product_data_sp.core.db import (
    get_branches,
    get_companies,
    get_distributors,
    get_products,
    reload_stores,
)
from insurance_product_data_sp.schemas import (
    InsuranceBranch,
    InsuranceCompanyDetails,
    InsuranceDistributorDetails,
    InsuranceProduct,
    ProductAnalysis,
)
from insurance_product_data_sp.schemas.common import CustomerService
from insurance_product_data_sp.schemas.insurance_distributors import AgencyContract
from insurance_product_data_sp.schemas.insurance_product import (
    ContractTerms,
    Coverage,
    DocumentReference,
    Exclusion,
    GeographicCoverage,
    LimitOrRestriction,
    PolicyholderObligations,
    PricingInfo,
    ProductSummary,
    SourceDocument,
)
from scripts.config import PROJECT_ROOT
from scripts.constants.mediators import LEGAL_MEDIATOR_CLASSES, NATURAL_MEDIATOR_CLASSES
from scripts.lifecycle.build.build_aggregates import (
    AGGREGATE_SPECS,
    AggregateResult,
    compute_aggregates,
    resolve_suppression_threshold,
)

PACKAGE_NAME = "@winzu/insurance-product-data-spain"
DEFAULT_PACKAGE_DIR = PROJECT_ROOT / "npm"
VERSION_PLACEHOLDER = "__VERSION__"

IncludeDistributors = Literal["none", "legal-only", "all"]
INCLUDE_DISTRIBUTORS_CHOICES: tuple[IncludeDistributors, ...] = ("none", "legal-only", "all")

# Fail the CI pack check if the gzipped npm tarball exceeds this size.
# The default package (no distributors) measured well under 0.5 MiB gzip;
# 2 MiB leaves room for more analyses without silently shipping the
# 3.4 MiB-gzip distributor register.
MAX_NPM_PACK_GZIP_BYTES = 2 * 1024 * 1024
MIN_NPM_PACK_GZIP_BYTES = 50 * 1024

SLIM_COMPANY_FIELDS: tuple[str, ...] = (
    "company_key",
    "denomination",
    "nif",
    "status",
    "province",
    "autonomous_community",
    "website",
    "is_synthetic",
)

FORBIDDEN_OUTPUT_NAMES = frozenset(
    {
        "runs.jsonl",
        "gaps.json",
        "fetch_gaps.json",
        "analysis_gaps.json",
        "documents.jsonl",
        "insurance.db",
    }
)
FORBIDDEN_OUTPUT_SUFFIXES = (".pdf", ".md")

SCHEMA_MODELS: tuple[type[BaseModel], ...] = (
    AgencyContract,
    ContractTerms,
    Coverage,
    CustomerService,
    DocumentReference,
    Exclusion,
    GeographicCoverage,
    InsuranceBranch,
    InsuranceCompanyDetails,
    InsuranceDistributorDetails,
    InsuranceProduct,
    LimitOrRestriction,
    PolicyholderObligations,
    PricingInfo,
    ProductAnalysis,
    ProductSummary,
    SourceDocument,
)


class InsuranceCompanySlim(BaseModel):
    """Listing fields for a company, used by companies.slim.json."""

    company_key: str
    denomination: str | None = None
    nif: str | None = None
    status: str | None = None
    province: str | None = None
    autonomous_community: str | None = None
    website: str | None = None
    is_synthetic: bool = False


class InsuranceProductIndexEntry(BaseModel):
    """Product catalogue row without the analysis body."""

    product_id: str
    company_key: str
    product_name: str
    branches: list[str]
    source_url: str | None = None
    document_references: list[DocumentReference] = Field(default_factory=list)
    analysis_path: str | None = None
    fetched_at: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    product_branch: str | list[str] | None = None
    source_urls: list[str] = Field(default_factory=list)
    has_analysis: bool = False


class ManifestFileEntry(BaseModel):
    """Byte size and SHA-256 of one file in the generated package."""

    bytes: int
    sha256: str


class AggregateManifestEntry(ManifestFileEntry):
    """Manifest record for one anonymous aggregate dataset under ``aggregates/``."""

    file: str = Field(description="Path of the dataset relative to dist/")
    source: str = Field(description="Repository data file the counts come from")
    generated_at: str = Field(description="UTC ISO-8601 time the dataset was generated")
    suppression_threshold: int | None = Field(
        description="k-anonymity threshold applied to the counts; null for insurer datasets, which are not suppressed"
    )
    rows: int = Field(description="Number of rows, including suppressed ones")
    suppressed_rows: int = Field(description="Rows whose count was replaced by null")
    unmapped_province_values: list[str] = Field(
        default_factory=list,
        description="Registry province spellings with no INE code. They are counted in the null province bucket",
    )


class NpmManifest(BaseModel):
    """Package payload inventory written to manifest.json."""

    name: str
    version: str
    generated_at: str
    git_commit: str | None = None
    include_distributors: IncludeDistributors
    counts: dict[str, int]
    files: dict[str, ManifestFileEntry]
    aggregates: dict[str, AggregateManifestEntry] = Field(default_factory=dict)


@dataclass(frozen=True)
class WrittenFile:
    """One file written under the package dist directory."""

    relative_path: str
    size: int
    sha256: str


def json_dumps(value: Any) -> str:
    """Serialize JSON with sorted keys and compact separators."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def sha256_bytes(data: bytes) -> str:
    """Return the hex SHA-256 of ``data``."""
    return hashlib.sha256(data).hexdigest()


def posix_relative(path: Path, root: Path) -> str:
    """Return a POSIX path for ``path`` relative to ``root``."""
    return path.relative_to(root).as_posix()


def is_legal_person_distributor(distributor: InsuranceDistributorDetails) -> bool:
    """Return True if the distributor's mediator class is a known legal person."""
    return (distributor.mediator_class or "") in LEGAL_MEDIATOR_CLASSES


def is_natural_person_distributor(distributor: InsuranceDistributorDetails) -> bool:
    """Return True if the distributor's mediator class is a known natural person."""
    return (distributor.mediator_class or "") in NATURAL_MEDIATOR_CLASSES


def filter_distributors(
    distributors: Iterable[InsuranceDistributorDetails],
    include: IncludeDistributors,
) -> list[InsuranceDistributorDetails]:
    """Select distributors according to the include policy."""
    items = list(distributors)
    if include == "none":
        return []
    if include == "all":
        return items
    return [item for item in items if is_legal_person_distributor(item)]


def slim_company(company: InsuranceCompanyDetails) -> dict[str, Any]:
    """Return the listing-only company payload."""
    payload = company.model_dump(mode="json")
    return InsuranceCompanySlim.model_validate({field: payload.get(field) for field in SLIM_COMPANY_FIELDS}).model_dump(
        mode="json"
    )


def product_index_entry(product: InsuranceProduct) -> dict[str, Any]:
    """Return a product catalogue row without the analysis body."""
    payload = product.model_dump(mode="json")
    has_analysis = payload.pop("analysis", None) is not None
    payload["has_analysis"] = has_analysis
    return InsuranceProductIndexEntry.model_validate(payload).model_dump(mode="json")


def sorted_models(items: Iterable[BaseModel], key: str) -> list[BaseModel]:
    """Return models sorted by a string attribute."""
    return sorted(items, key=lambda item: str(getattr(item, key)))


def dump_model(model: BaseModel) -> dict[str, Any]:
    """Serialize a Pydantic model to a JSON-compatible dict."""
    return model.model_dump(mode="json")


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string with a Z suffix."""
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def git_commit_sha(repo: Path = PROJECT_ROOT) -> str | None:
    """Return HEAD SHA, or None if git is unavailable."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    sha = result.stdout.strip()
    return sha or None


def model_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return the serialization JSON Schema using Python field names, not aliases."""
    return model.model_json_schema(by_alias=False, mode="serialization")


def collect_json_schema(version: str) -> dict[str, Any]:
    """Build a combined JSON Schema document for every exported model."""
    defs: dict[str, Any] = {}
    for model in (
        *SCHEMA_MODELS,
        InsuranceCompanySlim,
        InsuranceProductIndexEntry,
        *(spec.model for spec in AGGREGATE_SPECS),
        ManifestFileEntry,
        AggregateManifestEntry,
        NpmManifest,
    ):
        schema = model_schema(model)
        nested = schema.pop("$defs", {})
        for name, definition in nested.items():
            existing = defs.get(name)
            if existing is not None and existing != definition:
                raise ValueError(f"Conflicting JSON Schema definition for {name}")
            defs[name] = definition
        title = schema.get("title") or model.__name__
        defs[title] = schema
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"https://github.com/weisseorchid/insurance-product-data-spain/schemas/npm/{version}",
        "title": "InsuranceProductDataSpain",
        "description": "JSON Schema for the insurance-product-data-spain npm package payloads.",
        "$defs": dict(sorted(defs.items())),
    }


def _jsdoc(text: str, indent: str = "") -> str:
    """Format a documentation string as a JSDoc block."""
    cleaned = text.replace("*/", "* /").strip()
    lines = cleaned.splitlines() or [cleaned]
    if len(lines) == 1:
        return f"{indent}/** {lines[0]} */"
    body = "\n".join(f"{indent} * {line}" if line else f"{indent} *" for line in lines)
    return f"{indent}/**\n{body}\n{indent} */"


def _unique_union(parts: Iterable[str]) -> str:
    """Join unique TypeScript union members, preserving order."""
    seen: set[str] = set()
    unique: list[str] = []
    for part in parts:
        if part not in seen:
            seen.add(part)
            unique.append(part)
    return " | ".join(unique)


def ts_type(node: dict[str, Any] | bool) -> str:
    """Convert a JSON Schema node to a TypeScript type expression."""
    if node is True:
        return "unknown"
    if node is False:
        return "never"
    if "$ref" in node:
        return str(node["$ref"]).rsplit("/", 1)[-1]
    if "enum" in node and "type" not in node and "anyOf" not in node and "oneOf" not in node:
        return _unique_union(json.dumps(value) for value in node["enum"])
    if "const" in node:
        return json.dumps(node["const"])
    if "anyOf" in node:
        return _unique_union(ts_type(part) for part in node["anyOf"])
    if "oneOf" in node:
        return _unique_union(ts_type(part) for part in node["oneOf"])
    if "allOf" in node:
        return " & ".join(ts_type(part) for part in node["allOf"])

    raw_type = node.get("type")
    if isinstance(raw_type, list):
        return _unique_union(ts_type({**node, "type": item}) for item in raw_type)
    if "enum" in node and raw_type in {"string", "number", "integer"}:
        return _unique_union(json.dumps(value) for value in node["enum"])
    if raw_type == "null":
        return "null"
    if raw_type == "string":
        return "string"
    if raw_type in {"integer", "number"}:
        return "number"
    if raw_type == "boolean":
        return "boolean"
    if raw_type == "array":
        items = node.get("items", True)
        return f"Array<{ts_type(items)}>"
    if raw_type == "object" or "properties" in node or "additionalProperties" in node:
        properties = node.get("properties")
        if not properties:
            additional = node.get("additionalProperties", True)
            if additional is False:
                return "Record<string, never>"
            if additional is True:
                return "Record<string, unknown>"
            return f"Record<string, {ts_type(additional)}>"
        return _inline_object(node)
    return "unknown"


def _inline_object(node: dict[str, Any]) -> str:
    """Render an inline object type."""
    required = set(node.get("required", []))
    parts: list[str] = []
    for name, schema in node.get("properties", {}).items():
        optional = "?" if name not in required else ""
        parts.append(f"{name}{optional}: {ts_type(schema)}")
    if not parts:
        return "Record<string, unknown>"
    return "{ " + "; ".join(parts) + " }"


def _is_enum_def(schema: dict[str, Any]) -> bool:
    """Return True if the schema should be emitted as a union type alias."""
    return "enum" in schema and "properties" not in schema


def emit_typescript(schema: dict[str, Any], version: str) -> str:
    """Emit a .d.ts file from the combined JSON Schema document."""
    defs: dict[str, Any] = schema["$defs"]
    chunks = [
        "/**",
        " * Generated from Pydantic model_json_schema(). Do not edit.",
        f" * Package version {version}.",
        " */",
        "",
    ]
    for name, definition in defs.items():
        if _is_enum_def(definition):
            description = definition.get("description")
            if description:
                chunks.append(_jsdoc(description))
            chunks.append(f"export type {name} = {ts_type(definition)};")
            chunks.append("")
    for name, definition in defs.items():
        if _is_enum_def(definition):
            continue
        description = definition.get("description")
        if description:
            chunks.append(_jsdoc(description))
        if definition.get("type") == "object" or "properties" in definition:
            required = set(definition.get("required", []))
            chunks.append(f"export interface {name} {{")
            for prop, sub in definition.get("properties", {}).items():
                sub_description = sub.get("description")
                if sub_description:
                    chunks.append(_jsdoc(sub_description, indent="  "))
                optional = "?" if prop not in required else ""
                chunks.append(f"  {prop}{optional}: {ts_type(sub)};")
            chunks.append("}")
            chunks.append("")
        else:
            chunks.append(f"export type {name} = {ts_type(definition)};")
            chunks.append("")
    chunks.append(_jsdoc("Row types of the aggregates/<name>.json datasets, keyed by dataset name."))
    chunks.append("export interface AggregateDatasets {")
    for spec in AGGREGATE_SPECS:
        chunks.append(f"  {spec.name}: Array<{spec.model.__name__}>;")
    chunks.append("}")
    chunks.append("")
    chunks.append("export type AggregateName = keyof AggregateDatasets;")
    chunks.append("")
    return "\n".join(chunks).rstrip() + "\n"


def _camel(snake: str) -> str:
    """Convert ``snake_case`` to ``camelCase``."""
    first, *rest = snake.split("_")
    return first + "".join(part.title() for part in rest)


def json_module_dts(ts_type_name: str, named_export: str) -> str:
    """Declaration file for a default-exported JSON array module."""
    return (
        f'import type {{ {ts_type_name} }} from "./index";\n'
        f"declare const {named_export}: Array<{ts_type_name}>;\n"
        f"export default {named_export};\n"
    )


def reset_directory(path: Path) -> None:
    """Remove ``path`` if it exists and create an empty directory."""
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def assert_allowed_output_name(relative_path: str) -> None:
    """Reject reserved or source-document filenames in the npm payload."""
    name = Path(relative_path).name
    if name in FORBIDDEN_OUTPUT_NAMES:
        raise ValueError(f"Refusing to write forbidden file {relative_path}")
    if name.endswith(FORBIDDEN_OUTPUT_SUFFIXES) and name not in {"README.md"}:
        raise ValueError(f"Refusing to write forbidden file {relative_path}")


def write_bytes(dist_dir: Path, relative_path: str, data: bytes) -> WrittenFile:
    """Write raw bytes under ``dist_dir`` and return size and hash metadata."""
    assert_allowed_output_name(relative_path)
    destination = dist_dir / relative_path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    return WrittenFile(relative_path=relative_path, size=len(data), sha256=sha256_bytes(data))


def write_text(dist_dir: Path, relative_path: str, text: str) -> WrittenFile:
    """Write a UTF-8 text file under ``dist_dir``."""
    return write_bytes(dist_dir, relative_path, text.encode("utf-8"))


def write_json_file(dist_dir: Path, relative_path: str, value: Any) -> WrittenFile:
    """Write compact, sorted JSON under ``dist_dir``."""
    return write_text(dist_dir, relative_path, json_dumps(value) + "\n")


def copy_into_dist(dist_dir: Path, relative_path: str, source: Path) -> WrittenFile:
    """Copy a source file into ``dist_dir``."""
    return write_bytes(dist_dir, relative_path, source.read_bytes())


def render_helper(source: Path, version: str) -> str:
    """Return helper source with the package version substituted."""
    text = source.read_text(encoding="utf-8")
    if source.suffix == ".js" and VERSION_PLACEHOLDER not in text:
        raise ValueError(f"{source} does not contain {VERSION_PLACEHOLDER}")
    return text.replace(VERSION_PLACEHOLDER, version)


def write_helper(dist_dir: Path, package_dir: Path, version: str) -> list[WrittenFile]:
    """Copy the typed ESM helper into dist, pinning the package version."""
    src_dir = package_dir / "src"
    written: list[WrittenFile] = []
    written.append(write_text(dist_dir, "index.js", render_helper(src_dir / "index.js", version)))
    written.append(write_text(dist_dir, "index.d.ts", render_helper(src_dir / "index.d.ts", version)))
    return written


def write_types(dist_dir: Path, version: str) -> tuple[dict[str, Any], list[WrittenFile]]:
    """Write the combined JSON Schema, generated .d.ts, and JSON module typings."""
    schema = collect_json_schema(version)
    written = [
        write_json_file(dist_dir, "types/schema.json", schema),
        write_text(dist_dir, "types/index.d.ts", emit_typescript(schema, version)),
        write_text(
            dist_dir,
            "types/companies.json.d.ts",
            json_module_dts("InsuranceCompanyDetails", "companies"),
        ),
        write_text(
            dist_dir,
            "types/companies.slim.json.d.ts",
            json_module_dts("InsuranceCompanySlim", "companiesSlim"),
        ),
        write_text(
            dist_dir,
            "types/branches.json.d.ts",
            json_module_dts("InsuranceBranch", "branches"),
        ),
        write_text(
            dist_dir,
            "types/products.json.d.ts",
            json_module_dts("InsuranceProduct", "products"),
        ),
        write_text(
            dist_dir,
            "types/products.index.json.d.ts",
            json_module_dts("InsuranceProductIndexEntry", "productIndex"),
        ),
        write_text(
            dist_dir,
            "types/distributors.json.d.ts",
            json_module_dts("InsuranceDistributorDetails", "distributors"),
        ),
        *(
            write_text(
                dist_dir,
                f"types/aggregates.{spec.name}.json.d.ts",
                json_module_dts(spec.model.__name__, _camel(spec.name)),
            )
            for spec in AGGREGATE_SPECS
        ),
    ]
    return schema, written


def sync_package_version(package_dir: Path, version: str) -> None:
    """Update package.json's version when it differs from the Python package."""
    path = package_dir / "package.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("version") == version:
        return
    payload["version"] = version
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def write_aggregates(
    dist_dir: Path,
    results: Sequence[AggregateResult],
    generated_at: str,
    written: list[WrittenFile],
) -> dict[str, AggregateManifestEntry]:
    """Write each aggregate dataset under ``aggregates/`` and return its manifest records."""
    entries: dict[str, AggregateManifestEntry] = {}
    for result, spec in zip(results, AGGREGATE_SPECS, strict=True):
        if result.name != spec.name:
            raise ValueError(f"Aggregate order mismatch: {result.name} != {spec.name}")
        file = write_json_file(dist_dir, spec.relative_path, result.rows)
        written.append(file)
        entries[result.name] = AggregateManifestEntry(
            bytes=file.size,
            sha256=file.sha256,
            file=spec.relative_path,
            source=result.source,
            generated_at=generated_at,
            suppression_threshold=result.suppression_threshold,
            rows=len(result.rows),
            suppressed_rows=result.suppressed_rows,
            unmapped_province_values=result.unmapped_province_values,
        )
    return entries


def build_npm_package(
    *,
    package_dir: Path = DEFAULT_PACKAGE_DIR,
    dist_dir: Path | None = None,
    include_distributors: IncludeDistributors = "none",
    generated_at: str | None = None,
    git_commit: str | None | object = ...,
    version: str | None = None,
    sync_version: bool = True,
    suppression_threshold: int | None = None,
) -> NpmManifest:
    """Generate the npm dist directory and return the written manifest.

    ``suppression_threshold`` is the k-anonymity threshold for distributor
    aggregates; ``None`` reads ``IPDS_SUPPRESSION_THRESHOLD`` and then
    falls back to the default of 5.
    """
    if include_distributors not in INCLUDE_DISTRIBUTORS_CHOICES:
        raise ValueError(f"include_distributors must be one of {INCLUDE_DISTRIBUTORS_CHOICES}")

    package_dir = package_dir.resolve()
    output = (dist_dir or package_dir / "dist").resolve()
    package_version = version or __version__
    timestamp = generated_at or utc_now_iso()
    commit = git_commit_sha() if git_commit is ... else cast(str | None, git_commit)

    reload_stores()
    companies = [cast(InsuranceCompanyDetails, item) for item in sorted_models(get_companies(), "company_key")]
    branches = [cast(InsuranceBranch, item) for item in sorted_models(get_branches(), "code")]
    products = [cast(InsuranceProduct, item) for item in sorted_models(get_products(), "product_id")]
    all_distributors = [
        cast(InsuranceDistributorDetails, item) for item in sorted_models(get_distributors(), "distributor_key")
    ]
    distributors = filter_distributors(all_distributors, include_distributors)
    threshold = resolve_suppression_threshold(suppression_threshold)
    aggregates = compute_aggregates(companies, all_distributors, suppression_threshold=threshold)

    reset_directory(output)
    written: list[WrittenFile] = []

    written.append(write_json_file(output, "companies.json", [dump_model(item) for item in companies]))
    written.append(write_json_file(output, "companies.slim.json", [slim_company(item) for item in companies]))
    written.append(write_json_file(output, "branches.json", [dump_model(item) for item in branches]))
    written.append(write_json_file(output, "products.json", [dump_model(item) for item in products]))
    written.append(write_json_file(output, "products/index.json", [product_index_entry(item) for item in products]))

    products_by_company: dict[str, list[InsuranceProduct]] = {}
    for product in products:
        products_by_company.setdefault(product.company_key, []).append(product)
    for company_key, company_products in sorted(products_by_company.items()):
        written.append(
            write_json_file(
                output,
                f"products/by-company/{company_key}.json",
                [dump_model(item) for item in company_products],
            )
        )

    if distributors:
        written.append(write_json_file(output, "distributors.json", [dump_model(item) for item in distributors]))

    aggregate_entries = write_aggregates(output, aggregates, timestamp, written)

    _, type_files = write_types(output, package_version)
    written.extend(type_files)
    written.extend(write_helper(output, package_dir, package_version))
    written.append(copy_into_dist(output, "LICENSE", package_dir / "LICENSE"))
    written.append(copy_into_dist(output, "NOTICE", package_dir / "NOTICE"))

    manifest = NpmManifest(
        name=PACKAGE_NAME,
        version=package_version,
        generated_at=timestamp,
        git_commit=commit,
        include_distributors=include_distributors,
        counts={
            "companies": len(companies),
            "branches": len(branches),
            "products": len(products),
            "products_with_analysis": sum(1 for item in products if item.analysis is not None),
            "distributors": len(distributors),
        },
        files={item.relative_path: ManifestFileEntry(bytes=item.size, sha256=item.sha256) for item in written},
        aggregates=aggregate_entries,
    )
    write_json_file(output, "manifest.json", manifest.model_dump(mode="json"))
    if sync_version:
        sync_package_version(package_dir, package_version)
    return manifest


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--package-dir",
        type=Path,
        default=DEFAULT_PACKAGE_DIR,
        help="npm package directory containing package.json and src/ (default: npm/)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Directory to write the generated payload into (default: <package-dir>/dist)",
    )
    parser.add_argument(
        "--include-distributors",
        choices=INCLUDE_DISTRIBUTORS_CHOICES,
        default="none",
        help="Whether to ship distributor records (default: none)",
    )
    parser.add_argument(
        "--suppression-threshold",
        type=int,
        default=None,
        help=(
            "k-anonymity threshold for distributor aggregates: cells with 0 < count < k get count=null "
            "(default: $IPDS_SUPPRESSION_THRESHOLD, else 5; 1 disables suppression)"
        ),
    )
    parser.add_argument(
        "--generated-at",
        default=None,
        help="ISO-8601 timestamp to write into manifest.json (default: now, UTC)",
    )
    parser.add_argument(
        "--git-commit",
        default=None,
        help="Commit SHA to record in the manifest (default: git rev-parse HEAD)",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Build the npm package and print a short summary."""
    args = parse_args(argv)
    git_commit: str | None | object
    if args.git_commit:
        git_commit = args.git_commit
    else:
        git_commit = ...
    manifest = build_npm_package(
        package_dir=args.package_dir,
        dist_dir=args.output,
        include_distributors=args.include_distributors,
        generated_at=args.generated_at,
        git_commit=git_commit,
        suppression_threshold=args.suppression_threshold,
    )
    dist = args.output or (args.package_dir / "dist")
    print(f"Wrote npm package {manifest.name}@{manifest.version} to {dist}")
    print(f"  include_distributors={manifest.include_distributors}")
    for name, count in manifest.counts.items():
        print(f"  {name}: {count}")
    for name, entry in manifest.aggregates.items():
        print(f"  aggregates/{name}: {entry.rows} rows, {entry.suppressed_rows} suppressed")
    print(f"  files: {len(manifest.files)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
