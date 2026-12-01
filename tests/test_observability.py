"""Opik tracing helpers: opt-in, no-op by default, never breaks the pipeline (offline, no network)."""

import hashlib
import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from scripts import observability as obs
from scripts.clients.gemini import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE, GeminiClient, build_user_prompt
from scripts.clients.mistral import MistralClient
from scripts.utils.prompt_hash import compute_prompt_hash

ANALYSIS_JSON = {
    "product_summary": {"product_type": "Hogar", "description_es": "x", "insurance_company": "Foo"},
    "obligations": {},
    "contract_terms": {"duration": "Anual", "renewal_type": "automatic"},
    "geographic_coverage": {"primary_territory": "Spain"},
}


@pytest.fixture(autouse=True)
def _clean_opik_env(monkeypatch):
    for name in ("OPIK_API_KEY", "OPIK_URL_OVERRIDE", "OPIK_PROJECT_NAME"):
        monkeypatch.delenv(name, raising=False)


def md_file(tmp_path, name="doc.md"):
    path = tmp_path / name
    path.write_text("# Doc\n\n" + "texto " * 50, encoding="utf-8")
    return str(path)


# --- opt-in / no-op -------------------------------------------------------------------------


def test_disabled_by_default():
    assert obs.is_enabled() is False
    with obs.trace("t", input={"a": 1}, metadata={"b": 2}) as t, obs.span("s", type="llm", model="m") as s:
        t.update(output={"x": 1})
        s.update(usage={"total_tokens": 1})
        assert t.enabled is False and s.enabled is False


def test_track_disable_wins_over_api_key(monkeypatch):
    monkeypatch.setenv("OPIK_API_KEY", "not-a-real-key")
    monkeypatch.setenv("OPIK_TRACK_DISABLE", "true")
    assert obs.is_enabled() is False


def test_enabled_with_api_key_or_url(monkeypatch):
    pytest.importorskip("opik")
    monkeypatch.delenv("OPIK_TRACK_DISABLE", raising=False)
    monkeypatch.setenv("OPIK_API_KEY", "not-a-real-key")
    assert obs.is_enabled() is True
    monkeypatch.delenv("OPIK_API_KEY")
    monkeypatch.setenv("OPIK_URL_OVERRIDE", "http://127.0.0.1:9/api")
    assert obs.is_enabled() is True


def test_noop_when_opik_is_not_installed(monkeypatch):
    monkeypatch.delenv("OPIK_TRACK_DISABLE", raising=False)
    monkeypatch.setenv("OPIK_API_KEY", "not-a-real-key")
    monkeypatch.setitem(sys.modules, "opik", None)  # `import opik` now raises ImportError
    assert obs.is_enabled() is False
    assert obs.setup_tracing() is False
    obs.flush()  # must not raise
    with obs.trace("t") as t, obs.span("s") as s:
        assert not t.enabled and not s.enabled


def test_setup_sets_default_project_name(monkeypatch):
    pytest.importorskip("opik")
    monkeypatch.delenv("OPIK_TRACK_DISABLE", raising=False)
    monkeypatch.setenv("OPIK_URL_OVERRIDE", "http://127.0.0.1:9/api")
    with patch("scripts.observability.tracing.atexit.register"):
        assert obs.setup_tracing() is True
    import os

    assert os.environ["OPIK_PROJECT_NAME"] == obs.DEFAULT_PROJECT_NAME == "insurance-product-data-spain"


def test_make_run_id():
    started = datetime(2026, 12, 2, 0, 11, 5, tzinfo=timezone.utc)
    assert obs.make_run_id("C0737", started) == "C0737-20261202T001105"


