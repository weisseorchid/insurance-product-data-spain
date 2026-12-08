"""CLI runner for golden extraction evals (saved analyses or live LLM extraction).

Examples:
    uv run python -m scripts.evals.run
    uv run python -m scripts.evals.run -v --difficulty hard
    uv run python -m scripts.evals.run --judge llm --judge-provider gemini
    uv run python -m scripts.evals.run --mode live --provider auto --product urn:C0468-12
    uv run python -m scripts.evals.run --opik --experiment-name baseline-saved
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from insurance_product_data_sp.schemas.insurance_product import ProductAnalysis
from scripts.clients.llm import PROVIDER_CHOICES, AnalysisRouter, build_router
from scripts.evals.dataset import GoldEvalCase, load_gold_cases, load_saved_analysis
from scripts.evals.opik_eval import DEFAULT_DATASET_NAME, run_opik_experiment
from scripts.evals.scoring import (
    HeuristicJudge,
    LLMJudge,
    ProductEvalResult,
    SemanticJudge,
    score_product,
    summarize_results,
)
from scripts.utils.prompt_hash import compute_prompt_hash
from scripts.utils.run_log import get_git_commit


def _build_judge(judge_mode: str, judge_provider: str, judge_model: str | None) -> SemanticJudge:
    if judge_mode == "heuristic":
        return HeuristicJudge()
    if judge_mode == "llm":
        return LLMJudge(provider=judge_provider, model=judge_model)  # type: ignore[arg-type]
    raise ValueError(f"Unsupported judge mode: {judge_mode!r}")


def _evaluate_saved_case(case: GoldEvalCase, judge: SemanticJudge) -> ProductEvalResult:
    if case.analysis_path is None or not case.analysis_path.exists():
        return ProductEvalResult(
            product_id=case.gold.product_id,
            company_key=case.gold.company_key,
            product_name=case.gold.product_name,
            difficulty=case.gold.difficulty,
            tags=list(case.gold.tags),
            judge_name=judge.name,
            error=f"No saved analysis found for {case.gold.product_id}",
        )
    loaded = load_saved_analysis(case.analysis_path)
    return score_product(
        case.gold,
        loaded.analysis,
        judge=judge,
        provider=loaded.provider,
        model=loaded.model,
        prompt_hash=loaded.prompt_hash,
    )


def _evaluate_live_case(
    case: GoldEvalCase,
    router: AnalysisRouter,
    judge: SemanticJudge,
    *,
    prompt_hash: str,
    save_live_dir: Path | None = None,
) -> ProductEvalResult:
    try:
        routed = router.analyze_with_provenance(
            [str(p) for p in case.markdown_paths],
            product_context=case.product_context,
            document_names=case.document_names,
        )
    except Exception as exc:
        return ProductEvalResult(
            product_id=case.gold.product_id,
            company_key=case.gold.company_key,
            product_name=case.gold.product_name,
            difficulty=case.gold.difficulty,
            tags=list(case.gold.tags),
            judge_name=judge.name,
            prompt_hash=prompt_hash,
            error=f"{type(exc).__name__}: {exc}",
        )

    if save_live_dir is not None:
        save_live_dir.mkdir(parents=True, exist_ok=True)
        out_path = save_live_dir / f"{case.gold.company_key}_{case.gold.product_name}.json"
        payload = {
            "product_id": case.gold.product_id,
            "company_key": case.gold.company_key,
            "product_name": case.gold.product_name,
            "metadata": {
                "analyzed_at": datetime.now(timezone.utc).isoformat(),
                "analysis_provenance": {
                    "provider": routed.provider,
                    "model": routed.model,
                    "prompt_hash": prompt_hash,
                },
            },
            "analysis": routed.analysis.model_dump(mode="json"),
        }
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return score_product(
        case.gold,
        routed.analysis,
        judge=judge,
        provider=routed.provider,
        model=routed.model,
        prompt_hash=prompt_hash,
    )


def _fmt_pct(value: float | None) -> str:
    return f"{value * 100:5.1f}%" if value is not None else "  n/a "


def _print_report(results: list[ProductEvalResult], summary: dict[str, Any], *, verbose: bool) -> None:
    print("\n=== Extraction Eval Results ===")
    header = f"{'Product':44} {'Diff':6} {'Overall':7} {'Scalar':7} {'Null':7} {'ListRec':7} {'ListFld':7} {'Traps':7}"
    print(header)
    print("-" * len(header))
    for r in results:
        label = f"{r.company_key}_{r.product_name}"[:44]
        if r.error:
            print(f"{label:44} {r.difficulty:6} ERROR: {r.error}")
            continue
        print(
            f"{label:44} {r.difficulty:6} "
            f"{_fmt_pct(r.overall_score):>7} "
            f"{_fmt_pct(r.scalar_accuracy):>7} "
            f"{_fmt_pct(r.null_accuracy):>7} "
            f"{_fmt_pct(r.list_recall):>7} "
            f"{_fmt_pct(r.list_field_accuracy):>7} "
            f"{_fmt_pct(r.trap_pass_rate):>7}"
        )
        if verbose:
            for s in r.scalar_results:
                if s.score < 1.0:
                    print(f"    [scalar {s.score:.1f}] {s.path}: {s.reason}")
            for li in r.list_results:
                if li.match_score < 1.0:
                    name = li.expected.get("name") or li.expected.get("description") or li.expected.get("coverage_name")
                    print(f"    [missing {li.list_name}] {name!r} ({li.reason})")
                else:
                    bad_attrs = {k: v for k, v in li.attribute_scores.items() if v < 1.0}
                    if bad_attrs:
                        name = (
                            li.expected.get("name")
                            or li.expected.get("coverage_name")
                            or li.expected.get("description")
                            or li.list_name
                        )
                        print(f"    [attrs {li.list_name}] {name!r}: {bad_attrs} (pred={li.matched_pred_summary})")
            for tr in r.trap_results:
                if tr.triggered:
                    print(f"    [TRAP {tr.list_name}] {tr.description!r} matched {tr.matched_pred_summary!r}")

    print("-" * len(header))
    print(
        f"Summary ({summary['products_succeeded']}/{summary['products_total']} ok): "
        f"macro_overall={_fmt_pct(summary['macro_overall_score']).strip()} | "
        f"scalar={_fmt_pct(summary['scalar_accuracy']).strip()} ({summary['scalar_count']}) | "
        f"null={_fmt_pct(summary['null_accuracy']).strip()} ({summary['null_count']}) | "
        f"list_recall={_fmt_pct(summary['list_recall']).strip()} ({summary['list_item_count']}) | "
        f"list_fields={_fmt_pct(summary['list_field_accuracy']).strip()} ({summary['list_field_count']}) | "
        f"traps={_fmt_pct(summary['trap_pass_rate']).strip()} ({summary['traps_triggered']}/{summary['trap_count']} triggered)"
    )


def _serialize_report(
    results: list[ProductEvalResult], summary: dict[str, Any], *, mode: str, judge: str
) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "git_commit": get_git_commit(),
        "mode": mode,
        "judge": judge,
        "summary": summary,
        "products": [
            {
                **asdict(r),
                "metrics": r.metrics_dict(),
            }
            for r in results
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run extraction evals against the golden dataset (data/gold/).")
    parser.add_argument(
        "--mode", choices=("saved", "live"), default="saved", help="Score saved analyses or run live LLM extraction"
    )
    parser.add_argument(
        "--provider", choices=PROVIDER_CHOICES, default="auto", help="LLM provider chain in --mode live"
    )
    parser.add_argument("--judge", choices=("heuristic", "llm"), default="heuristic", help="Semantic grading strategy")
    parser.add_argument(
        "--judge-provider", choices=("gemini", "mistral"), default="gemini", help="Provider for --judge llm"
    )
    parser.add_argument("--judge-model", default=None, help="Optional model override for --judge llm")
    parser.add_argument(
        "--product", action="append", dest="products", help="Filter by product_id, product_name, or file stem"
    )
    parser.add_argument(
        "--company-key", action="append", dest="company_keys", help="Filter by DGSFP company key (e.g. C0058)"
    )
    parser.add_argument("--difficulty", action="append", choices=("easy", "medium", "hard"), dest="difficulties")
    parser.add_argument("--tag", action="append", dest="tags", help="Filter by gold tag")
    parser.add_argument(
        "--save-live-dir", type=Path, default=None, help="Save live ProductAnalysis JSON outputs to this directory"
    )
    parser.add_argument("--output", type=Path, default=None, help="Write detailed JSON eval report to this path")
    parser.add_argument("--opik", action="store_true", help="Log dataset & experiment results to Comet Opik")
    parser.add_argument("--dataset-name", default=DEFAULT_DATASET_NAME, help="Opik dataset name when --opik is used")
    parser.add_argument("--experiment-name", default=None, help="Optional Opik experiment name")
    parser.add_argument(
        "--no-sync-dataset", action="store_true", help="Do not overwrite Opik dataset before evaluating"
    )
    parser.add_argument(
        "--fail-under", type=float, default=None, help="Exit non-zero if macro_overall_score < threshold"
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="Print per-field mismatches, missing items, and triggered traps"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)

    cases = load_gold_cases(
        products=args.products,
        company_keys=args.company_keys,
        difficulties=args.difficulties,
        tags=args.tags,
    )
    if not cases:
        print("No golden dataset files matched the given filters.", file=sys.stderr)
        return 1

    judge = _build_judge(args.judge, args.judge_provider, args.judge_model)
    router: AnalysisRouter | None = None
    prompt_hash: str | None = None
    if args.mode == "live":
        router = build_router(args.provider)
        prompt_hash = compute_prompt_hash()

    def eval_case(case: GoldEvalCase) -> ProductEvalResult:
        if args.mode == "saved":
            return _evaluate_saved_case(case, judge)
        assert router is not None and prompt_hash is not None
        return _evaluate_live_case(
            case,
            router,
            judge,
            prompt_hash=prompt_hash,
            save_live_dir=args.save_live_dir,
        )

    if args.opik:
        is_filtered = bool(args.products or args.company_keys or args.difficulties or args.tags)
        exp_config = {
            "mode": args.mode,
            "judge": judge.name,
            "provider_mode": args.provider if args.mode == "live" else "saved",
            "prompt_hash": prompt_hash or compute_prompt_hash(),
            "schema_fields": list(ProductAnalysis.model_fields.keys()),
            "git_commit": get_git_commit(),
        }
        results, _ = run_opik_experiment(
            cases,
            eval_case,
            dataset_name=args.dataset_name,
            experiment_name=args.experiment_name,
            experiment_config=exp_config,
            sync_dataset=not args.no_sync_dataset,
            clear_existing=not is_filtered,
        )
    else:
        results = [eval_case(case) for case in cases]

    summary = summarize_results(results)
    _print_report(results, summary, verbose=args.verbose)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        report = _serialize_report(results, summary, mode=args.mode, judge=judge.name)
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote eval report to {args.output}")

    if summary["products_failed"] > 0:
        return 1
    if args.fail_under is not None:
        macro = summary.get("macro_overall_score")
        if macro is None or macro < args.fail_under:
            print(
                f"Eval score {macro} is below --fail-under {args.fail_under}",
                file=sys.stderr,
            )
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
