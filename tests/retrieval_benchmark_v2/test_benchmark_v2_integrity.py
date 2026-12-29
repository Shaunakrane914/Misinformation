"""Integrity, SHA-256 manifest, and zero-overlap checks for Retrieval Benchmark v2."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

BENCH_V2_DIR = Path(__file__).resolve().parent


def _load_jsonl(name: str):
    return [
        json.loads(line)
        for line in (BENCH_V2_DIR / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_benchmark_v2_manifest_sha256_matches_files():
    manifest = json.loads((BENCH_V2_DIR / "manifest.json").read_text(encoding="utf-8"))
    for filename, expected_hash in manifest["sha256"].items():
        observed = hashlib.sha256(
            (BENCH_V2_DIR / filename).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        assert observed == expected_hash, f"SHA-256 mismatch for {filename}"


def test_benchmark_v2_has_50_plus_entities_and_zero_dev_holdout_overlap():
    scenarios = _load_jsonl("scenarios.jsonl")
    dev_entities = {s["canonical_entity"].casefold() for s in scenarios if s["split"] == "dev"}
    holdout_entities = {s["canonical_entity"].casefold() for s in scenarios if s["split"] == "holdout"}
    dev_ids = {s["entity_id"] for s in scenarios if s["split"] == "dev"}
    holdout_ids = {s["entity_id"] for s in scenarios if s["split"] == "holdout"}

    assert len(dev_entities | holdout_entities) >= 50
    assert len(dev_entities) >= 25
    assert len(holdout_entities) >= 25
    assert dev_entities.isdisjoint(holdout_entities), f"Entity overlap: {dev_entities & holdout_entities}"
    assert dev_ids.isdisjoint(holdout_ids), f"Entity ID overlap: {dev_ids & holdout_ids}"


def test_benchmark_v2_has_realistic_long_multi_chunk_documents_and_distractors():
    scenarios = _load_jsonl("scenarios.jsonl")
    candidates = _load_jsonl("candidates.jsonl")
    labels = {row["candidate_id"]: row for row in _load_jsonl("labels.jsonl")}

    by_scenario = defaultdict(list)
    for c in candidates:
        by_scenario[c["scenario_id"]].append(c)

    for s in scenarios:
        rows = by_scenario[s["scenario_id"]]
        assert len(rows) >= 6
        doc_chunks = defaultdict(list)
        roles = set()
        for r in rows:
            doc_chunks[r["document_id"]].append(r["chunk_index"])
            roles.add(r["candidate_role"])
            assert r["candidate_id"] in labels
            if r["candidate_role"] == "direct_evidence_chunk":
                assert r["source_document_chars"] >= 1500
        assert any(len(chunks) >= 2 for chunks in doc_chunks.values()), "Must contain multi-chunk documents"
        assert "homograph_distractor" in roles
        assert "wrong_entity_near_miss_distractor" in roles
        grades = [labels[r["candidate_id"]]["gold_grade"] for r in rows]
        assert max(grades) == 3 and min(grades) == 0
