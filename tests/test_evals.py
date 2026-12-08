"""Offline unit tests for golden dataset loading, scoring, CLI runner, and Opik wrapper."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from insurance_product_data_sp.schemas.insurance_product import (
    ContractTerms,
    Coverage,
    CoverageCategory,
    Exclusion,
    GeographicCoverage,
    LimitOrRestriction,
    PolicyholderObligations,
    ProductAnalysis,
    ProductSummary,
)
from scripts.clients.llm import RoutedAnalysis
from scripts.evals import opik_eval
from scripts.evals import run as eval_run
from scripts.evals.dataset import GoldEvalCase, load_gold_cases, load_saved_analysis
from scripts.evals.gold import GoldProduct, markdown_sha256
from scripts.evals.scoring import (
    HeuristicJudge,
    ListMatchVerdict,
    ProductSemanticJudgment,
    ScalarVerdict,
    TrapVerdict,
    resolve_scalar_path,
    score_product,
    summarize_results,
)

DOC_TEXT = "# Seguro de Hogar\n\nIncendio hasta 100.000€.\nNo se cubren daños por guerra.\nCarencia de 30 días.\n"
DOC_SHA = markdown_sha256(DOC_TEXT)


def _ev(quote: str) -> dict:
    return {"doc_sha256": DOC_SHA, "quote": quote, "start": None, "end": None}


def _sample_gold(**overrides) -> GoldProduct:
    data = {
        "product_id": "urn:X0001-01",
        "company_key": "X0001",
        "product_name": "seguro_hogar",
        "documents": [{"filename": "hogar.pdf", "doc_sha256": DOC_SHA, "doc_type": "ipid"}],
        "scalars": {
            "product_summary.product_type": {"value": "Seguro de Hogar", "evidence": [_ev("Seguro de Hogar")]},
            "product_summary.administrative_code": {"value": None},
            "contract_terms.renewal_type": {"value": "automatic", "evidence": [_ev("Seguro de Hogar")]},
            "obligations.claim_notification_deadline_days": {"value": 7, "evidence": [_ev("Seguro de Hogar")]},
            "pricing.base_premium": {"value": None},
            "geographic_coverage.primary_territory": {
                "value": "España",
                "evidence": [_ev("Seguro de Hogar")],
            },
        },
        "lists": {
            "coverages": [
                {
                    "value": {
                        "name": "Incendio",
                        "category": "basic",
                        "capital_or_limit": "100.000€",
                        "waiting_period_days": 30,
                    },
                    "evidence": [_ev("Incendio hasta 100.000€.")],
                }
            ],
            "exclusions": [
                {"value": {"description": "Daños por guerra"}, "evidence": [_ev("No se cubren daños por guerra.")]}
            ],
            "limits_and_restrictions": [
                {
                    "value": {
                        "coverage_name": "Incendio",
                        "limit_type": "maximum_amount",
                        "limit_value": "100.000€",
                    },
                    "evidence": [_ev("Incendio hasta 100.000€.")],
                }
            ],
        },
        "must_not_include": {
            "coverages": ["Cobertura de terremoto"],
        },
        "difficulty": "medium",
        "tags": ["hogar"],
    }
    data.update(overrides)
    return GoldProduct.model_validate(data)


def _sample_analysis(**overrides) -> ProductAnalysis:
    base = ProductAnalysis(
        product_summary=ProductSummary(
            product_type="Seguro de Hogar",
            description_es="Seguro multirriesgo de hogar.",
            insurance_company="Aseguradora Demo",
            administrative_code=None,
        ),
        coverages=[
            Coverage(
                name="Incendio y explosión",
                category=CoverageCategory.BASIC,
                description="Cubre daños por incendio",
                capital_or_limit="100.000 €",
                waiting_period_days=30,
            ),
            Coverage(
                name="Asistencia 24h",
                category=CoverageCategory.INCLUDED_SERVICE,
                description="Servicio de asistencia urgente en el hogar",
            ),
        ],
        exclusions=[
            Exclusion(description="Quedan excluidos los daños ocasionados por guerra o conflicto armado"),
        ],
        limits_and_restrictions=[
            LimitOrRestriction(
                coverage_name="Incendio",
                limit_type="maximum_amount",
                limit_value="100.000 €",
            ),
        ],
        obligations=PolicyholderObligations(claim_notification_deadline_days=7),
        contract_terms=ContractTerms(duration="Anual", renewal_type="automatic"),
        pricing=None,
        geographic_coverage=GeographicCoverage(primary_territory="España"),
        source_documents=[],
    )
    return base.model_copy(update=overrides)


def test_resolve_scalar_path_handles_none_parent_and_unknown_path():
    analysis = _sample_analysis()
    assert resolve_scalar_path(analysis, "pricing.base_premium") is None
    assert resolve_scalar_path(analysis, "obligations.claim_notification_deadline_days") == 7
    with pytest.raises(KeyError, match="Unknown ProductAnalysis path"):
        resolve_scalar_path(analysis, "pricing.does_not_exist")


def test_score_product_heuristic_passes_good_extraction_with_extra_valid_coverages():
    gold = _sample_gold()
    analysis = _sample_analysis()

    res = score_product(gold, analysis, judge=HeuristicJudge())
    assert res.scalar_accuracy == 1.0
    assert res.null_accuracy == 1.0
    assert res.list_recall == 1.0
    assert res.list_field_accuracy == 1.0
    assert res.trap_pass_rate == 1.0
    assert res.overall_score == 1.0


def test_score_product_detects_hallucinated_null_and_triggered_trap():
    gold = _sample_gold()
    bad_summary = _sample_analysis().product_summary.model_copy(update={"administrative_code": "00"})
    analysis = _sample_analysis(
        product_summary=bad_summary,
        coverages=[
            Coverage(
                name="Cobertura de terremoto",
                category=CoverageCategory.BASIC,
                description="Daños por terremoto",
            )
        ],
    )

    res = score_product(gold, analysis, judge=HeuristicJudge())
    assert res.null_accuracy == 0.5  # administrative_code hallucinated, pricing.base_premium ok
    assert res.trap_pass_rate == 0.0
    assert res.recall_for_list("coverages") == 0.0
    assert res.overall_score < 1.0


def test_score_product_with_custom_judge_falls_back_for_omitted_attributes():
    class PartialJudge:
        name = "partial-stub"

        def judge_product(self, gold, analysis, semantic_scalars):
            return ProductSemanticJudgment(
                scalars=[ScalarVerdict(path=p, score=1.0, reason="ok") for p in semantic_scalars],
                list_matches=[
                    ListMatchVerdict(
                        list_name="coverages",
                        gold_index=0,
                        matched_pred_index=0,
                        match_score=1.0,
                        attribute_scores={},  # intentionally omitted: deterministic fallback must score
                    ),
                    ListMatchVerdict(list_name="exclusions", gold_index=0, matched_pred_index=0, match_score=1.0),
                    ListMatchVerdict(
                        list_name="limits_and_restrictions", gold_index=0, matched_pred_index=0, match_score=1.0
                    ),
                ],
                traps=[TrapVerdict(list_name="coverages", trap_index=0, triggered=False)],
            )

    res = score_product(_sample_gold(), _sample_analysis(), judge=PartialJudge())
    assert res.judge_name == "partial-stub"
    assert res.list_field_accuracy == 1.0
    assert res.overall_score == 1.0


def test_repo_gold_cases_load_and_saved_analyses_exist():
    cases = load_gold_cases()
    assert len(cases) == 13
    for case in cases:
        assert all(p.exists() for p in case.markdown_paths)
        assert case.analysis_path is not None and case.analysis_path.exists()
        loaded = load_saved_analysis(case.analysis_path)
        assert isinstance(loaded.analysis, ProductAnalysis)

    hard = load_gold_cases(difficulties=["hard"])
    assert len(hard) >= 1 and all(c.gold.difficulty == "hard" for c in hard)

    one = load_gold_cases(products=["urn:C0468-12"])
    assert len(one) == 1 and one[0].gold.product_name == "decesos_senior"


def test_run_cli_saved_and_live_modes(tmp_path: Path, monkeypatch):
    gold_dir = tmp_path / "gold"
    md_dir = gold_dir / "markdown"
    md_dir.mkdir(parents=True)
    (md_dir / f"{DOC_SHA}.md").write_text(DOC_TEXT, encoding="utf-8")

    gold_obj = _sample_gold()
    gold_path = gold_dir / "X0001_seguro_hogar.json"
    gold_path.write_text(gold_obj.model_dump_json(indent=2), encoding="utf-8")

    analysis_path = tmp_path / "analysis.json"
    analysis_path.write_text(
        json.dumps(
            {
                "metadata": {"analysis_provenance": {"provider": "gemini", "model": "gemini-test"}},
                "analysis": _sample_analysis().model_dump(mode="json"),
            }
        ),
        encoding="utf-8",
    )

    case = GoldEvalCase(
        gold_path=gold_path,
        gold=gold_obj,
        markdown_paths=[md_dir / f"{DOC_SHA}.md"],
        document_names={str(md_dir / f"{DOC_SHA}.md"): "hogar.pdf"},
        company_name="Aseguradora Demo",
        branches=["08"],
        analysis_path=analysis_path,
    )
    monkeypatch.setattr(eval_run, "load_gold_cases", lambda **kwargs: [case])

    report_path = tmp_path / "report.json"
    rc = eval_run.main(["--mode", "saved", "--output", str(report_path), "--fail-under", "0.9"])
    assert rc == 0
    saved_report = json.loads(report_path.read_text(encoding="utf-8"))
    assert saved_report["summary"]["macro_overall_score"] == 1.0

    # Test --fail-under failure when threshold exceeds 1.0
    assert eval_run.main(["--mode", "saved", "--fail-under", "1.01"]) == 1

    # Test --mode live with stubbed router and --save-live-dir
    class FakeRouter:
        def analyze_with_provenance(self, markdown_paths, product_context=None, document_names=None):
            return RoutedAnalysis(analysis=_sample_analysis(), provider="gemini", model="fake-gemini")

    monkeypatch.setattr(eval_run, "build_router", lambda mode: FakeRouter())
    live_dir = tmp_path / "live_out"
    rc_live = eval_run.main(["--mode", "live", "--save-live-dir", str(live_dir), "-v"])
    assert rc_live == 0
    assert (live_dir / "X0001_seguro_hogar.json").exists()


def test_opik_dataset_items_omit_raw_markdown(tmp_path: Path):
    gold_obj = _sample_gold()
    md_path = tmp_path / f"{DOC_SHA}.md"
    md_path.write_text(DOC_TEXT, encoding="utf-8")
    case = GoldEvalCase(
        gold_path=tmp_path / "X0001_seguro_hogar.json",
        gold=gold_obj,
        markdown_paths=[md_path],
        document_names={str(md_path): "hogar.pdf"},
        company_name="Aseguradora Demo",
        branches=["08"],
        analysis_path=None,
    )

    items = opik_eval.build_dataset_items([case])
    assert len(items) == 1
    assert items[0]["document_hashes"] == [DOC_SHA]
    assert "Incendio hasta" not in json.dumps(items[0])


def test_opik_run_experiment_mocked(tmp_path: Path, monkeypatch):
    pytest.importorskip("opik")
    import opik.evaluation as opik_evaluation

    gold_obj = _sample_gold()
    md_path = tmp_path / f"{DOC_SHA}.md"
    md_path.write_text(DOC_TEXT, encoding="utf-8")
    case = GoldEvalCase(
        gold_path=tmp_path / "X0001_seguro_hogar.json",
        gold=gold_obj,
        markdown_paths=[md_path],
        document_names={str(md_path): "hogar.pdf"},
        company_name="Aseguradora Demo",
        branches=["08"],
        analysis_path=None,
    )

    # Exercise run_opik_experiment with an in-memory fake Opik client + mocked evaluate
    inserted: list[dict] = []

    class FakeDataset:
        def clear(self):
            inserted.clear()

        def insert(self, new_items):
            for idx, item in enumerate(new_items):
                inserted.append({"id": f"id-{idx}", **item})

        def get_items(self):
            return list(inserted)

    class FakeOpikClient:
        def get_or_create_dataset(self, name, description=None, project_name=None):
            return FakeDataset()

    def fake_evaluate(dataset, task, scoring_metrics, **kwargs):
        out = task(dataset.get_items()[0])
        scores = scoring_metrics[0].score(output=out)
        assert any(s.name == "overall_score" and s.value == 1.0 for s in scores)
        return SimpleNamespace(experiment_id="exp-1")

    monkeypatch.setattr(opik_evaluation, "evaluate", fake_evaluate)

    results, eval_res = opik_eval.run_opik_experiment(
        [case],
        lambda c: score_product(c.gold, _sample_analysis()),
        client=FakeOpikClient(),
    )
    assert eval_res.experiment_id == "exp-1"
    assert len(results) == 1 and results[0].overall_score == 1.0
    assert summarize_results(results)["macro_overall_score"] == 1.0
