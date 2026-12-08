"""Optional Opik Datasets & Experiments integration for golden extraction evals.

Only imported/invoked when ``--opik`` is passed to ``scripts.evals.run``.
Keeps source markdown text out of Opik (only product identifiers, document hashes,
golden metadata, and computed evaluation metrics are logged).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from scripts.evals.dataset import GoldEvalCase
from scripts.evals.scoring import ProductEvalResult
from scripts.observability.tracing import DEFAULT_PROJECT_NAME, is_enabled

DEFAULT_DATASET_NAME = "insurance-product-gold-v1"


def build_dataset_items(cases: list[GoldEvalCase]) -> list[dict[str, Any]]:
    """Serialize golden cases into Opik dataset items (without raw markdown bodies)."""
    items: list[dict[str, Any]] = []
    for case in cases:
        g = case.gold
        items.append(
            {
                "product_id": g.product_id,
                "company_key": g.company_key,
                "product_name": g.product_name,
                "difficulty": g.difficulty,
                "tags": list(g.tags),
                "gold_version": g.gold_version,
                "document_hashes": [d.doc_sha256 for d in g.documents],
                "gold_scalars": list(g.scalars.keys()),
                "gold_list_counts": {k: len(v) for k, v in g.lists.items()},
                "trap_counts": {k: len(v) for k, v in g.must_not_include.items()},
            }
        )
    return items


def sync_gold_dataset(
    cases: list[GoldEvalCase],
    *,
    dataset_name: str = DEFAULT_DATASET_NAME,
    project_name: str | None = None,
    client: Any | None = None,
    clear_existing: bool = True,
) -> Any:
    """Create or refresh an Opik Dataset from the selected golden cases."""
    import opik

    resolved_project = project_name or os.getenv("OPIK_PROJECT_NAME") or DEFAULT_PROJECT_NAME
    opik_client = client or opik.Opik(project_name=resolved_project)
    dataset = opik_client.get_or_create_dataset(
        name=dataset_name,
        description="Hand-verified golden extraction dataset for Spanish insurance products.",
        project_name=resolved_project,
    )
    if clear_existing:
        dataset.clear()
    dataset.insert(build_dataset_items(cases))
    return dataset


def run_opik_experiment(
    cases: list[GoldEvalCase],
    eval_fn: Callable[[GoldEvalCase], ProductEvalResult],
    *,
    dataset_name: str = DEFAULT_DATASET_NAME,
    experiment_name: str | None = None,
    project_name: str | None = None,
    experiment_config: dict[str, Any] | None = None,
    experiment_tags: list[str] | None = None,
    task_threads: int = 1,
    client: Any | None = None,
    sync_dataset: bool = True,
    clear_existing: bool = True,
) -> tuple[list[ProductEvalResult], Any]:
    """Run ``opik.evaluation.evaluate`` over ``cases`` using ``eval_fn``.

    Returns ``(product_results, opik_evaluation_result)``.
    """
    if not is_enabled() and client is None:
        raise RuntimeError(
            "Opik is not configured: install the 'eval' extra and set OPIK_API_KEY "
            "(or OPIK_URL_OVERRIDE) without OPIK_TRACK_DISABLE=true."
        )

    import opik
    from opik.evaluation import evaluate
    from opik.evaluation.metrics import BaseMetric, score_result

    resolved_project = project_name or os.getenv("OPIK_PROJECT_NAME") or DEFAULT_PROJECT_NAME
    opik_client = client or opik.Opik(project_name=resolved_project)
    if sync_dataset:
        dataset = sync_gold_dataset(
            cases,
            dataset_name=dataset_name,
            project_name=resolved_project,
            client=opik_client,
            clear_existing=clear_existing,
        )
    else:
        dataset = opik_client.get_or_create_dataset(name=dataset_name, project_name=resolved_project)

    by_id = {c.gold.product_id: c for c in cases}
    dataset_items = dataset.get_items()
    selected_ids = [item["id"] for item in dataset_items if item.get("product_id") in by_id and "id" in item]
    collected_results: dict[str, ProductEvalResult] = {}

    class ProductEvalMetric(BaseMetric):
        def __init__(self) -> None:
            super().__init__(name="gold_extraction", track=False)

        def score(self, output: dict[str, Any], **_: Any) -> list[score_result.ScoreResult]:
            metrics = output.get("metrics") or {}
            error = output.get("error")
            if error and not metrics:
                return [score_result.ScoreResult(name="overall_score", value=0.0, reason=str(error))]
            return [
                score_result.ScoreResult(
                    name=metric_name,
                    value=float(metric_value),
                    reason=f"judge={output.get('judge')}",
                )
                for metric_name, metric_value in metrics.items()
            ]

    def task(dataset_item: dict[str, Any]) -> dict[str, Any]:
        pid = str(dataset_item["product_id"])
        case = by_id.get(pid)
        if case is None:
            return {"product_id": pid, "error": "product_id not in selected gold subset", "metrics": {}}
        res = eval_fn(case)
        collected_results[pid] = res
        return {
            "product_id": pid,
            "company_key": res.company_key,
            "product_name": res.product_name,
            "provider": res.provider,
            "model": res.model,
            "prompt_hash": res.prompt_hash,
            "judge": res.judge_name,
            "error": res.error,
            "metrics": res.metrics_dict(),
        }

    eval_result = evaluate(
        dataset=dataset,
        task=task,
        scoring_metrics=[ProductEvalMetric()],
        experiment_name=experiment_name,
        project_name=resolved_project,
        experiment_config=experiment_config,
        experiment_tags=experiment_tags,
        dataset_item_ids=selected_ids or None,
        task_threads=task_threads,
        verbose=1,
    )
    ordered = [collected_results[c.gold.product_id] for c in cases if c.gold.product_id in collected_results]
    return ordered, eval_result
