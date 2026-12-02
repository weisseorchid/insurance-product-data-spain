# Golden dataset (extraction evals)

Hand-verified answers for a small set of products. Evals score every extraction run against these files, so they must
be right and traceable to the source text.

## Layout

```
data/gold/
  README.md
  _template.json            copy this to start a product (files starting with "_" are ignored by the validator)
  <company_key>_<product_name>.json   one file per product
  markdown/<markdown_sha256>.md       the exact markdown the evidence points into (committed, content-addressed)
```

The schema is `scripts/evals/gold.py` (`GoldProduct`).

## Annotating a product

1. Copy `_template.json`; fill `product_id`, `company_key`, `product_name` from `index.json`.
2. For each source document, copy its markdown to `data/gold/markdown/<markdown_sha256>.md`. The hash is
   `markdown_sha256` in the company's `documents.jsonl`; the markdown itself is in the (gitignored)
   `.cache/insurance-docs/<pdf_sha[:2]>/<pdf_sha>.md`. List it under `documents`.
   Files over 500 KB need an explicit decision (the pre-commit large-file check).
3. Start from the stored analysis (`analysis/<product>.json`) and **correct it against the document**, not the other
   way round. Copy the fields you verified into `scalars` (dotted path into `ProductAnalysis`, e.g.
   `contract_terms.renewal_type`) and the coverages / exclusions / limits into `lists`.
4. For every non-null value add evidence: `doc_sha256` plus the **exact quote** copied from the markdown (no
   paraphrase, no ellipsis, no whitespace edits). Leave `start`/`end` as `null`.
5. Use `value: null` when the documents say nothing (e.g. no insurer cancellation notice). "Nothing" is graded too.
6. Use `must_not_include` for traps: things that look covered but are not, or belong to another product.
7. Run `uv run python -m scripts.evals.gold --write-offsets data/gold/<file>.json`, or `data/gold/*.json` for every
   product. It computes `start`/`end` from each quote and saves them, then validates; unknown quotes are reported as
   errors. Files whose name starts with `_` (the template) are skipped, even when the shell expands the glob.

## Evidence rules

- Text is `path.read_text(encoding="utf-8")`, hash is `sha256(text.encode("utf-8"))`; offsets are Python string
  indices: `text[start:end] == quote`.
- Same hash: the stored offsets are checked directly. Different hash (the PDF was converted again): the quote is
  searched in the new text and the offsets are recomputed, so annotations survive re-conversion.
- Only the quote is hand- or LLM-written; code always computes the offsets.

## Coverage goals

12-15 products across companies and branches, 2-3 hard cases (poor markdown, fallback runs), a core set of fields per
product rather than every field. Fields to cover: scalars (`product_summary.product_type`, `contract_terms.*`,
`obligations.claim_notification_deadline_days`, `geographic_coverage.primary_territory`) and the basic coverages with
`capital_or_limit` and `waiting_period_days`, the main exclusions and the key limits.
