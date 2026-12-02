"""Golden dataset schema and validator for the extraction evals.

One JSON file per product in ``data/gold/``; the markdown it refers to is committed content-addressed in
``data/gold/markdown/<sha256>.md``. Every annotated value carries *evidence*: an exact quote from that markdown, its
character offsets and the SHA-256 of the markdown the offsets refer to.

Evidence rules (the annotator or the LLM only copies the quote; code computes the position):

* Text is ``path.read_text(encoding="utf-8")`` and the hash is ``sha256(text.encode("utf-8"))`` (the same as
  ``markdown_sha256`` in ``documents.jsonl``). Offsets are Python string indices: ``text[start:end] == quote``.
* If the hash matches, the stored offsets are checked directly.
* If the markdown was regenerated (different hash), the quote is searched in the new text and the offsets are
  recomputed ("re-anchored"). A quote that cannot be found is a validation error.

Run ``uv run python -m scripts.evals.gold [--write-offsets] data/gold/*.json`` to validate files (and fill in offsets).
Files whose name starts with ``_`` (the template) are skipped, even when the shell expands the glob. This is a first
stub: it checks the schema and the evidence, not yet comparison against extractions.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

GOLD_VERSION = "1"
GOLD_DIR = Path(__file__).resolve().parents[2] / "data" / "gold"
MARKDOWN_DIR = GOLD_DIR / "markdown"

LIST_NAMES = ("coverages", "exclusions", "limits_and_restrictions")


def markdown_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Evidence(BaseModel):
    """Where a gold value comes from: an exact quote, its offsets and the markdown hash they refer to."""

    doc_sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$", description="SHA-256 of the markdown text")
    quote: str = Field(..., min_length=1, description="Exact text copied from the markdown")
    start: int | None = Field(None, ge=0, description="Start offset of the quote (computed by code)")
    end: int | None = Field(None, ge=0, description="End offset (exclusive) of the quote (computed by code)")

    @model_validator(mode="after")
    def _offsets_are_consistent(self) -> Evidence:
        if (self.start is None) != (self.end is None):
            raise ValueError("start and end must be set together")
        if self.start is not None and self.end is not None and self.end - self.start != len(self.quote):
            raise ValueError("end - start must equal len(quote)")
        return self


class GoldValue(BaseModel):
    """One annotated scalar field. ``value: null`` means the documents say nothing (also graded)."""

    value: Any = None
    evidence: list[Evidence] = Field(default_factory=list)
    notes: str | None = None

    @model_validator(mode="after")
    def _non_null_values_need_evidence(self) -> GoldValue:
        if self.value is not None and not self.evidence:
            raise ValueError("a non-null gold value needs at least one evidence quote")
        return self


class GoldItem(BaseModel):
    """One expected list entry (a coverage, exclusion or limit) as a sparse object plus its evidence."""

    value: dict[str, Any] = Field(..., description="Sparse expected object; identify it with name/description")
    evidence: list[Evidence] = Field(..., min_length=1)
    notes: str | None = None


class GoldDocument(BaseModel):
    filename: str
    doc_sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$", description="markdown_sha256 from documents.jsonl")
    doc_type: str | None = None


class GoldProduct(BaseModel):
    """Gold annotation for one product."""

    gold_version: str = GOLD_VERSION
    product_id: str
    company_key: str
    product_name: str
    documents: list[GoldDocument] = Field(..., min_length=1)
    scalars: dict[str, GoldValue] = Field(default_factory=dict, description="Dotted ProductAnalysis path -> value")
    lists: dict[str, list[GoldItem]] = Field(default_factory=dict, description="coverages/exclusions/limits")
    must_not_include: dict[str, list[str]] = Field(
        default_factory=dict, description="Per list, descriptions of things that must NOT be extracted"
    )
    difficulty: Literal["easy", "medium", "hard"] = "medium"
    tags: list[str] = Field(default_factory=list)
    annotator: str | None = None
    annotated_at: str | None = None

    @field_validator("lists", "must_not_include")
    @classmethod
    def _known_list_names(cls, value: dict) -> dict:
        unknown = set(value) - set(LIST_NAMES)
        if unknown:
            raise ValueError(f"unknown list name(s) {sorted(unknown)}; expected {LIST_NAMES}")
        return value

    def evidence_items(self) -> list[Evidence]:
        found = [e for v in self.scalars.values() for e in v.evidence]
        found += [e for items in self.lists.values() for item in items for e in item.evidence]
        return found


@dataclass
class Anchor:
    start: int
    end: int
    re_anchored: bool  # True when the stored offsets were missing or stale and were recomputed from the quote


def anchor_quote(text: str, evidence: Evidence, *, hash_matches: bool) -> Anchor:
    """Locate ``evidence.quote`` in ``text``.

    With a matching hash the stored offsets must point at the quote. Otherwise (or if no offsets are stored) the
    quote is searched in the text; with several occurrences the one closest to the old ``start`` wins.

    Raises:
        ValueError: if the stored offsets are wrong for a matching hash, or the quote is not in the text.
    """
    quote = evidence.quote
    if evidence.start is not None and evidence.end is not None and hash_matches:
        if text[evidence.start : evidence.end] != quote:
            raise ValueError(f"offsets {evidence.start}:{evidence.end} do not point at the quote {quote[:40]!r}")
        return Anchor(evidence.start, evidence.end, re_anchored=False)

    positions = []
    index = text.find(quote)
    while index != -1:
        positions.append(index)
        index = text.find(quote, index + 1)
    if not positions:
        raise ValueError(f"quote not found in the markdown: {quote[:60]!r}")
    reference = evidence.start or 0
    start = min(positions, key=lambda p: abs(p - reference))
    return Anchor(start, start + len(quote), re_anchored=True)


def load_gold(path: Path) -> GoldProduct:
    return GoldProduct.model_validate_json(path.read_text(encoding="utf-8"))


def write_offsets(path: Path, markdown_dir: Path = MARKDOWN_DIR) -> int:
    """Fill in (or refresh) ``start``/``end`` of every evidence from its quote; returns how many were changed."""
    gold = load_gold(path)
    changed = 0
    for evidence in gold.evidence_items():
        md_path = markdown_dir / f"{evidence.doc_sha256}.md"
        if not md_path.exists():
            continue
        text = md_path.read_text(encoding="utf-8")
        try:
            anchor = anchor_quote(text, evidence, hash_matches=False)
        except ValueError:
            continue  # reported by the validator
        if (evidence.start, evidence.end) != (anchor.start, anchor.end):
            evidence.start, evidence.end = anchor.start, anchor.end
            changed += 1
    if changed:
        path.write_text(gold.model_dump_json(indent=2, exclude_none=False) + "\n", encoding="utf-8")
    return changed


def validate_gold_file(path: Path, markdown_dir: Path = MARKDOWN_DIR) -> list[str]:
    """Return a list of problems for one gold file (empty when it is valid)."""
    try:
        gold = load_gold(path)
    except Exception as exc:
        return [f"{path.name}: invalid schema: {exc}"]

    problems: list[str] = []
    declared = {d.doc_sha256 for d in gold.documents}
    texts: dict[str, str | None] = {}
    for sha in declared:
        md_path = markdown_dir / f"{sha}.md"
        if not md_path.exists():
            texts[sha] = None
            problems.append(f"{path.name}: markdown {sha[:12]}… is not committed at {md_path.name}")
            continue
        text = md_path.read_text(encoding="utf-8")
        texts[sha] = text
        if markdown_sha256(text) != sha:
            problems.append(f"{path.name}: {md_path.name} does not hash to its file name")

    for evidence in gold.evidence_items():
        if evidence.doc_sha256 not in declared:
            problems.append(f"{path.name}: evidence refers to undeclared document {evidence.doc_sha256[:12]}…")
            continue
        text = texts.get(evidence.doc_sha256)
        if text is None:
            continue
        try:
            anchor_quote(text, evidence, hash_matches=markdown_sha256(text) == evidence.doc_sha256)
        except ValueError as exc:
            problems.append(f"{path.name}: {exc}")
    return problems


def collect_gold_files(paths: list[Path] | None = None, *, gold_dir: Path = GOLD_DIR) -> tuple[list[Path], list[Path]]:
    """Resolve gold JSON paths, skipping underscore-prefixed templates.

    When ``paths`` is empty, use ``gold_dir/*.json``. Returns ``(to_check, skipped)``.
    """
    selected = list(paths) if paths else sorted(gold_dir.glob("*.json"))
    files = [path for path in selected if not path.name.startswith("_")]
    skipped = [path for path in selected if path.name.startswith("_")]
    return files, skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate golden dataset files (schema and evidence anchors).")
    parser.add_argument("files", nargs="*", type=Path, help="Gold JSON files (default: data/gold/*.json)")
    parser.add_argument("--write-offsets", action="store_true", help="Compute start/end from each quote and save")
    args = parser.parse_args(argv)

    files, skipped = collect_gold_files(args.files)
    for path in skipped:
        print(f"skipping {path.name} (underscore-prefixed files are templates)")
    if args.write_offsets:
        for path in files:
            print(f"{path.name}: {write_offsets(path)} offset(s) written")
    problems = [problem for path in files for problem in validate_gold_file(path)]
    for problem in problems:
        print(f"ERROR {problem}", file=sys.stderr)
    print(f"{len(files)} gold file(s) checked, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
