# Observability: Opik tracing for the extraction pipeline

`scripts/lifecycle/extract/analyze_products.py` can send one trace per analyzed product to [Opik](https://www.comet.com/docs/opik/)
(Comet Opik Cloud). It is **opt-in**: without the key, or without the optional package, nothing changes.

## Setup

```bash
uv sync --extra eval          # installs opik (never needed by the library or the rest of the pipeline)
```

Add to `.env` (gitignored; never commit keys; `.env.example` lists the names):

```
OPIK_API_KEY=...              # from https://www.comet.com/opik (Settings -> API keys)
OPIK_WORKSPACE=...            # your Comet workspace name
OPIK_PROJECT_NAME=insurance-product-data-spain   # optional; this is the default
```

Then run the pipeline as usual (`uv run python -m scripts.lifecycle.extract.analyze_products --company-key C0737 ...`). Traces
appear in the project; they are flushed when the process exits.

Tracing is on only if **all** of these hold, otherwise every helper is an inert no-op:

1. `opik` is importable (the `eval` extra is installed),
2. `OPIK_API_KEY` (cloud) or `OPIK_URL_OVERRIDE` (self-hosted) is set in the environment or `.env`,
3. `OPIK_TRACK_DISABLE` is not `1/true/yes/on`.

Tracing errors are logged at debug level and never fail an analysis run. Tests run with `OPIK_TRACK_DISABLE=true`
(`tests/conftest.py`); tests that exercise tracing record in memory and stub the sender, so nothing is ever sent.

## What is traced

One trace `analyze_product` per product, created in `analyze_company_products`:

```
analyze_product                         metadata: run_id, company_key, product_id, branches, provider_mode,
â”œâ”€ route                                          provider_order, git_commit, schema_version, prompt_hash,
â”‚  â”œâ”€ llm_attempt   (type llm)                    input_hash, markdown_hashes, markdown_bytes, provider, model,
â”‚  â”œâ”€ validate                                    fallback_from, fallback_reason, skipped, has_quality_issues
â”‚  â”œâ”€ llm_attempt   (retry or fallback)
â”‚  â””â”€ validate
â””â”€ save                                 (only when a new analysis was written)
```

- `route` records the provider order and which provider answered; a fallback shows both.
- `llm_attempt` carries provider (`google_ai` / `mistral`), model, attempt number, token usage and latency, so Opik
  computes cost. A failed attempt shows its error; invalid output is flagged on the following `validate` span.
- `run_id` (`<company_key>-<UTC start>`) is also written to `data/runs.jsonl` (`details.run_id`), so a trace joins to
  its run-log entry. `git_commit` is the same value as the run log's.
- **Hashes and sizes only.** The markdown of the source documents and the raw model output are never logged.
- Distributor data (which includes natural persons) is never traced; nothing outside the product-analysis path is.

## prompt_hash

`runs.jsonl` entries from `analyze_products` now carry `prompt_hash`, which was always `null` before. It is also stored
in each new analysis's `metadata.analysis_provenance.prompt_hash`. It is the SHA-256 of the system prompt, the user
prompt template (`USER_PROMPT_TEMPLATE` in `scripts/clients/gemini.py`) and the `ProductAnalysis` JSON Schema
(`scripts/utils/prompt_hash.py`). It does not include the model, the documents or Mistral's extra JSON-mode
instruction (those are recorded separately). It does not influence the idempotency check: changing a prompt does not
by itself trigger re-analysis.

## Provider integrations (findings)

- **Mistral:** `opik.integrations.mistral.track_mistral` does not import with our locked `mistralai==3.9.0`
  (`ImportError: cannot import name 'Mistral' from 'mistralai'`: it targets the v1 SDK, `from mistralai import
  Mistral`, while we use `from mistralai.client import Mistral`). We record the call with a manual `llm_attempt` span.
- **Gemini:** `opik.integrations.genai.track_genai` does wrap our `genai.Client`, but it logs the full prompt, i.e. the
  whole markdown, as span input. We use the same manual span for both providers instead, so the trace contains sizes
  and hashes only and behaves identically across providers.

## Limits and data location

Opik Cloud free plan: 25k spans per month (a full run of all products is on the order of a few hundred spans), 60 days
retention, US data region. Only identifiers, hashes, sizes, model names and token counts are sent.