def test_usage_extractors_ignore_non_integers():
    gemini = SimpleNamespace(
        usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=4, total_token_count=14)
    )
    assert obs.usage_from_gemini(gemini) == {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}
    assert obs.usage_from_gemini(MagicMock()) is None
    assert obs.usage_from_gemini(SimpleNamespace()) is None
    mistral = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3, total_tokens=10))
    assert obs.usage_from_mistral(mistral) == {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
    assert obs.usage_from_mistral(SimpleNamespace(choices=[])) is None


# --- tracing enabled (recorded locally) ----------------------------------------------------------


def test_trace_and_span_are_recorded_and_errors_propagate(local_tracing):
    with obs.trace("analyze_product", input={"product_id": "p"}, metadata={"run_id": "r1"}) as t:
        with obs.span("route", metadata={"mode": "auto"}):
            pass
        t.update(output={"success": True}, metadata={"provider": "gemini"})
    with pytest.raises(RuntimeError), obs.trace("boom"), obs.span("inner"):
        raise RuntimeError("fail")

    trees = {tree.name: tree for tree in local_tracing.trace_trees}
    ok = trees["analyze_product"]
    assert ok.metadata == {"run_id": "r1", "provider": "gemini"}  # creation + later metadata both kept
    assert ok.output == {"success": True}
    assert [s.name for s in ok.spans] == ["route"]
    assert ok.spans[0].metadata == {"mode": "auto"}
    assert [s.name for s in trees["boom"].spans] == ["inner"]


def test_tracing_failures_never_break_the_caller(local_tracing, monkeypatch):
    import opik

    monkeypatch.setattr(opik, "start_as_current_span", MagicMock(side_effect=RuntimeError("sdk down")))
    with obs.span("route") as s:
        assert s.enabled is False
        value = 42
    assert value == 42


# --- clients emit llm_attempt / validate spans -----------------------------------------------------


def test_gemini_attempts_are_traced_with_usage_and_no_document_text(local_tracing, tmp_path):
    with patch("scripts.clients.gemini.genai.Client"):
        client = GeminiClient(max_retries=2)
    bad = MagicMock(text='{"invalid": "data"}', usage_metadata=None)
    good = MagicMock(
        text=json.dumps(ANALYSIS_JSON),
        usage_metadata=SimpleNamespace(prompt_token_count=100, candidates_token_count=20, total_token_count=120),
    )
    client.client.models.generate_content.side_effect = [bad, good]  # type: ignore[attr-defined]

    with obs.trace("analyze_product"), patch("scripts.clients.gemini.time.sleep"):
        client.analyze_product_documents([md_file(tmp_path)], {"product_name": "hogar"})

    (tree,) = local_tracing.trace_trees
    names = [s.name for s in tree.spans]
    assert names == ["llm_attempt", "validate", "llm_attempt", "validate"]
    attempts = [s for s in tree.spans if s.name == "llm_attempt"]
    assert [a.metadata["attempt"] for a in attempts] == [1, 2]
    assert attempts[1].type == "llm" and attempts[1].provider == "google_ai" and attempts[1].model == client.model
    assert attempts[1].usage["total_tokens"] == 120
    assert "texto texto" not in json.dumps([a.input for a in attempts])  # sizes only, never the markdown
    assert attempts[0].input["prompt_chars"] > 0
    assert tree.spans[1].error_info is not None  # the invalid output is flagged on the validate span


def test_mistral_attempt_is_traced_manually(local_tracing, tmp_path):
    client = MistralClient(api_key="test-key-not-real")
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(ANALYSIS_JSON)))],
        usage=SimpleNamespace(prompt_tokens=50, completion_tokens=10, total_tokens=60),
    )
    client.client = SimpleNamespace(chat=SimpleNamespace(complete=MagicMock(return_value=response)))

    with obs.trace("analyze_product"):
        client.analyze_product_documents([md_file(tmp_path)], {"product_name": "hogar"})

    (tree,) = local_tracing.trace_trees
    assert [s.name for s in tree.spans] == ["llm_attempt", "validate"]
    attempt = tree.spans[0]
    assert attempt.provider == "mistral" and attempt.usage["prompt_tokens"] == 50


# --- prompt hash -----------------------------------------------------------------------------------


def test_prompt_hash_is_stable_sha256_and_tracks_prompt_changes(monkeypatch):
    first = compute_prompt_hash()
    assert first == compute_prompt_hash()
    assert len(first) == 64 and int(first, 16) >= 0

    compute_prompt_hash.cache_clear()
    monkeypatch.setattr("scripts.clients.gemini.SYSTEM_PROMPT", SYSTEM_PROMPT + "\n11. New rule.")
    try:
        assert compute_prompt_hash() != first
    finally:
        monkeypatch.undo()
        compute_prompt_hash.cache_clear()
    assert compute_prompt_hash() == first


def test_user_prompt_rendering_is_unchanged(tmp_path):
    """Moving the prompt into USER_PROMPT_TEMPLATE must not alter what is sent to the models."""
    path = md_file(tmp_path)
    body = (tmp_path / "doc.md").read_text(encoding="utf-8")
    context = {"product_name": "hogar", "branches": ["09"], "company": "Foo"}
    expected_context = (
        "\nProduct context:\n- Product name: hogar\n- Product branches (DGSFP codes): 09\n- Company: Foo\n"
    )
    docs = f"### Document: Doc.pdf\n\n{body}"
    expected = (
        "Analyze the following insurance policy documents and extract comprehensive information about the insurance product.\n"
        "Multiple documents are provided - combine information from all of them to create a complete analysis.\n"
        f"{expected_context}\nThe following documents are provided:\n\n{docs}\n\n---\n\n"
        "Extract and combine information from ALL documents into a single comprehensive analysis.\n"
        "For each source document, classify its type and include it in the source_documents list.\n"
        "Aggregate coverages, exclusions, and limits from all documents, avoiding duplicates."
    )
    assert build_user_prompt([path], context, {path: "Doc.pdf"}) == expected
    assert USER_PROMPT_TEMPLATE.count("{") == 2 and "{context}" in USER_PROMPT_TEMPLATE

    no_context = build_user_prompt([path], None, {path: "Doc.pdf"})
    assert "Product context" not in no_context
    assert hashlib.sha256(no_context.encode()).hexdigest()  # renders without error
