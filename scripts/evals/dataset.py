"""Dataset loading and analysis/markdown resolution for golden extraction evals."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from insurance_product_data_sp.schemas.insurance_product import ProductAnalysis
from scripts.config import PRODUCTS_STORAGE_PATH
from scripts.evals.gold import GOLD_DIR, MARKDOWN_DIR, GoldProduct, collect_gold_files, load_gold
from scripts.utils.companies import company_display_name, company_folder_path, find_company


@dataclass(frozen=True)
class LoadedAnalysis:
    """A parsed ProductAnalysis together with provenance metadata."""

    analysis: ProductAnalysis
    provider: str | None = None
    model: str | None = None
    prompt_hash: str | None = None
    analyzed_at: str | None = None
    source_path: Path | None = None


@dataclass(frozen=True)
class GoldEvalCase:
    """One golden evaluation case with resolved markdown inputs and saved-analysis metadata."""

    gold_path: Path
    gold: GoldProduct
    markdown_paths: list[Path]
    document_names: dict[str, str]
    company_name: str
    branches: list[str]
    analysis_path: Path | None

    @property
    def product_context(self) -> dict[str, Any]:
        """Product context dict compatible with ``AnalysisClient.analyze_product_documents``."""
        return {
            "product_name": self.gold.product_name,
            "branches": list(self.branches),
            "company": self.company_name,
        }


def _load_company_index(company_folder: Path) -> dict[str, tuple[dict[str, Any], Path]]:
    """Map product_id -> (index_entry, company_folder) for one company's ``index.json``."""
    index_path = company_folder / "index.json"
    if not index_path.exists():
        return {}
    raw = json.loads(index_path.read_text(encoding="utf-8"))
    blocks = raw if isinstance(raw, list) else [raw]
    mapping: dict[str, tuple[dict[str, Any], Path]] = {}
    for block in blocks:
        if not isinstance(block, dict):
            continue
        for entry in block.get("products", []):
            pid = entry.get("product_id")
            if pid:
                mapping[str(pid)] = (entry, company_folder)
    return mapping


def _extract_branches(entry: dict[str, Any] | None) -> list[str]:
    if not entry:
        return []
    branches = entry.get("branches")
    if branches is None:
        branches = entry.get("product_branch")
    if branches is None:
        return []
    if isinstance(branches, str):
        return [branches]
    return [str(b) for b in branches]


def _matches_filters(
    gold_path: Path,
    gold: GoldProduct,
    *,
    products: set[str] | None,
    company_keys: set[str] | None,
    difficulties: set[str] | None,
    tags: set[str] | None,
) -> bool:
    if products:
        candidates = {gold.product_id, gold.product_name, gold_path.stem, gold_path.name}
        if not (candidates & products):
            return False
    if company_keys and gold.company_key not in company_keys:
        return False
    if difficulties and gold.difficulty not in difficulties:
        return False
    if tags and not (set(gold.tags) & tags):
        return False
    return True


def load_gold_cases(
    paths: Sequence[Path] | None = None,
    *,
    gold_dir: Path = GOLD_DIR,
    markdown_dir: Path = MARKDOWN_DIR,
    products_root: Path = PRODUCTS_STORAGE_PATH,
    companies_path: Path | None = None,
    products: Sequence[str] | None = None,
    company_keys: Sequence[str] | None = None,
    difficulties: Sequence[str] | None = None,
    tags: Sequence[str] | None = None,
) -> list[GoldEvalCase]:
    """Load golden dataset cases and resolve their markdowns and saved analysis paths."""
    gold_files, _ = collect_gold_files(list(paths) if paths else None, gold_dir=gold_dir)

    product_filter = {p.strip() for p in products if p.strip()} if products else None
    company_filter = {c.strip() for c in company_keys if c.strip()} if company_keys else None
    diff_filter = {d.strip() for d in difficulties if d.strip()} if difficulties else None
    tag_filter = {t.strip() for t in tags if t.strip()} if tags else None

    company_cache: dict[str, tuple[str, Path | None, dict[str, tuple[dict[str, Any], Path]]]] = {}
    cases: list[GoldEvalCase] = []

    for gold_path in gold_files:
        gold = load_gold(gold_path)
        if not _matches_filters(
            gold_path,
            gold,
            products=product_filter,
            company_keys=company_filter,
            difficulties=diff_filter,
            tags=tag_filter,
        ):
            continue

        if gold.company_key not in company_cache:
            company_record = find_company(gold.company_key, path=companies_path)
            if company_record is not None:
                c_name = company_display_name(company_record) or gold.company_key
                c_folder = company_folder_path(company_record, base_path=products_root)
                c_index = _load_company_index(c_folder) if c_folder.exists() else {}
            else:
                c_name = gold.company_key
                c_folder = None
                c_index = {}
            company_cache[gold.company_key] = (c_name, c_folder, c_index)

        company_name, company_folder, index_map = company_cache[gold.company_key]
        entry, resolved_folder = index_map.get(gold.product_id, (None, company_folder))

        analysis_path: Path | None = None
        if resolved_folder is not None:
            if entry and entry.get("analysis_path"):
                candidate = resolved_folder / str(entry["analysis_path"])
                if candidate.exists():
                    analysis_path = candidate
            if analysis_path is None:
                fallback = resolved_folder / "analysis" / f"{gold.product_name}.json"
                if fallback.exists():
                    analysis_path = fallback

        markdown_paths: list[Path] = []
        document_names: dict[str, str] = {}
        for doc in gold.documents:
            md_path = markdown_dir / f"{doc.doc_sha256}.md"
            if not md_path.exists():
                raise FileNotFoundError(
                    f"Missing gold markdown {md_path} referenced by {gold_path.name} ({doc.filename})"
                )
            markdown_paths.append(md_path)
            document_names[str(md_path)] = doc.filename

        cases.append(
            GoldEvalCase(
                gold_path=gold_path,
                gold=gold,
                markdown_paths=markdown_paths,
                document_names=document_names,
                company_name=company_name,
                branches=_extract_branches(entry),
                analysis_path=analysis_path,
            )
        )

    return cases


def load_saved_analysis(analysis_path: Path) -> LoadedAnalysis:
    """Load a committed analysis JSON file (either full InsuranceProduct wrapper or ProductAnalysis)."""
    payload = json.loads(analysis_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object in {analysis_path}")

    raw_analysis = payload.get("analysis") if "analysis" in payload else payload
    analysis = ProductAnalysis.model_validate(raw_analysis)

    raw_metadata = payload.get("metadata")
    metadata: dict[str, Any] = raw_metadata if isinstance(raw_metadata, dict) else {}
    raw_provenance = metadata.get("analysis_provenance")
    provenance: dict[str, Any] = raw_provenance if isinstance(raw_provenance, dict) else {}

    return LoadedAnalysis(
        analysis=analysis,
        provider=provenance.get("provider"),
        model=provenance.get("model"),
        prompt_hash=provenance.get("prompt_hash"),
        analyzed_at=metadata.get("analyzed_at"),
        source_path=analysis_path,
    )
