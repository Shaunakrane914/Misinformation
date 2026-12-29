"""CPU-safe unit tests for Aegis LoRA Claim-Evidence Stance Verifier.

Verifies configuration validation, post-hoc temperature scaling calibration math,
multiclass ECE/Brier/NLL metrics, deterministic zero-overlap split construction,
and graceful CPU heuristic fallback without requiring CUDA or HuggingFace network
downloads.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.services.claim_intelligence.lora_stance_verifier import (
    ID2LABEL,
    LABEL2ID,
    STANCE_LABELS,
    LoRAStanceConfig,
    LoRAStanceVerifier,
    TemperatureScaler,
    build_deterministic_non_overlapping_splits,
    canonical_pair_hash,
    compute_multiclass_brier,
    compute_multiclass_ece,
    compute_multiclass_nll,
    resolve_lora_target_modules,
    set_deterministic_seed,
    softmax_logits,
    softmax_row,
    verify_zero_overlap,
)
from backend.services.claim_intelligence.models import StanceType


class TestLoRAStanceConfig:
    def test_defaults_are_valid(self) -> None:
        cfg = LoRAStanceConfig()
        assert cfg.model_name == "distilroberta-base"
        assert cfg.lora_r == 8
        assert cfg.lora_alpha == 16
        assert cfg.lora_dropout == pytest.approx(0.1)
        assert cfg.max_length == 256
        assert cfg.use_amp is True
        assert cfg.temperature == pytest.approx(1.0)
        assert cfg.target_modules == ("query", "key", "value")

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"model_name": "   "},
            {"lora_r": 0},
            {"lora_alpha": 0},
            {"lora_dropout": -0.05},
            {"lora_dropout": 1.0},
            {"max_length": 8},
            {"batch_size": 0},
            {"grad_accum_steps": 0},
            {"learning_rate": 0.0},
            {"temperature": 0.0},
            {"target_modules": ()},
        ],
    )
    def test_invalid_configs_rejected(self, kwargs: dict) -> None:
        with pytest.raises(ValidationError):
            LoRAStanceConfig(**kwargs)

    def test_resolve_target_modules_by_backbone(self) -> None:
        assert resolve_lora_target_modules("distilroberta-base") == ("query", "key", "value")
        assert resolve_lora_target_modules("microsoft/deberta-v3-small") == (
            "query_proj",
            "key_proj",
            "value_proj",
        )
        assert resolve_lora_target_modules("distilbert-base-uncased") == (
            "q_lin",
            "k_lin",
            "v_lin",
        )


class TestCalibrationAndMetrics:
    def test_softmax_invariance_and_temperature_effect(self) -> None:
        logits = [4.0, 1.0, -1.0]
        p_t1 = softmax_row(logits, temperature=1.0)
        p_t2 = softmax_row(logits, temperature=2.0)
        assert sum(p_t1) == pytest.approx(1.0, abs=1e-9)
        assert sum(p_t2) == pytest.approx(1.0, abs=1e-9)
        # Higher temperature flattens confidence while preserving argmax
        assert max(p_t2) < max(p_t1)
        assert p_t1.index(max(p_t1)) == p_t2.index(max(p_t2)) == 0

        # Shift invariance
        p_shifted = softmax_row([x + 100.0 for x in logits], temperature=1.0)
        for a, b in zip(p_t1, p_shifted):
            assert a == pytest.approx(b, abs=1e-9)

        with pytest.raises(ValueError):
            softmax_row(logits, temperature=0.0)

    def test_temperature_scaler_reduces_overconfident_ece_and_nll(self) -> None:
        # Synthetic severely overconfident validation logits (~70% accurate but 99.9% confident)
        val_logits = []
        val_labels = []
        for idx in range(90):
            true_cls = idx % 3
            if idx % 10 < 7:
                # Correct prediction with extreme confidence
                row = [-4.0, -4.0, -4.0]
                row[true_cls] = 6.0
            else:
                # Wrong prediction with extreme confidence
                wrong_cls = (true_cls + 1) % 3
                row = [-4.0, -4.0, -4.0]
                row[wrong_cls] = 6.0
            val_logits.append(row)
            val_labels.append(true_cls)

        raw_probs = softmax_logits(val_logits, temperature=1.0)
        raw_nll = compute_multiclass_nll(raw_probs, val_labels)
        raw_ece = compute_multiclass_ece(raw_probs, val_labels)
        raw_brier = compute_multiclass_brier(raw_probs, val_labels)

        scaler = TemperatureScaler()
        fitted_t = scaler.fit(val_logits, val_labels)
        cal_probs = scaler.calibrate_probs(val_logits)
        cal_nll = compute_multiclass_nll(cal_probs, val_labels)
        cal_ece = compute_multiclass_ece(cal_probs, val_labels)
        cal_brier = compute_multiclass_brier(cal_probs, val_labels)

        assert scaler.fitted is True
        assert fitted_t > 1.5
        assert cal_nll < raw_nll
        assert cal_ece < raw_ece
        assert cal_brier < raw_brier
        # Temperature scaling is strictly rank-preserving (accuracy unchanged)
        raw_preds = [row.index(max(row)) for row in raw_probs]
        cal_preds = [row.index(max(row)) for row in cal_probs]
        assert raw_preds == cal_preds

        # Serialization roundtrip
        restored = TemperatureScaler.from_dict(scaler.to_dict())
        assert restored.fitted is True
        assert restored.temperature == pytest.approx(scaler.temperature, rel=1e-5)

    def test_ece_zero_for_perfect_calibration(self) -> None:
        probs = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        labels = [0, 1, 2]
        assert compute_multiclass_ece(probs, labels) == pytest.approx(0.0, abs=1e-12)
        assert compute_multiclass_brier(probs, labels) == pytest.approx(0.0, abs=1e-12)
        assert math.isfinite(compute_multiclass_nll(probs, labels))


class TestDeterministicSplits:
    def _make_records(self, count: int = 120) -> list[dict]:
        rows = []
        for i in range(count):
            rows.append(
                {
                    "claim": f"Company {i} announced quarterly event {i}",
                    "evidence": f"Filing confirms details for event {i} in record {i}",
                    "label": i % 3,
                    "group": f"grp_{i // 2}",
                }
            )
        # Inject exact duplicates to verify deduplication
        rows.append(dict(rows[0]))
        rows.append(dict(rows[1]))
        return rows

    def test_deterministic_zero_overlap_flat_splits(self) -> None:
        records = self._make_records(120)
        key_fn = lambda r: canonical_pair_hash(r["claim"], r["evidence"])

        tr1, va1, te1 = build_deterministic_non_overlapping_splits(
            records,
            label_fn=lambda r: r["label"],
            key_fn=key_fn,
            train_size=60,
            val_size=24,
            test_size=24,
            seed=42,
        )
        tr2, va2, te2 = build_deterministic_non_overlapping_splits(
            records,
            label_fn=lambda r: r["label"],
            key_fn=key_fn,
            train_size=60,
            val_size=24,
            test_size=24,
            seed=42,
        )

        assert [key_fn(r) for r in tr1] == [key_fn(r) for r in tr2]
        assert [key_fn(r) for r in va1] == [key_fn(r) for r in va2]
        assert [key_fn(r) for r in te1] == [key_fn(r) for r in te2]

        report = verify_zero_overlap(tr1, va1, te1, key_fn=key_fn)
        assert report["train_val_overlap"] == 0
        assert report["train_test_overlap"] == 0
        assert report["val_test_overlap"] == 0
        assert report["train_unique_keys"] == 60
        assert report["val_unique_keys"] == 24
        assert report["test_unique_keys"] == 24

    def test_deterministic_zero_overlap_grouped_splits(self) -> None:
        records = self._make_records(120)
        key_fn = lambda r: canonical_pair_hash(r["claim"], r["evidence"])
        group_fn = lambda r: r["group"]

        tr, va, te = build_deterministic_non_overlapping_splits(
            records,
            label_fn=lambda r: r["label"],
            key_fn=key_fn,
            train_size=48,
            val_size=18,
            test_size=18,
            seed=123,
            group_fn=group_fn,
        )
        assert len(tr) == 48
        assert len(va) == 18
        assert len(te) == 18
        # Both pair-level and group-level overlap must be strictly zero
        verify_zero_overlap(tr, va, te, key_fn=key_fn)
        verify_zero_overlap(tr, va, te, key_fn=group_fn)

    def test_verify_zero_overlap_detects_leakage(self) -> None:
        shared = {"id": "leak_1"}
        with pytest.raises(ValueError, match="Data leakage detected"):
            verify_zero_overlap(
                [shared, {"id": "tr_2"}],
                [{"id": "va_1"}],
                [shared, {"id": "te_2"}],
                key_fn=lambda r: r["id"],
            )


class TestCPUFallbackVerifier:
    def test_graceful_cpu_fallback_without_adapter(self, tmp_path: Path) -> None:
        set_deterministic_seed(42)
        verifier = LoRAStanceVerifier(
            adapter_dir=tmp_path / "nonexistent_adapter",
            force_cpu_fallback=False,
        )
        assert verifier.backend == "cpu_heuristic_fallback"
        assert verifier.device == "cpu"

        pred_support = verifier.predict(
            claim="Acme Corp issued a formal recall for Model X.",
            evidence="Official notice: Acme Corp confirmed and announced a formal recall for Model X.",
        )
        assert pred_support.label in STANCE_LABELS
        assert pred_support.backend == "cpu_heuristic_fallback"
        assert pred_support.device == "cpu"
        assert sum(pred_support.probabilities.values()) == pytest.approx(1.0, abs=1e-3)
        assert pred_support.aegis_stance in (
            StanceType.SUPPORTS,
            StanceType.CONTRADICTS,
            StanceType.MENTIONS,
        )

        pred_refute = verifier.predict(
            claim="Acme Corp filed for bankruptcy yesterday.",
            evidence="Independent fact check finds the claim is fabricated and proven false; Acme Corp did not file for bankruptcy.",
        )
        assert pred_refute.label == "REFUTED"
        assert pred_refute.aegis_stance == StanceType.CONTRADICTS

        # Empty batch is handled cleanly
        assert verifier.predict_batch([]) == []

    def test_metadata_save_roundtrip(self, tmp_path: Path) -> None:
        cfg = LoRAStanceConfig(lora_r=8, lora_alpha=16, temperature=1.42)
        verifier = LoRAStanceVerifier(config=cfg, force_cpu_fallback=True)
        verifier.scaler.fitted = True
        verifier.scaler.val_nll_before = 0.65
        verifier.scaler.val_nll_after = 0.51

        meta_file = verifier.save_metadata(tmp_path / "adapter_meta")
        assert meta_file.exists()
        payload = json.loads(meta_file.read_text(encoding="utf-8"))
        assert payload["config"]["lora_r"] == 8
        assert payload["temperature_scaler"]["temperature"] == pytest.approx(1.42, abs=1e-5)
        assert payload["labels"] == list(STANCE_LABELS)
        assert LABEL2ID["SUPPORTED"] == 0
        assert ID2LABEL[1] == "REFUTED"
