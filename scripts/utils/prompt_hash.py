"""Hash of everything that steers an extraction prompt (provider-neutral).

``compute_prompt_hash`` covers the system prompt, the user prompt template and the ``ProductAnalysis`` JSON Schema.
It identifies a *prompt version* in ``runs.jsonl``, analysis provenance and Opik traces/experiments. It does not
include the model, the documents or provider-specific wrappers (e.g. Mistral's extra JSON-mode instruction); those
are recorded separately (``model``, ``input_hash``, provider).
"""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache

from insurance_product_data_sp.schemas.insurance_product import ProductAnalysis


@lru_cache(maxsize=1)
def compute_prompt_hash() -> str:
    """SHA-256 (hex) of the system prompt, user prompt template and analysis schema."""
    from scripts.clients.gemini import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE  # lazy: needs the pipeline extra

    payload = {
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt_template": USER_PROMPT_TEMPLATE,
        "schema": ProductAnalysis.model_json_schema(),
    }
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
