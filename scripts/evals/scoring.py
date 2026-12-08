"""Scoring and judge engine for comparing ProductAnalysis extractions against golden data."""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from insurance_product_data_sp.schemas.insurance_product import ProductAnalysis
from scripts.evals.gold import LIST_NAMES, GoldProduct

# Scalar fields whose values are identifiers/enums rather than prose
_EXACT_CODE_SCALARS = frozenset(
    {
        "product_summary.administrative_code",
        "contract_terms.renewal_type",
    }
)

# Sparse attribute keys per list (excluding the primary identifier key)
_LIST_ATTRIBUTE_KEYS: dict[str, tuple[str, ...]] = {
    "coverages": ("category", "capital_or_limit", "waiting_period_days"),
    "exclusions": ("category",),
    "limits_and_restrictions": ("limit_type", "limit_value", "conditions"),
}

_STOPWORDS_ES = frozenset(
    {
        "a",
        "al",
        "con",
        "contra",
        "de",
        "del",
        "e",
        "el",
        "en",
        "la",
        "las",
        "lo",
        "los",
        "o",
        "para",
        "por",
        "se",
        "sin",
        "su",
        "sus",
        "u",
        "un",
        "una",
        "y",
    }
)

_RENEWAL_SYNONYMS: dict[str, str] = {
    "automatic": "automatic",
    "automatica": "automatic",
    "automatico": "automatic",
    "tacita": "automatic",
    "prorrogable": "automatic",
    "manual": "manual",
    "none": "none",
    "no": "none",
}


def normalize_text(value: str) -> str:
    """Lowercase, strip accents, collapse punctuation and whitespace for Spanish text comparison."""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_ish = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    lowered = ascii_ish.lower()
    cleaned = re.sub(r"[^a-z0-9€%]+", " ", lowered)
    return " ".join(cleaned.split())


def _content_tokens(value: str) -> set[str]:
    return {tok for tok in normalize_text(value).split() if tok not in _STOPWORDS_ES}


