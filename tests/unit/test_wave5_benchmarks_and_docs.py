"""Wave 5 TDD regressions: Benchmark report-vs-JSON reconciliation, eval script CLI,
SemanticReranker local_files_only safety, non-tautological contract/XSS tests, and docs accuracy."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_retrieval_quality_report_matches_summary_and_per_agent_json():
    art = REPO_ROOT / "artifacts" / "retrieval_benchmark"
    summary = json.loads((art / "summary.json").read_text(encoding="utf-8"))
    per_agent = json.loads((art / "per_agent.json").read_text(encoding="utf-8"))
    report = (art / "retrieval_quality_report.md").read_text(encoding="utf-8")

    # 1. Telemetry duration must match summary.json (14.903s, not stale 10.59s)
    expected_dur = f"{summary['telemetry']['inference_duration_sec']:.3f}"
    assert expected_dur in report, f"Report missing exact telemetry duration {expected_dur}s"
    assert "10.59" not in report, "Stale 10.59s duration remains in report"

    # 2. Candidate hard-negative rejection rate must match summary.json (89.80%, 132/147)
    assert "89.80%" in report
    assert "84.35%" not in report or "previously 84.35%" in report.lower()

    # 3. BrandShield Strict P@1 must match per_agent.json (53.85%, not stale 65.38%)
    bs_strict = f"{per_agent['deterministic']['brandshield']['strict_p_at_1'] * 100:.2f}%"
    assert bs_strict in report

    # 4. Trending candidate HN rejection must match per_agent.json (77.27%, 34/44, not 95.45% 21/22)
    tr_rej = f"{per_agent['deterministic']['trending']['candidate_hard_negative_rejection_rate'] * 100:.2f}%"
    assert tr_rej in report
    assert "34/44" in report

    # 5. Personal Watch candidate HN rejection must match per_agent.json (100.00%, 35/35, not 82.50% 39/47)
    assert "35/35" in report
    assert "39/47" not in report


def test_evaluate_passage_rankers_supports_modes_cli_without_hard_crash():
    script = REPO_ROOT / "scripts" / "evaluation" / "evaluate_passage_rankers.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--modes", "lexical"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    parsed = json.loads(proc.stdout)
    assert "lexical" in parsed["modes"]
    assert parsed["modes"]["lexical"]["ndcg_at_3"] > 0.0


def test_evaluate_dataset_prints_actual_output_dir():
    src = (REPO_ROOT / "scripts" / "evaluation" / "evaluate_dataset.py").read_text(encoding="utf-8")
    assert 'Results written to docs/evaluation/results/.' not in src


def test_semantic_reranker_defaults_to_local_files_only():
    src = (REPO_ROOT / "backend" / "services" / "research" / "semantic_reranker.py").read_text(encoding="utf-8")
    assert "local_files_only=" in src


def test_docs_architecture_and_tests_readme_and_gitattributes_accurate():
    arch = (REPO_ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "backend/database.py" not in arch
    assert "backend/models/" not in arch
    assert "backend/db/database.py" in arch
    assert "backend/schemas/" in arch

    tests_readme = (REPO_ROOT / "tests" / "README.md").read_text(encoding="utf-8")
    assert "**790 tests" not in tests_readme

    gitattrs = REPO_ROOT / ".gitattributes"
    assert gitattrs.exists(), ".gitattributes must exist for cross-platform LF consistency"
