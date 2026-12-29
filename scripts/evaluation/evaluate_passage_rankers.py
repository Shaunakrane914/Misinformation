"""Compare claim context rankers on frozen retrieval benchmarks (v1 legacy & v2 54-entity).

Supports lexical (BM25), dense (all-MiniLM-L6-v2 cosine), hybrid (BM25 + dense RRF),
and cascade (dense + cross-encoder), reporting nDCG@3, MRR, Recall@3, mean latency ms/query,
and 95% deterministic bootstrap confidence intervals (B=1000, seed=42).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import random
from statistics import fmean
import sys
from time import perf_counter
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.services.research.passage_retrieval import (
    _load_cross_encoder,
    _load_encoder,
    rank_passage_texts,
)
from backend.services.research.retrieval_metrics import (
    compute_ndcg_at_k,
    compute_recall_at_k,
    compute_reciprocal_rank,
)


def _read_rows(bench_dir: Path, name: str) -> List[Dict[str, Any]]:
    fixture = bench_dir / f"{name}.jsonl"
    return [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines() if line.strip()]


def _bootstrap_ci(values: List[float], *, n_boot: int = 1000, seed: int = 42) -> List[float]:
    if not values:
        return [0.0, 0.0]
    if len(values) == 1:
        v = round(values[0], 4)
        return [v, v]
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(n_boot):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(fmean(sample))
    means.sort()
    lo = means[int(0.025 * (n_boot - 1))]
    hi = means[int(0.975 * (n_boot - 1))]
    return [round(lo, 4), round(hi, 4)]


def evaluate_benchmark(bench_name: str, split: str, requested_modes: List[str]) -> Dict[str, Any]:
    bench_dir = (
        REPO_ROOT / "tests" / "retrieval_benchmark_v2"
        if bench_name == "v2"
        else REPO_ROOT / "tests" / "retrieval_benchmark"
    )
    expected_methods = {
        "lexical": "bm25",
        "dense": "dense",
        "hybrid": "bm25_dense_rrf",
        "cascade": "dense_cross_encoder",
    }
    invalid = [m for m in requested_modes if m not in expected_methods]
    if invalid:
        raise SystemExit(f"Unsupported mode(s): {', '.join(invalid)}")

    needs_neural = any(m in {"dense", "hybrid", "cascade"} for m in requested_modes)
    if needs_neural:
        try:
            import torch
            torch.set_num_threads(2)
        except Exception:
            pass

    encoder_ready = _load_encoder() is not None if needs_neural else False
    cross_ready = _load_cross_encoder() is not None if "cascade" in requested_modes else False

    labels = {row["candidate_id"]: row["gold_grade"] for row in _read_rows(bench_dir, "labels")}
    candidates = defaultdict(list)
    for row in _read_rows(bench_dir, "candidates"):
        candidates[row["scenario_id"]].append(row)

    all_scenarios = _read_rows(bench_dir, "scenarios")
    scenarios = all_scenarios if split == "all" else [row for row in all_scenarios if row["split"] == split]
    if not scenarios:
        raise SystemExit(f"No {split} cases found in {bench_dir}.")

    result: Dict[str, Any] = {
        "benchmark": bench_name,
        "fixture_dir": str(bench_dir.relative_to(REPO_ROOT)).replace("\\", "/"),
        "fixture_split": split,
        "scenarios": len(scenarios),
        "threads": 2,
        "bootstrap_resamples": 1000,
        "modes": {},
    }
    if bench_name == "v2":
        manifest_path = bench_dir / "manifest.json"
        if manifest_path.exists():
            result["manifest_summary"] = json.loads(manifest_path.read_text(encoding="utf-8"))

    for mode in requested_modes:
        if mode in {"dense", "hybrid"} and not encoder_ready:
            result["modes"][mode] = {"status": "UNAVAILABLE_LOCAL_CACHE", "reason": "Local dense encoder not cached"}
            continue
        if mode == "cascade" and not (encoder_ready and cross_ready):
            result["modes"][mode] = {"status": "UNAVAILABLE_LOCAL_CACHE", "reason": "Local dense/cross-encoder not cached"}
            continue

        expected = expected_methods[mode]
        metrics = defaultdict(list)
        for scenario in scenarios:
            rows = candidates[scenario["scenario_id"]]
            texts = [
                row["text"] if "text" in row else f'{row["title"]}. {row["snippet"]}'
                for row in rows
            ]
            grades = [labels[row["candidate_id"]] for row in rows]
            started = perf_counter()
            order, trace = rank_passage_texts(scenario["query"], texts, mode)
            metrics["mean_ms"].append((perf_counter() - started) * 1000.0)
            if trace.get("method") != expected:
                raise RuntimeError(f"{mode} did not complete as configured: {trace}")
            full_order = list(order) + [i for i in range(len(rows)) if i not in order]
            ranked = [grades[i] for i in full_order]
            metrics["ndcg_at_3"].append(compute_ndcg_at_k(ranked, grades, 3))
            relevant = sum(grade >= 2 for grade in grades)
            if relevant:
                metrics["mrr_answerable"].append(compute_reciprocal_rank(ranked))
                metrics["recall_at_3_answerable"].append(compute_recall_at_k(ranked, relevant, 3))

        mode_summary: Dict[str, Any] = {}
        for name, values in metrics.items():
            mode_summary[name] = round(fmean(values), 4)
            if name != "mean_ms":
                mode_summary[f"{name}_ci95"] = _bootstrap_ci(values, n_boot=1000, seed=42)
        result["modes"][mode] = mode_summary
    return result


def render_markdown(report: Dict[str, Any]) -> str:
    lines = [
        "# Passage Retrieval Benchmark Evaluation Report",
        "",
        "Offline evaluation comparing BM25 (`lexical`), dense cosine (`all-MiniLM-L6-v2`), and Hybrid RRF (`bm25_dense_rrf`) with 95% deterministic bootstrap confidence intervals (`B=1000`, `seed=42`).",
        "",
    ]
    for section_key, section in report.get("evaluations", {}).items():
        lines.append(f"## {section_key} (`n={section['scenarios']}`, split=`{section['fixture_split']}`)")
        lines.append("")
        lines.append("| Mode | nDCG@3 (95% CI) | MRR (95% CI) | Recall@3 (95% CI) | Latency (ms/query) |")
        lines.append("| :--- | :---: | :---: | :---: | :---: |")
        for mode, stats in section["modes"].items():
            if stats.get("status") == "UNAVAILABLE_LOCAL_CACHE":
                lines.append(f"| `{mode}` | unavailable | unavailable | unavailable | - |")
                continue
            ndcg = f"{stats['ndcg_at_3']:.4f} [{stats['ndcg_at_3_ci95'][0]:.4f}, {stats['ndcg_at_3_ci95'][1]:.4f}]"
            mrr = f"{stats['mrr_answerable']:.4f} [{stats['mrr_answerable_ci95'][0]:.4f}, {stats['mrr_answerable_ci95'][1]:.4f}]"
            rec = f"{stats['recall_at_3_answerable']:.4f} [{stats['recall_at_3_answerable_ci95'][0]:.4f}, {stats['recall_at_3_answerable_ci95'][1]:.4f}]"
            ms = f"{stats['mean_ms']:.2f}"
            lines.append(f"| `{mode}` | {ndcg} | {mrr} | {rec} | {ms} |")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate passage ranker modes on frozen relevance fixtures.")
    parser.add_argument(
        "--modes",
        default="lexical,dense,hybrid",
        help="Comma-separated modes to run (subset of: lexical, dense, hybrid, cascade).",
    )
    parser.add_argument(
        "--split",
        default="holdout",
        choices=["holdout", "dev", "all"],
        help="Fixture split to evaluate.",
    )
    parser.add_argument(
        "--benchmark",
        default="v1",
        choices=["v1", "v2", "both"],
        help="Benchmark suite to evaluate (v1 legacy 104-scenario, v2 diverse 54-entity, or both).",
    )
    parser.add_argument("--output-json", type=Path, default=None, help="Optional path to save JSON report.")
    parser.add_argument("--output-md", type=Path, default=None, help="Optional path to save Markdown summary.")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    requested_modes = [m.strip().lower() for m in args.modes.split(",") if m.strip()]

    if args.benchmark == "both":
        payload = {
            "modes_requested": requested_modes,
            "evaluations": {
                "v1_legacy_holdout": evaluate_benchmark("v1", "holdout", requested_modes),
                "v2_diverse_54_entity_holdout": evaluate_benchmark("v2", "holdout", requested_modes),
                "v2_diverse_54_entity_all": evaluate_benchmark("v2", "all", requested_modes),
            },
        }
    else:
        single = evaluate_benchmark(args.benchmark, args.split, requested_modes)
        payload = single

    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        md_payload = payload if "evaluations" in payload else {"evaluations": {f"{args.benchmark}_{args.split}": payload}}
        args.output_md.write_text(render_markdown(md_payload), encoding="utf-8", newline="\n")

    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