def _normalize_code(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", normalize_text(value))


def _normalize_renewal(value: str) -> str:
    norm = normalize_text(value)
    for token in norm.split():
        if token in _RENEWAL_SYNONYMS:
            return _RENEWAL_SYNONYMS[token]
    return norm


def _text_similarity(expected: str, predicted: str) -> float:
    """Heuristic similarity in [0.0, 1.0] combining sequence ratio and token recall."""
    exp_norm = normalize_text(expected)
    pred_norm = normalize_text(predicted)
    if not exp_norm and not pred_norm:
        return 1.0
    if not exp_norm or not pred_norm:
        return 0.0
    if exp_norm == pred_norm:
        return 1.0
    if exp_norm in pred_norm or pred_norm in exp_norm:
        shorter = min(len(exp_norm), len(pred_norm))
        longer = max(len(exp_norm), len(pred_norm))
        if shorter / longer >= 0.45:
            return 0.9

    seq = SequenceMatcher(None, exp_norm, pred_norm).ratio()
    exp_tokens = _content_tokens(expected)
    pred_tokens = _content_tokens(predicted)
    if exp_tokens and pred_tokens:
        overlap = len(exp_tokens & pred_tokens)
        recall = overlap / len(exp_tokens)
        f1 = (2 * overlap) / (len(exp_tokens) + len(pred_tokens))
        token_score = 0.6 * recall + 0.4 * f1
    else:
        token_score = seq
    return max(seq, token_score)


def _normalize_money_or_unit(value: Any) -> str:
    text = normalize_text(str(value))
    # Normalize Spanish thousands separators (100.000 -> 100000) and euro/eur variants
    text = re.sub(r"\b(\d+)\s+(\d{3})\b", r"\1\2", text)
    text = text.replace("€", " eur").replace("euros", "eur").replace("euro", "eur")
    return " ".join(text.split())


def resolve_scalar_path(analysis: ProductAnalysis, dotted_path: str) -> Any:
    """Resolve a dotted ``ProductAnalysis`` field path, validating against the schema.

    Missing optional parent sections (e.g. ``pricing is None`` when checking
    ``pricing.base_premium``) return ``None``. Unknown field names raise ``KeyError``.
    """
    parts = dotted_path.split(".")
    current: Any = analysis
    current_model: type[BaseModel] | None = ProductAnalysis

    for part in parts:
        if current_model is not None:
            if part not in current_model.model_fields:
                raise KeyError(f"Unknown ProductAnalysis path {dotted_path!r} (no field {part!r})")
            field_info = current_model.model_fields[part]
            annotation = field_info.annotation
            next_model: type[BaseModel] | None = None
            # Unwrap Optional/Union annotations to find nested BaseModel if any
            args = getattr(annotation, "__args__", ()) or ()
            for candidate in (annotation, *args):
                if isinstance(candidate, type) and issubclass(candidate, BaseModel):
                    next_model = candidate
                    break
            current_model = next_model

        if current is None:
            continue
        if isinstance(current, BaseModel):
            current = getattr(current, part)
        elif isinstance(current, dict):
            current = current[part]
        else:
            raise KeyError(f"Cannot traverse into {type(current).__name__} at {dotted_path!r}")

    return current


def _is_empty_prediction(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return len(value) == 0
    return False


def _grade_deterministic_scalar(path: str, expected: Any, predicted: Any) -> tuple[bool, float, str] | None:
    """Return ``(handled=True, score, reason)`` when deterministic grading applies, else ``None``."""
    if expected is None:
        passed = _is_empty_prediction(predicted)
        return (True, 1.0 if passed else 0.0, "abstention matched" if passed else f"hallucinated {predicted!r}")

    if isinstance(expected, bool):
        if not isinstance(predicted, bool):
            return (True, 0.0, f"expected bool {expected!r}, got {predicted!r}")
        ok = predicted is expected
        return (True, 1.0 if ok else 0.0, "exact bool match" if ok else f"expected {expected}, got {predicted}")

    if isinstance(expected, int | float):
        if predicted is None or isinstance(predicted, bool):
            return (True, 0.0, f"expected {expected!r}, got {predicted!r}")
        if isinstance(predicted, int | float) and float(predicted) == float(expected):
            return (True, 1.0, "exact numeric match")
        return (True, 0.0, f"expected {expected!r}, got {predicted!r}")

    if isinstance(expected, str) and path in _EXACT_CODE_SCALARS:
        if _is_empty_prediction(predicted):
            return (True, 0.0, f"expected {expected!r}, got {predicted!r}")
        if path == "contract_terms.renewal_type":
            ok = _normalize_renewal(expected) == _normalize_renewal(str(predicted))
        else:
            ok = _normalize_code(expected) == _normalize_code(str(predicted))
        return (True, 1.0 if ok else 0.0, "normalized match" if ok else f"expected {expected!r}, got {predicted!r}")

    if isinstance(expected, list) and not expected:
        passed = _is_empty_prediction(predicted)
        return (True, 1.0 if passed else 0.0, "empty list matched" if passed else f"unexpected items {predicted!r}")

    return None


def _item_display(item: dict[str, Any], list_name: str) -> str:
    if list_name == "coverages":
        parts = [item.get("name"), item.get("description"), item.get("capital_or_limit")]
    elif list_name == "exclusions":
        parts = [item.get("description"), item.get("category")]
    else:
        parts = [
            item.get("coverage_name"),
            item.get("limit_type"),
            item.get("limit_value"),
            item.get("conditions"),
        ]
    return " | ".join(str(p) for p in parts if p not in (None, ""))


def _item_match_text(item: dict[str, Any], list_name: str) -> str:
    if list_name == "coverages":
        return str(item.get("name") or item.get("description") or "")
    if list_name == "exclusions":
        return str(item.get("description") or "")
    return " ".join(
        str(item.get(k) or "") for k in ("coverage_name", "limit_type", "limit_value", "conditions")
    ).strip()


def _grade_attribute_deterministic(attr: str, expected: Any, predicted: Any) -> tuple[float, str]:
    if expected is None:
        ok = _is_empty_prediction(predicted)
        return (1.0 if ok else 0.0, "null matched" if ok else f"expected null, got {predicted!r}")

    if isinstance(expected, bool):
        ok = isinstance(predicted, bool) and predicted is expected
        return (1.0 if ok else 0.0, "exact match" if ok else f"expected {expected!r}, got {predicted!r}")

    if isinstance(expected, int | float):
        if (
            isinstance(predicted, int | float)
            and not isinstance(predicted, bool)
            and float(predicted) == float(expected)
        ):
            return (1.0, "exact numeric match")
        return (0.0, f"expected {expected!r}, got {predicted!r}")

    if attr == "category":
        exp_val = expected.value if hasattr(expected, "value") else str(expected)
        pred_val = predicted.value if hasattr(predicted, "value") else str(predicted or "")
        ok = normalize_text(exp_val) == normalize_text(pred_val)
        return (1.0 if ok else 0.0, "category match" if ok else f"expected {exp_val!r}, got {pred_val!r}")

    if _is_empty_prediction(predicted):
        return (0.0, f"missing {attr} (expected {expected!r})")

    exp_norm = _normalize_money_or_unit(expected)
    pred_norm = _normalize_money_or_unit(predicted)
    if exp_norm == pred_norm:
        return (1.0, "normalized match")
    sim = _text_similarity(exp_norm, pred_norm)
    if sim >= 0.72:
        return (1.0, f"fuzzy match ({sim:.2f})")
    if sim >= 0.45:
        return (0.5, f"partial match ({sim:.2f})")
    return (0.0, f"mismatch ({sim:.2f}): expected {expected!r}, got {predicted!r}")


# =============================================================================
# Semantic Judgment Contract (Heuristic or Batched LLM-as-Judge)
# =============================================================================


class ScalarVerdict(BaseModel):
    path: str
    score: float = Field(..., ge=0.0, le=1.0)
    reason: str = ""


class ListMatchVerdict(BaseModel):
    list_name: str
    gold_index: int
    matched_pred_index: int | None = None
    match_score: float = Field(0.0, ge=0.0, le=1.0)
    attribute_scores: dict[str, float] = Field(default_factory=dict)
    reason: str = ""


class TrapVerdict(BaseModel):
    list_name: str
    trap_index: int
    triggered: bool = False
    matched_pred_index: int | None = None
    reason: str = ""


class ProductSemanticJudgment(BaseModel):
    scalars: list[ScalarVerdict] = Field(default_factory=list)
    list_matches: list[ListMatchVerdict] = Field(default_factory=list)
    traps: list[TrapVerdict] = Field(default_factory=list)


class SemanticJudge(Protocol):
    """Grades the semantic portions of one gold product against a predicted ProductAnalysis."""

    name: str

    def judge_product(
        self,
        gold: GoldProduct,
        analysis: ProductAnalysis,
        semantic_scalars: dict[str, tuple[Any, Any]],
    ) -> ProductSemanticJudgment: ...


class HeuristicJudge:
    """Offline, deterministic semantic judge using Spanish-aware text normalization and similarity."""

    name = "heuristic"

    def __init__(self, scalar_threshold: float = 0.65, item_threshold: float = 0.52, trap_threshold: float = 0.68):
        self.scalar_threshold = scalar_threshold
        self.item_threshold = item_threshold
        self.trap_threshold = trap_threshold

    def _score_scalar(self, expected: Any, predicted: Any) -> tuple[float, str]:
        if _is_empty_prediction(predicted):
            return 0.0, f"missing (expected {expected!r})"

        if isinstance(expected, list):
            if not isinstance(predicted, list):
                return 0.0, f"expected list, got {type(predicted).__name__}"
            if not predicted:
                return 0.0, "empty predicted list"
            hits = 0.0
            for exp_item in expected:
                best = max(_text_similarity(str(exp_item), str(pred_item)) for pred_item in predicted)
                if best >= self.item_threshold:
                    hits += 1.0
                elif best >= 0.38:
                    hits += 0.5
            score = hits / len(expected)
            return score, f"{hits:.1f}/{len(expected)} expected items matched"

        sim = _text_similarity(str(expected), str(predicted))
        if sim >= self.scalar_threshold:
            return 1.0, f"similarity {sim:.2f}"
        if sim >= 0.45:
            return 0.5, f"partial similarity {sim:.2f}"
        return 0.0, f"mismatch (similarity {sim:.2f}): expected {expected!r}, got {predicted!r}"

    def judge_product(
        self,
        gold: GoldProduct,
        analysis: ProductAnalysis,
        semantic_scalars: dict[str, tuple[Any, Any]],
    ) -> ProductSemanticJudgment:
        scalar_verdicts = []
        for path, (expected, predicted) in semantic_scalars.items():
            score, reason = self._score_scalar(expected, predicted)
            scalar_verdicts.append(ScalarVerdict(path=path, score=score, reason=reason))

        raw = analysis.model_dump(mode="json")
        list_verdicts: list[ListMatchVerdict] = []
        trap_verdicts: list[TrapVerdict] = []

        for list_name in LIST_NAMES:
            pred_items = raw.get(list_name, [])
            gold_items = gold.lists.get(list_name, [])

            for g_idx, g_item in enumerate(gold_items):
                g_text = _item_match_text(g_item.value, list_name)
                best_idx: int | None = None
                best_sim = 0.0
                for p_idx, p_item in enumerate(pred_items):
                    p_text = _item_match_text(p_item, list_name)
                    sim = _text_similarity(g_text, p_text)
                    if list_name == "coverages" and p_item.get("description"):
                        sim = max(sim, 0.85 * _text_similarity(g_text, str(p_item["description"])))
                    if sim > best_sim:
                        best_sim = sim
                        best_idx = p_idx

                if best_idx is not None and best_sim >= self.item_threshold:
                    matched_pred = pred_items[best_idx]
                    attr_scores: dict[str, float] = {}
                    for attr in _LIST_ATTRIBUTE_KEYS[list_name]:
                        if attr in g_item.value:
                            a_score, _ = _grade_attribute_deterministic(
                                attr, g_item.value[attr], matched_pred.get(attr)
                            )
                            attr_scores[attr] = a_score
                    list_verdicts.append(
                        ListMatchVerdict(
                            list_name=list_name,
                            gold_index=g_idx,
                            matched_pred_index=best_idx,
                            match_score=1.0,
                            attribute_scores=attr_scores,
                            reason=f"matched #{best_idx} ({best_sim:.2f})",
                        )
                    )
                else:
                    list_verdicts.append(
                        ListMatchVerdict(
                            list_name=list_name,
                            gold_index=g_idx,
                            matched_pred_index=None,
                            match_score=0.0,
                            attribute_scores={},
                            reason=f"no match (best {best_sim:.2f})",
                        )
                    )

            for t_idx, trap_desc in enumerate(gold.must_not_include.get(list_name, [])):
                best_idx = None
                best_sim = 0.0
                for p_idx, p_item in enumerate(pred_items):
                    sim = _text_similarity(trap_desc, _item_display(p_item, list_name))
                    if sim > best_sim:
                        best_sim = sim
                        best_idx = p_idx
                triggered = best_idx is not None and best_sim >= self.trap_threshold
                trap_verdicts.append(
                    TrapVerdict(
                        list_name=list_name,
                        trap_index=t_idx,
                        triggered=triggered,
                        matched_pred_index=best_idx if triggered else None,
                        reason=f"matched #{best_idx} ({best_sim:.2f})" if triggered else f"clear (max {best_sim:.2f})",
                    )
                )

        return ProductSemanticJudgment(
            scalars=scalar_verdicts,
            list_matches=list_verdicts,
            traps=trap_verdicts,
        )


_LLM_JUDGE_SYSTEM_PROMPT = """You are a strict evaluator for Spanish insurance product extractions.
Compare a predicted ProductAnalysis against a hand-verified golden annotation.
Rules:
1. For semantic scalars: score 1.0 if the predicted value conveys the same factual meaning (even with different Spanish phrasing), 0.5 if only partially right or missing a key qualifier (e.g. 'España' when gold specifies 'Mundial, con residencia en territorio nacional' is 0.0 or at most 0.5), 0.0 if contradictory, missing, or wrong scope.
2. For list items (coverages, exclusions, limits_and_restrictions): match each gold item (by gold_index) to the single best predicted item (by 0-based index in the predicted list), or null if not extracted. Remember predicted lists may contain many valid unannotated items; only judge recall of the gold items.
3. For each matched gold item, score every requested sparse attribute key in [0.0, 0.5, 1.0]:
   - null expected: 1.0 only if predicted attribute is null/absent, else 0.0.
   - waiting_period_days / category / capital_or_limit / limit_type / limit_value / conditions: 1.0 if equivalent (e.g. '100.000€' == '100.000 €'), 0.5 if partial, 0.0 if wrong/missing.
4. For must_not_include traps: triggered=true ONLY if a predicted item actually asserts/includes that forbidden item (false positive/distractor/other product)."""


class LLMJudge:
    """Batched LLM-as-a-judge (one structured call per product) using Gemini or Mistral."""

    def __init__(self, provider: Literal["gemini", "mistral"] = "gemini", model: str | None = None):
        self.provider = provider
        if provider == "gemini":
            from google import genai

            from scripts.clients.gemini import GEMINI_MODEL

            self.model = model or GEMINI_MODEL
            self._gemini = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
            self._mistral = None
        elif provider == "mistral":
            from mistralai.client import Mistral

            from scripts.clients.mistral import mistral_model_from_env

            api_key = os.getenv("MISTRAL_API_KEY")
            if not api_key:
                raise ValueError("MISTRAL_API_KEY is not set for --judge-provider mistral")
            self.model = model or mistral_model_from_env()
            self._mistral = Mistral(api_key=api_key)
            self._gemini = None
        else:
            raise ValueError(f"Unsupported judge provider: {provider!r}")
        self.name = f"llm:{provider}:{self.model}"

    def _build_prompt(
        self,
        gold: GoldProduct,
        analysis: ProductAnalysis,
        semantic_scalars: dict[str, tuple[Any, Any]],
    ) -> str:
        raw = analysis.model_dump(mode="json")
        payload = {
            "product": {
                "product_id": gold.product_id,
                "product_name": gold.product_name,
                "company_key": gold.company_key,
            },
            "semantic_scalars": [
                {
                    "path": path,
                    "gold": exp,
                    "predicted": pred,
                    "notes": gold.scalars[path].notes if path in gold.scalars else None,
                }
                for path, (exp, pred) in semantic_scalars.items()
            ],
            "lists": {
                lname: {
                    "gold_items": [
                        {
                            "gold_index": idx,
                            "expected": item.value,
                            "requested_attributes": [k for k in _LIST_ATTRIBUTE_KEYS[lname] if k in item.value],
                            "notes": item.notes,
                        }
                        for idx, item in enumerate(gold.lists.get(lname, []))
                    ],
                    "predicted_items": [{"pred_index": idx, **p} for idx, p in enumerate(raw.get(lname, []))],
                }
                for lname in LIST_NAMES
            },
            "must_not_include": {
                lname: [{"trap_index": idx, "description": desc} for idx, desc in enumerate(traps)]
                for lname, traps in gold.must_not_include.items()
                if traps
            },
        }
        return (
            "Evaluate this extraction against the golden annotation and return JSON matching ProductSemanticJudgment.\n\n"
            + json.dumps(payload, ensure_ascii=False, indent=2)
        )

    def judge_product(
        self,
        gold: GoldProduct,
        analysis: ProductAnalysis,
        semantic_scalars: dict[str, tuple[Any, Any]],
    ) -> ProductSemanticJudgment:
        prompt = self._build_prompt(gold, analysis, semantic_scalars)
        if self.provider == "gemini":
            from google.genai import types

            assert self._gemini is not None
            response = self._gemini.models.generate_content(
                model=self.model,
                contents=[prompt],
                config=types.GenerateContentConfig(
                    system_instruction=_LLM_JUDGE_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=ProductSemanticJudgment,
                    temperature=0.0,
                ),
            )
            if not response.text:
                raise ValueError("Gemini judge returned empty response")
            return ProductSemanticJudgment.model_validate_json(response.text)

        assert self._mistral is not None
        schema = json.dumps(ProductSemanticJudgment.model_json_schema(), ensure_ascii=False)
        resp = self._mistral.chat.complete(
            model=self.model,
            messages=[
                {
                    "role": "system",
                    "content": (f"{_LLM_JUDGE_SYSTEM_PROMPT}\nRespond with a single JSON object matching:\n{schema}"),
                },
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
            temperature=0.0,
        )
        content = resp.choices[0].message.content if resp.choices else None
        if not isinstance(content, str) or not content:
            raise ValueError("Mistral judge returned empty response")
        return ProductSemanticJudgment.model_validate_json(content)


# =============================================================================
# Structured Evaluation Results & Aggregation
# =============================================================================


@dataclass(frozen=True)
class ScalarResult:
    path: str
    expected: Any
    predicted: Any
    score: float
    is_null_gold: bool
    mode: str  # "deterministic" or judge.name
    reason: str = ""
    notes: str | None = None


@dataclass(frozen=True)
class ListItemResult:
    list_name: str
    gold_index: int
    expected: dict[str, Any]
    matched_pred_index: int | None
    matched_pred_summary: str | None
    match_score: float
    attribute_scores: dict[str, float]
    reason: str = ""


@dataclass(frozen=True)
class TrapResult:
    list_name: str
    trap_index: int
    description: str
    triggered: bool
    matched_pred_index: int | None
    matched_pred_summary: str | None
    reason: str = ""


@dataclass
class ProductEvalResult:
    product_id: str
    company_key: str
    product_name: str
    difficulty: str
    tags: list[str]
    judge_name: str
    provider: str | None = None
    model: str | None = None
    prompt_hash: str | None = None
    scalar_results: list[ScalarResult] = field(default_factory=list)
    list_results: list[ListItemResult] = field(default_factory=list)
    trap_results: list[TrapResult] = field(default_factory=list)
    error: str | None = None

    @property
    def scalar_accuracy(self) -> float | None:
        if not self.scalar_results:
            return None
        return sum(r.score for r in self.scalar_results) / len(self.scalar_results)

    @property
    def null_accuracy(self) -> float | None:
        nulls = [r for r in self.scalar_results if r.is_null_gold]
        if not nulls:
            return None
        return sum(r.score for r in nulls) / len(nulls)

    @property
    def list_recall(self) -> float | None:
        if not self.list_results:
            return None
        return sum(r.match_score for r in self.list_results) / len(self.list_results)

    def recall_for_list(self, list_name: str) -> float | None:
        items = [r for r in self.list_results if r.list_name == list_name]
        if not items:
            return None
        return sum(r.match_score for r in items) / len(items)

    @property
    def list_field_accuracy(self) -> float | None:
        matched_scores = [
            score
            for item in self.list_results
            if item.matched_pred_index is not None
            for score in item.attribute_scores.values()
        ]
        if not matched_scores:
            has_expected_attrs = any(
                any(k in item.expected for k in _LIST_ATTRIBUTE_KEYS[item.list_name]) for item in self.list_results
            )
            return 0.0 if (has_expected_attrs and self.list_results) else None
        return sum(matched_scores) / len(matched_scores)

    @property
    def trap_pass_rate(self) -> float | None:
        if not self.trap_results:
            return None
        passed = sum(1 for t in self.trap_results if not t.triggered)
        return passed / len(self.trap_results)

    @property
    def overall_score(self) -> float:
        if self.error:
            return 0.0
        parts = [
            value
            for value in (
                self.scalar_accuracy,
                self.list_recall,
                self.list_field_accuracy,
                self.trap_pass_rate,
            )
            if value is not None
        ]
        return sum(parts) / len(parts) if parts else 0.0

    def metrics_dict(self) -> dict[str, float]:
        metrics = {"overall_score": round(self.overall_score, 4)}
        for name, val in (
            ("scalar_accuracy", self.scalar_accuracy),
            ("null_accuracy", self.null_accuracy),
            ("list_recall", self.list_recall),
            ("list_field_accuracy", self.list_field_accuracy),
            ("trap_pass_rate", self.trap_pass_rate),
            ("coverages_recall", self.recall_for_list("coverages")),
            ("exclusions_recall", self.recall_for_list("exclusions")),
            ("limits_recall", self.recall_for_list("limits_and_restrictions")),
        ):
            if val is not None:
                metrics[name] = round(val, 4)
        return metrics


def score_product(
    gold: GoldProduct,
    analysis: ProductAnalysis,
    *,
    judge: SemanticJudge | None = None,
    provider: str | None = None,
    model: str | None = None,
    prompt_hash: str | None = None,
) -> ProductEvalResult:
    """Compare one predicted ``ProductAnalysis`` against a ``GoldProduct``."""
    active_judge: SemanticJudge = judge or HeuristicJudge()
    scalar_results: list[ScalarResult] = []
    semantic_scalars: dict[str, tuple[Any, Any]] = {}

    for path, gold_val in gold.scalars.items():
        predicted = resolve_scalar_path(analysis, path)
        det = _grade_deterministic_scalar(path, gold_val.value, predicted)
        if det is not None:
            _, score, reason = det
            scalar_results.append(
                ScalarResult(
                    path=path,
                    expected=gold_val.value,
                    predicted=predicted,
                    score=score,
                    is_null_gold=gold_val.value is None,
                    mode="deterministic",
                    reason=reason,
                    notes=gold_val.notes,
                )
            )
        else:
            semantic_scalars[path] = (gold_val.value, predicted)

    judgment = active_judge.judge_product(gold, analysis, semantic_scalars)
    verdict_by_path = {v.path: v for v in judgment.scalars}
    for path, (expected, predicted) in semantic_scalars.items():
        verdict = verdict_by_path.get(path)
        scalar_results.append(
            ScalarResult(
                path=path,
                expected=expected,
                predicted=predicted,
                score=float(verdict.score) if verdict else 0.0,
                is_null_gold=False,
                mode=active_judge.name,
                reason=verdict.reason if verdict else "judge omitted scalar",
                notes=gold.scalars[path].notes,
            )
        )

    raw = analysis.model_dump(mode="json")
    match_lookup = {(m.list_name, m.gold_index): m for m in judgment.list_matches}
    list_results: list[ListItemResult] = []
    for list_name in LIST_NAMES:
        pred_items = raw.get(list_name, [])
        for g_idx, g_item in enumerate(gold.lists.get(list_name, [])):
            match = match_lookup.get((list_name, g_idx))
            pred_idx = match.matched_pred_index if match else None
            if pred_idx is not None and not (0 <= pred_idx < len(pred_items)):
                pred_idx = None
            pred_summary = _item_display(pred_items[pred_idx], list_name) if pred_idx is not None else None
            attr_scores = dict(match.attribute_scores) if (match and pred_idx is not None) else {}
            if pred_idx is not None:
                matched_pred = pred_items[pred_idx]
                for attr in _LIST_ATTRIBUTE_KEYS[list_name]:
                    if attr in g_item.value and attr not in attr_scores:
                        a_score, _ = _grade_attribute_deterministic(attr, g_item.value[attr], matched_pred.get(attr))
                        attr_scores[attr] = a_score
            list_results.append(
                ListItemResult(
                    list_name=list_name,
                    gold_index=g_idx,
                    expected=g_item.value,
                    matched_pred_index=pred_idx,
                    matched_pred_summary=pred_summary,
                    match_score=float(match.match_score) if (match and pred_idx is not None) else 0.0,
                    attribute_scores=attr_scores,
                    reason=match.reason if match else "judge omitted item",
                )
            )

    trap_lookup = {(t.list_name, t.trap_index): t for t in judgment.traps}
    trap_results: list[TrapResult] = []
    for list_name in LIST_NAMES:
        pred_items = raw.get(list_name, [])
        for t_idx, trap_desc in enumerate(gold.must_not_include.get(list_name, [])):
            tv = trap_lookup.get((list_name, t_idx))
            pred_idx = tv.matched_pred_index if tv else None
            if pred_idx is not None and not (0 <= pred_idx < len(pred_items)):
                pred_idx = None
            pred_summary = _item_display(pred_items[pred_idx], list_name) if pred_idx is not None else None
            trap_results.append(
                TrapResult(
                    list_name=list_name,
                    trap_index=t_idx,
                    description=trap_desc,
                    triggered=bool(tv.triggered) if tv else False,
                    matched_pred_index=pred_idx,
                    matched_pred_summary=pred_summary,
                    reason=tv.reason if tv else "",
                )
            )

    return ProductEvalResult(
        product_id=gold.product_id,
        company_key=gold.company_key,
        product_name=gold.product_name,
        difficulty=gold.difficulty,
        tags=list(gold.tags),
        judge_name=active_judge.name,
        provider=provider,
        model=model,
        prompt_hash=prompt_hash,
        scalar_results=scalar_results,
        list_results=list_results,
        trap_results=trap_results,
    )


def summarize_results(results: list[ProductEvalResult]) -> dict[str, Any]:
    """Aggregate micro- and macro-metrics across a suite of ``ProductEvalResult``s."""
    successful = [r for r in results if not r.error]
    failed = [r for r in results if r.error]

    all_scalars = [s for r in successful for s in r.scalar_results]
    all_nulls = [s for s in all_scalars if s.is_null_gold]
    all_list_items = [li for r in successful for li in r.list_results]
    all_attr_scores = [
        score for li in all_list_items if li.matched_pred_index is not None for score in li.attribute_scores.values()
    ]
    all_traps = [t for r in successful for t in r.trap_results]

    def _mean(vals: list[float]) -> float | None:
        return round(sum(vals) / len(vals), 4) if vals else None

    by_list = {lname: _mean([li.match_score for li in all_list_items if li.list_name == lname]) for lname in LIST_NAMES}

    by_difficulty: dict[str, dict[str, Any]] = {}
    for diff in ("easy", "medium", "hard"):
        subset = [r for r in results if r.difficulty == diff]
        if subset:
            by_difficulty[diff] = {
                "count": len(subset),
                "overall_score": _mean([r.overall_score for r in subset]),
            }

    return {
        "products_total": len(results),
        "products_succeeded": len(successful),
        "products_failed": len(failed),
        "macro_overall_score": _mean([r.overall_score for r in results]),
        "scalar_accuracy": _mean([s.score for s in all_scalars]),
        "scalar_count": len(all_scalars),
        "null_accuracy": _mean([s.score for s in all_nulls]),
        "null_count": len(all_nulls),
        "list_recall": _mean([li.match_score for li in all_list_items]),
        "list_item_count": len(all_list_items),
        "list_recall_by_type": by_list,
        "list_field_accuracy": _mean(all_attr_scores),
        "list_field_count": len(all_attr_scores),
        "trap_pass_rate": _mean([0.0 if t.triggered else 1.0 for t in all_traps]),
        "trap_count": len(all_traps),
        "traps_triggered": sum(1 for t in all_traps if t.triggered),
        "by_difficulty": by_difficulty,
    }
