"""GPU LoRA Fine-Tuning, Calibration & FP32-vs-AMP Profiling for Aegis Stance Verifier.

Trains a PEFT LoRA (r=8, alpha=16, dropout=0.1) adapter on top of
`distilroberta-base` for 3-class Claim-Evidence Stance Classification
(`SUPPORTED`, `REFUTED`, `NEUTRAL`) using the real public FEVER NLI dataset
(`pietrolesci/nli_fever`) on a local NVIDIA CUDA GPU (RTX 3050 6 GB).

Produces verified, non-fabricated metrics saved to:
  docs/evaluation/results/gpu_lora_stance_benchmark.json
and adapter weights saved to:
  artifacts/lora_stance_adapter/ (gitignored)

Run inside the isolated CUDA virtualenv:
  .venv_cuda\\Scripts\\python.exe scripts/training/finetune_stance_lora_gpu.py
"""
from __future__ import annotations

import argparse
import copy
import gc
import json
import math
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

# Ensure repository root is importable when invoked as a script
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import torch  # noqa: E402
from datasets import load_dataset  # noqa: E402
from sklearn.metrics import accuracy_score, classification_report, f1_score  # noqa: E402
from torch.profiler import ProfilerActivity, profile, schedule  # noqa: E402
from torch.utils.data import DataLoader, Dataset  # noqa: E402
from transformers import get_cosine_schedule_with_warmup  # noqa: E402

from backend.services.claim_intelligence.lora_stance_verifier import (  # noqa: E402
    ID2LABEL,
    LABEL2ID,
    STANCE_LABELS,
    LoRAStanceConfig,
    LoRAStanceVerifier,
    TemperatureScaler,
    build_deterministic_non_overlapping_splits,
    build_lora_sequence_classifier,
    canonical_pair_hash,
    compute_multiclass_brier,
    compute_multiclass_ece,
    compute_multiclass_nll,
    resolve_lora_target_modules,
    set_deterministic_seed,
    softmax_logits,
    verify_zero_overlap,
)

FEVER_GOLD_TO_LABEL: Dict[str, int] = {
    "SUPPORTS": LABEL2ID["SUPPORTED"],
    "REFUTES": LABEL2ID["REFUTED"],
    "NOT ENOUGH INFO": LABEL2ID["NEUTRAL"],
}


@dataclass(frozen=True)
class StanceSample:
    claim: str
    evidence: str
    label: int
    claim_key: str
    pair_hash: str


class StanceTorchDataset(Dataset):
    """Pre-tokenized claim-evidence stance dataset."""

    def __init__(
        self,
        samples: Sequence[StanceSample],
        tokenizer: Any,
        max_length: int,
    ) -> None:
        self.samples = list(samples)
        claims = [s.claim for s in self.samples]
        evidences = [s.evidence for s in self.samples]
        self.encodings = tokenizer(
            claims,
            evidences,
            truncation=True,
            padding="max_length",
            max_length=max_length,
            return_tensors="pt",
        )
        self.labels = torch.tensor([s.label for s in self.samples], dtype=torch.long)

    def __len__(self) -> int:
        return len(self.samples)

    def __getitem__(self, idx: int) -> Dict[str, torch.Tensor]:
        return {
            "input_ids": self.encodings["input_ids"][idx],
            "attention_mask": self.encodings["attention_mask"][idx],
            "labels": self.labels[idx],
        }


def _normalize_text(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


def load_fever_non_overlapping_splits(
    train_size: int,
    val_size: int,
    test_size: int,
    seed: int,
) -> Tuple[List[StanceSample], List[StanceSample], List[StanceSample], Dict[str, Any]]:
    """Load `pietrolesci/nli_fever` and create strictly zero-overlap splits.

    - Train is drawn exclusively from FEVER `train`.
    - Validation and Held-Out Test are drawn exclusively from FEVER `dev`
      after filtering out any claim text present in Train and grouping by
      normalized claim so neither pair hashes nor claims overlap across any
      two splits.
    """
    raw = load_dataset("pietrolesci/nli_fever")

    def _convert_rows(split_ds: Any) -> List[StanceSample]:
        out: List[StanceSample] = []
        for row in split_ds:
            gold = str(row.get("fever_gold_label", "")).strip().upper()
            if gold not in FEVER_GOLD_TO_LABEL:
                continue
            # In pietrolesci/nli_fever, `premise` holds the FEVER claim and
            # `hypothesis` holds the retrieved Wikipedia evidence sentence(s).
            claim = str(row.get("premise") or "").strip()
            evidence = str(row.get("hypothesis") or "").strip()
            if len(claim) < 8 or len(evidence) < 12:
                continue
            claim_key = _normalize_text(claim)
            out.append(
                StanceSample(
                    claim=claim,
                    evidence=evidence,
                    label=FEVER_GOLD_TO_LABEL[gold],
                    claim_key=claim_key,
                    pair_hash=canonical_pair_hash(claim, evidence),
                )
            )
        return out

    raw_train = _convert_rows(raw["train"])
    raw_dev = _convert_rows(raw["dev"])

    # Select balanced train split grouped by claim_key from FEVER train
    train_samples, _, _ = build_deterministic_non_overlapping_splits(
        raw_train,
        label_fn=lambda s: s.label,
        key_fn=lambda s: s.pair_hash,
        train_size=train_size,
        val_size=60,
        test_size=60,
        seed=seed,
        group_fn=lambda s: s.claim_key,
    )
    train_claim_keys = {s.claim_key for s in train_samples}
    train_pair_hashes = {s.pair_hash for s in train_samples}

    # Strictly filter dev so zero claims or pairs leak from train
    clean_dev = [
        s
        for s in raw_dev
        if s.claim_key not in train_claim_keys and s.pair_hash not in train_pair_hashes
    ]

    # Split clean FEVER dev into strictly disjoint val and held-out test
    # using group_fn=claim_key
    _, val_samples, test_samples = build_deterministic_non_overlapping_splits(
        clean_dev,
        label_fn=lambda s: s.label,
        key_fn=lambda s: s.pair_hash,
        train_size=max(60, len(clean_dev) // 4),
        val_size=val_size,
        test_size=test_size,
        seed=seed + 1,
        group_fn=lambda s: s.claim_key,
    )

    pair_overlap = verify_zero_overlap(
        train_samples, val_samples, test_samples, key_fn=lambda s: s.pair_hash
    )
    claim_overlap = verify_zero_overlap(
        train_samples, val_samples, test_samples, key_fn=lambda s: s.claim_key
    )

    def _class_dist(items: Sequence[StanceSample]) -> Dict[str, int]:
        counts = Counter(ID2LABEL[s.label] for s in items)
        return {lbl: int(counts.get(lbl, 0)) for lbl in STANCE_LABELS}

    meta = {
        "dataset_id": "pietrolesci/nli_fever",
        "task": "3-class Claim-Evidence Stance Classification (FEVER)",
        "labels": list(STANCE_LABELS),
        "split_sizes": {
            "train": len(train_samples),
            "val": len(val_samples),
            "test": len(test_samples),
        },
        "class_distribution": {
            "train": _class_dist(train_samples),
            "val": _class_dist(val_samples),
            "test": _class_dist(test_samples),
        },
        "pair_hash_overlap_check": pair_overlap,
        "claim_text_overlap_check": claim_overlap,
    }
    return train_samples, val_samples, test_samples, meta


@torch.no_grad()
def collect_logits(
    model: torch.nn.Module,
    loader: DataLoader,
    device: torch.device,
    use_amp: bool,
) -> Tuple[List[List[float]], List[int], float]:
    """Run inference over a DataLoader and return raw logits, labels, and wall seconds."""
    model.eval()
    all_logits: List[List[float]] = []
    all_labels: List[int] = []

    if device.type == "cuda":
        torch.cuda.synchronize()
    t0 = time.perf_counter()

    for batch in loader:
        input_ids = batch["input_ids"].to(device, non_blocking=True)
        attention_mask = batch["attention_mask"].to(device, non_blocking=True)
        labels = batch["labels"].tolist()
        if use_amp and device.type == "cuda":
            with torch.amp.autocast("cuda", dtype=torch.float16):
                logits = model(input_ids=input_ids, attention_mask=attention_mask).logits
        else:
            logits = model(input_ids=input_ids, attention_mask=attention_mask).logits
        all_logits.extend(logits.float().cpu().tolist())
        all_labels.extend(labels)

    if device.type == "cuda":
        torch.cuda.synchronize()
    elapsed = time.perf_counter() - t0
    return all_logits, all_labels, elapsed


def evaluate_predictions(
    logits: Sequence[Sequence[float]],
    labels: Sequence[int],
    scaler: TemperatureScaler | None = None,
) -> Dict[str, Any]:
    """Compute accuracy, Macro-F1, per-class F1, raw & calibrated ECE/Brier/NLL."""
    raw_probs = softmax_logits(logits, temperature=1.0)
    preds = [max(range(len(row)), key=lambda i: row[i]) for row in raw_probs]

    acc = float(accuracy_score(labels, preds))
    macro_f1 = float(f1_score(labels, preds, average="macro", zero_division=0))
    cls_report = classification_report(
        labels,
        preds,
        target_names=list(STANCE_LABELS),
        output_dict=True,
        zero_division=0,
    )
    per_class_f1 = {
        lbl: round(float(cls_report[lbl]["f1-score"]), 4) for lbl in STANCE_LABELS
    }

    raw_ece = compute_multiclass_ece(raw_probs, labels, n_bins=15)
    raw_brier = compute_multiclass_brier(raw_probs, labels)
    raw_nll = compute_multiclass_nll(raw_probs, labels)

    metrics: Dict[str, Any] = {
        "n_samples": len(labels),
        "accuracy": round(acc, 4),
        "macro_f1": round(macro_f1, 4),
        "per_class_f1": per_class_f1,
        "raw_ece": round(raw_ece, 4),
        "raw_brier": round(raw_brier, 4),
        "raw_nll": round(raw_nll, 4),
    }

    if scaler is not None and scaler.fitted:
        cal_probs = scaler.calibrate_probs(logits)
        cal_ece = compute_multiclass_ece(cal_probs, labels, n_bins=15)
        cal_brier = compute_multiclass_brier(cal_probs, labels)
        cal_nll = compute_multiclass_nll(cal_probs, labels)
        metrics.update(
            {
                "temperature": round(scaler.temperature, 4),
                "calibrated_ece": round(cal_ece, 4),
                "ece_delta": round(cal_ece - raw_ece, 4),
                "calibrated_brier": round(cal_brier, 4),
                "calibrated_nll": round(cal_nll, 4),
            }
        )
    return metrics


def evaluate_cpu_heuristic_baseline(samples: Sequence[StanceSample]) -> Dict[str, Any]:
    """Evaluate Aegis's existing deterministic CPU lexical StanceAnalyzer on the test split."""
    verifier = LoRAStanceVerifier(force_cpu_fallback=True)
    t0 = time.perf_counter()
    preds: List[int] = []
    probs_list: List[List[float]] = []
    labels = [s.label for s in samples]
    for s in samples:
        pred = verifier.predict(s.claim, s.evidence)
        preds.append(LABEL2ID[pred.label])
        probs_list.append([pred.probabilities[lbl] for lbl in STANCE_LABELS])
    elapsed = time.perf_counter() - t0

    acc = float(accuracy_score(labels, preds))
    macro_f1 = float(f1_score(labels, preds, average="macro", zero_division=0))
    cls_report = classification_report(
        labels,
        preds,
        target_names=list(STANCE_LABELS),
        output_dict=True,
        zero_division=0,
    )
    return {
        "n_samples": len(labels),
        "accuracy": round(acc, 4),
        "macro_f1": round(macro_f1, 4),
        "per_class_f1": {
            lbl: round(float(cls_report[lbl]["f1-score"]), 4) for lbl in STANCE_LABELS
        },
        "raw_ece": round(compute_multiclass_ece(probs_list, labels, n_bins=15), 4),
        "raw_brier": round(compute_multiclass_brier(probs_list, labels), 4),
        "wall_seconds": round(elapsed, 3),
        "throughput_samples_per_sec": round(len(labels) / max(elapsed, 1e-6), 1),
    }


def benchmark_fp32_vs_amp(
    config: LoRAStanceConfig,
    train_dataset: StanceTorchDataset,
    device: torch.device,
    bench_batch_size: int = 32,
    warmup_steps: int = 5,
    timed_steps: int = 30,
) -> Dict[str, Any]:
    """Measure CUDA FP32 vs CUDA AMP FP16 step latency, throughput, and peak VRAM."""
    loader = DataLoader(
        train_dataset,
        batch_size=bench_batch_size,
        shuffle=False,
        drop_last=True,
    )
    fixed_batches: List[Dict[str, torch.Tensor]] = []
    needed = warmup_steps + timed_steps
    while len(fixed_batches) < needed:
        for batch in loader:
            fixed_batches.append(batch)
            if len(fixed_batches) >= needed:
                break

    results: Dict[str, Any] = {
        "batch_size": bench_batch_size,
        "max_length": config.max_length,
        "warmup_steps": warmup_steps,
        "timed_steps": timed_steps,
    }

    for mode_name, use_amp in (("cuda_fp32", False), ("cuda_amp_fp16", True)):
        set_deterministic_seed(config.seed)
        gc.collect()
        torch.cuda.empty_cache()
        torch.cuda.reset_peak_memory_stats(device)

        _, model, _ = build_lora_sequence_classifier(config)
        model.to(device)
        model.train()
        optimizer = torch.optim.AdamW(
            [p for p in model.parameters() if p.requires_grad],
            lr=config.learning_rate,
            weight_decay=config.weight_decay,
        )
        grad_scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

        step_times_ms: List[float] = []
        for idx, batch in enumerate(fixed_batches):
            input_ids = batch["input_ids"].to(device, non_blocking=True)
            attention_mask = batch["attention_mask"].to(device, non_blocking=True)
            labels = batch["labels"].to(device, non_blocking=True)

            torch.cuda.synchronize()
            t0 = time.perf_counter()

            optimizer.zero_grad(set_to_none=True)
            if use_amp:
                with torch.amp.autocast("cuda", dtype=torch.float16):
                    loss = model(
                        input_ids=input_ids,
                        attention_mask=attention_mask,
                        labels=labels,
                    ).loss
                grad_scaler.scale(loss).backward()
                grad_scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                grad_scaler.step(optimizer)
                grad_scaler.update()
            else:
                loss = model(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                    labels=labels,
                ).loss
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimizer.step()

            torch.cuda.synchronize()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            if idx >= warmup_steps:
                step_times_ms.append(dt_ms)

        peak_alloc_mb = torch.cuda.max_memory_allocated(device) / (1024.0 ** 2)
        peak_reserved_mb = torch.cuda.max_memory_reserved(device) / (1024.0 ** 2)
        mean_ms = statistics.mean(step_times_ms)
        sorted_ms = sorted(step_times_ms)
        p50_ms = sorted_ms[len(sorted_ms) // 2]
        p95_ms = sorted_ms[min(len(sorted_ms) - 1, int(0.95 * len(sorted_ms)))]
        throughput = (bench_batch_size * timed_steps) / (sum(step_times_ms) / 1000.0)

        results[mode_name] = {
            "mean_step_ms": round(mean_ms, 2),
            "p50_step_ms": round(p50_ms, 2),
            "p95_step_ms": round(p95_ms, 2),
            "throughput_samples_per_sec": round(throughput, 1),
            "peak_vram_allocated_mb": round(peak_alloc_mb, 1),
            "peak_vram_reserved_mb": round(peak_reserved_mb, 1),
        }

        del model, optimizer, grad_scaler
        gc.collect()
        torch.cuda.empty_cache()

    fp32 = results["cuda_fp32"]
    amp = results["cuda_amp_fp16"]
    vram_saved_mb = fp32["peak_vram_allocated_mb"] - amp["peak_vram_allocated_mb"]
    vram_saved_pct = (
        100.0 * vram_saved_mb / max(fp32["peak_vram_allocated_mb"], 1e-6)
    )
    results["comparison"] = {
        "amp_speedup_ratio": round(
            amp["throughput_samples_per_sec"] / max(fp32["throughput_samples_per_sec"], 1e-6),
            3,
        ),
        "latency_reduction_pct": round(
            100.0 * (fp32["mean_step_ms"] - amp["mean_step_ms"]) / max(fp32["mean_step_ms"], 1e-6),
            2,
        ),
        "peak_vram_allocated_saved_mb": round(vram_saved_mb, 1),
        "peak_vram_allocated_saved_pct": round(vram_saved_pct, 2),
    }
    return results


def run_torch_profiler_summary(
    model: torch.nn.Module,
    train_dataset: StanceTorchDataset,
    device: torch.device,
    batch_size: int = 16,
    learning_rate: float = 3e-4,
) -> Dict[str, Any]:
    """Capture a torch.profiler CPU + CUDA kernel & memory summary under AMP FP16."""
    loader = DataLoader(train_dataset, batch_size=batch_size, shuffle=False, drop_last=True)
    optimizer = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad],
        lr=learning_rate,
    )
    grad_scaler = torch.amp.GradScaler("cuda", enabled=True)
    model.train()

    total_steps = 9  # wait=2, warmup=2, active=5
    prof_schedule = schedule(wait=2, warmup=2, active=5, repeat=1)
    with profile(
        activities=[ProfilerActivity.CPU, ProfilerActivity.CUDA],
        schedule=prof_schedule,
        record_shapes=True,
        profile_memory=True,
    ) as prof:
        step = 0
        for batch in loader:
            if step >= total_steps:
                break
            input_ids = batch["input_ids"].to(device, non_blocking=True)
            attention_mask = batch["attention_mask"].to(device, non_blocking=True)
            labels = batch["labels"].to(device, non_blocking=True)

            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", dtype=torch.float16):
                loss = model(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                    labels=labels,
                ).loss
            grad_scaler.scale(loss).backward()
            grad_scaler.step(optimizer)
            grad_scaler.update()
            torch.cuda.synchronize()
            prof.step()
            step += 1

    key_avgs = prof.key_averages()

    def _cuda_time_us(evt: Any) -> float:
        # PyTorch 2.6 uses device_time_total (cuda_time_total deprecated/aliased)
        val = getattr(evt, "device_time_total", None)
        if val is None:
            val = getattr(evt, "cuda_time_total", 0.0)
        return float(val or 0.0)

    def _self_cuda_time_us(evt: Any) -> float:
        val = getattr(evt, "self_device_time_total", None)
        if val is None:
            val = getattr(evt, "self_cuda_time_total", 0.0)
        return float(val or 0.0)

    def _self_cuda_mem_bytes(evt: Any) -> float:
        val = getattr(evt, "self_device_memory_usage", None)
        if val is None:
            val = getattr(evt, "self_cuda_memory_usage", 0.0)
        return float(val or 0.0)

    top_cuda_ops = sorted(key_avgs, key=_cuda_time_us, reverse=True)[:10]
    top_mem_ops = sorted(key_avgs, key=_self_cuda_mem_bytes, reverse=True)[:10]

    table_text = key_avgs.table(sort_by="cuda_time_total", row_limit=12)

    return {
        "active_steps_profiled": 5,
        "batch_size": batch_size,
        "top_cuda_time_ops": [
            {
                "name": evt.key,
                "calls": int(evt.count),
                "cuda_time_total_ms": round(_cuda_time_us(evt) / 1000.0, 3),
                "self_cuda_time_ms": round(_self_cuda_time_us(evt) / 1000.0, 3),
                "cpu_time_total_ms": round(float(evt.cpu_time_total) / 1000.0, 3),
                "self_cuda_memory_mb": round(_self_cuda_mem_bytes(evt) / (1024.0 ** 2), 2),
            }
            for evt in top_cuda_ops
        ],
        "top_cuda_memory_ops": [
            {
                "name": evt.key,
                "calls": int(evt.count),
                "self_cuda_memory_mb": round(_self_cuda_mem_bytes(evt) / (1024.0 ** 2), 2),
                "cuda_time_total_ms": round(_cuda_time_us(evt) / 1000.0, 3),
            }
            for evt in top_mem_ops
        ],
        "table_summary": table_text,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Aegis RTX 3050 GPU LoRA Stance Trainer & Benchmarker")
    parser.add_argument("--model-name", default="distilroberta-base")
    parser.add_argument("--train-size", type=int, default=4500)
    parser.add_argument("--val-size", type=int, default=900)
    parser.add_argument("--test-size", type=int, default=1200)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--grad-accum", type=int, default=2)
    parser.add_argument("--max-length", type=int, default=256)
    parser.add_argument("--lr", type=float, default=3e-4)
    parser.add_argument("--lora-r", type=int, default=8)
    parser.add_argument("--lora-alpha", type=int, default=16)
    parser.add_argument("--lora-dropout", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--output-json",
        default=str(REPO_ROOT / "docs" / "evaluation" / "results" / "gpu_lora_stance_benchmark.json"),
    )
    parser.add_argument(
        "--adapter-dir",
        default=str(REPO_ROOT / "artifacts" / "lora_stance_adapter"),
    )
    args = parser.parse_args()

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU is required for this benchmark script, but torch.cuda.is_available() is False.")

    device = torch.device("cuda:0")
    gpu_props = torch.cuda.get_device_properties(device)
    hw_info = {
        "device_name": torch.cuda.get_device_name(device),
        "total_vram_mb": round(gpu_props.total_memory / (1024.0 ** 2), 1),
        "compute_capability": f"{gpu_props.major}.{gpu_props.minor}",
        "torch_version": torch.__version__,
        "cuda_version": torch.version.cuda,
        "cudnn_version": int(torch.backends.cudnn.version() or 0),
    }
    print(f"[GPU] {hw_info['device_name']} | VRAM={hw_info['total_vram_mb']} MB | PyTorch {hw_info['torch_version']} (CUDA {hw_info['cuda_version']})")

    config = LoRAStanceConfig(
        model_name=args.model_name,
        num_labels=3,
        lora_r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        target_modules=resolve_lora_target_modules(args.model_name),
        max_length=args.max_length,
        batch_size=args.batch_size,
        grad_accum_steps=args.grad_accum,
        learning_rate=args.lr,
        epochs=args.epochs,
        use_amp=True,
        seed=args.seed,
    )
    set_deterministic_seed(config.seed)

    print(f"[DATA] Loading pietrolesci/nli_fever (train={args.train_size}, val={args.val_size}, test={args.test_size})...")
    train_samples, val_samples, test_samples, data_meta = load_fever_non_overlapping_splits(
        train_size=args.train_size,
        val_size=args.val_size,
        test_size=args.test_size,
        seed=config.seed,
    )
    print(f"[DATA] Zero-overlap verified: pair_overlap=0, claim_overlap=0 | dist={data_meta['class_distribution']}")

    # 1. Baseline A: Aegis CPU Lexical StanceAnalyzer on Held-Out Test
    print("[EVAL] Evaluating Aegis deterministic CPU heuristic baseline on held-out test...")
    cpu_heuristic_metrics = evaluate_cpu_heuristic_baseline(test_samples)
    print(f"[EVAL] CPU Heuristic Baseline -> acc={cpu_heuristic_metrics['accuracy']}, macro_f1={cpu_heuristic_metrics['macro_f1']}, raw_ece={cpu_heuristic_metrics['raw_ece']}")

    # Build tokenizer & PEFT LoRA model
    set_deterministic_seed(config.seed)
    tokenizer, model, param_stats = build_lora_sequence_classifier(config)
    model.to(device)
    print(
        f"[MODEL] {config.model_name} + LoRA(r={config.lora_r}, alpha={config.lora_alpha}, dropout={config.lora_dropout}) | "
        f"trainable={param_stats['trainable_params']:,} / {param_stats['total_params']:,} ({param_stats['trainable_pct']}%)"
    )

    train_ds = StanceTorchDataset(train_samples, tokenizer, max_length=config.max_length)
    val_ds = StanceTorchDataset(val_samples, tokenizer, max_length=config.max_length)
    test_ds = StanceTorchDataset(test_samples, tokenizer, max_length=config.max_length)

    train_loader = DataLoader(train_ds, batch_size=config.batch_size, shuffle=True, pin_memory=True)
    val_loader = DataLoader(val_ds, batch_size=32, shuffle=False, pin_memory=True)
    test_loader = DataLoader(test_ds, batch_size=32, shuffle=False, pin_memory=True)

    # 2. Baseline B: Untuned Pretrained Backbone + Classification Head on Held-Out Test
    print("[EVAL] Evaluating untuned pretrained head baseline on val & held-out test...")
    untuned_val_logits, untuned_val_labels, _ = collect_logits(model, val_loader, device, use_amp=True)
    untuned_scaler = TemperatureScaler()
    untuned_scaler.fit(untuned_val_logits, untuned_val_labels)
    untuned_test_logits, untuned_test_labels, untuned_test_sec = collect_logits(model, test_loader, device, use_amp=True)
    untuned_metrics = evaluate_predictions(untuned_test_logits, untuned_test_labels, scaler=untuned_scaler)
    untuned_metrics["inference_wall_seconds"] = round(untuned_test_sec, 3)
    untuned_metrics["inference_throughput_samples_per_sec"] = round(len(test_samples) / max(untuned_test_sec, 1e-6), 1)
    print(
        f"[EVAL] Untuned Pretrained Head -> acc={untuned_metrics['accuracy']}, macro_f1={untuned_metrics['macro_f1']}, "
        f"raw_ece={untuned_metrics['raw_ece']}, cal_ece={untuned_metrics['calibrated_ece']}"
    )

    # 3. Controlled LoRA AMP FP16 Training on RTX 3050 6 GB
    print(f"[TRAIN] Starting LoRA AMP FP16 training for {config.epochs} epochs (bs={config.batch_size}, grad_accum={config.grad_accum_steps})...")
    optimizer = torch.optim.AdamW(
        [p for p in model.parameters() if p.requires_grad],
        lr=config.learning_rate,
        weight_decay=config.weight_decay,
    )
    steps_per_epoch = math.ceil(len(train_loader) / config.grad_accum_steps)
    total_opt_steps = steps_per_epoch * config.epochs
    warmup_steps = int(total_opt_steps * config.warmup_ratio)
    lr_scheduler = get_cosine_schedule_with_warmup(
        optimizer,
        num_warmup_steps=warmup_steps,
        num_training_steps=total_opt_steps,
    )
    grad_scaler = torch.amp.GradScaler("cuda", enabled=True)

    torch.cuda.reset_peak_memory_stats(device)
    train_start = time.perf_counter()
    epoch_history: List[Dict[str, Any]] = []
    best_val_f1 = -1.0
    best_epoch = 0
    best_state_dict: Dict[str, torch.Tensor] | None = None

    for epoch in range(1, config.epochs + 1):
        model.train()
        running_loss = 0.0
        n_batches = 0
        torch.cuda.synchronize()
        ep_t0 = time.perf_counter()
        optimizer.zero_grad(set_to_none=True)

        for step_idx, batch in enumerate(train_loader, start=1):
            input_ids = batch["input_ids"].to(device, non_blocking=True)
            attention_mask = batch["attention_mask"].to(device, non_blocking=True)
            labels = batch["labels"].to(device, non_blocking=True)

            with torch.amp.autocast("cuda", dtype=torch.float16):
                outputs = model(
                    input_ids=input_ids,
                    attention_mask=attention_mask,
                    labels=labels,
                )
                loss = outputs.loss / config.grad_accum_steps

            grad_scaler.scale(loss).backward()
            running_loss += float(outputs.loss.detach().item())
            n_batches += 1

            if step_idx % config.grad_accum_steps == 0 or step_idx == len(train_loader):
                grad_scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                grad_scaler.step(optimizer)
                grad_scaler.update()
                lr_scheduler.step()
                optimizer.zero_grad(set_to_none=True)

        torch.cuda.synchronize()
        ep_sec = time.perf_counter() - ep_t0

        val_logits, val_labels, _ = collect_logits(model, val_loader, device, use_amp=True)
        val_eval = evaluate_predictions(val_logits, val_labels)
        peak_vram_mb = torch.cuda.max_memory_allocated(device) / (1024.0 ** 2)

        ep_rec = {
            "epoch": epoch,
            "train_loss": round(running_loss / max(n_batches, 1), 4),
            "val_accuracy": val_eval["accuracy"],
            "val_macro_f1": val_eval["macro_f1"],
            "val_raw_ece": val_eval["raw_ece"],
            "epoch_wall_seconds": round(ep_sec, 2),
            "train_throughput_samples_per_sec": round(len(train_samples) / max(ep_sec, 1e-6), 1),
            "peak_vram_allocated_mb": round(peak_vram_mb, 1),
        }
        epoch_history.append(ep_rec)
        print(
            f"[EPOCH {epoch}/{config.epochs}] loss={ep_rec['train_loss']} | val_acc={ep_rec['val_accuracy']} | "
            f"val_f1={ep_rec['val_macro_f1']} | time={ep_rec['epoch_wall_seconds']}s | "
            f"throughput={ep_rec['train_throughput_samples_per_sec']} smp/s | peak_vram={ep_rec['peak_vram_allocated_mb']} MB"
        )

        if val_eval["macro_f1"] > best_val_f1:
            best_val_f1 = val_eval["macro_f1"]
            best_epoch = epoch
            best_state_dict = {
                k: v.detach().cpu().clone()
                for k, v in model.state_dict().items()
                if "lora_" in k or "classifier" in k or "modules_to_save" in k
            }

    total_train_sec = time.perf_counter() - train_start
    training_peak_alloc_mb = torch.cuda.max_memory_allocated(device) / (1024.0 ** 2)
    training_peak_reserved_mb = torch.cuda.max_memory_reserved(device) / (1024.0 ** 2)

    # Restore best validation checkpoint before validation calibration & test evaluation
    if best_state_dict is not None:
        current_sd = model.state_dict()
        for k, v in best_state_dict.items():
            if k in current_sd:
                current_sd[k].copy_(v.to(device))

    # 4. Fit Post-Hoc Temperature Scaling strictly on Validation split (zero test leakage!)
    print(f"[CALIBRATION] Fitting TemperatureScaler strictly on validation split (best epoch={best_epoch})...")
    best_val_logits, best_val_labels, _ = collect_logits(model, val_loader, device, use_amp=True)
    lora_scaler = TemperatureScaler()
    fitted_t = lora_scaler.fit(best_val_logits, best_val_labels)
    val_metrics_final = evaluate_predictions(best_val_logits, best_val_labels, scaler=lora_scaler)
    print(
        f"[CALIBRATION] Fitted T={fitted_t:.4f} | val_raw_ece={val_metrics_final['raw_ece']} -> "
        f"val_cal_ece={val_metrics_final['calibrated_ece']}"
    )

    # 5. Evaluate Fine-Tuned LoRA on Held-Out Test Split
    print("[EVAL] Evaluating fine-tuned LoRA model on held-out test split...")
    lora_test_logits, lora_test_labels, lora_test_sec = collect_logits(model, test_loader, device, use_amp=True)
    lora_test_metrics = evaluate_predictions(lora_test_logits, lora_test_labels, scaler=lora_scaler)
    lora_test_metrics["inference_wall_seconds"] = round(lora_test_sec, 3)
    lora_test_metrics["inference_ms_per_sample"] = round(1000.0 * lora_test_sec / len(test_samples), 3)
    lora_test_metrics["inference_throughput_samples_per_sec"] = round(len(test_samples) / max(lora_test_sec, 1e-6), 1)
    print(
        f"[EVAL] LoRA Fine-Tuned Test -> acc={lora_test_metrics['accuracy']}, macro_f1={lora_test_metrics['macro_f1']}, "
        f"raw_ece={lora_test_metrics['raw_ece']}, cal_ece={lora_test_metrics['calibrated_ece']} "
        f"(T={lora_test_metrics['temperature']}), infer={lora_test_metrics['inference_throughput_samples_per_sec']} smp/s"
    )

    # Save LoRA adapter + tokenizer + metadata (gitignored path)
    adapter_dir = Path(args.adapter_dir)
    adapter_dir.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    config_with_temp = config.model_copy(update={"temperature": round(fitted_t, 6)})
    helper = LoRAStanceVerifier(config=config_with_temp, force_cpu_fallback=True)
    helper.scaler = copy.deepcopy(lora_scaler)
    helper.save_metadata(adapter_dir)
    adapter_size_mb = sum(f.stat().st_size for f in adapter_dir.rglob("*") if f.is_file()) / (1024.0 ** 2)
    print(f"[SAVE] Saved LoRA adapter + tokenizer + metadata to {adapter_dir} ({adapter_size_mb:.2f} MB)")

    # 6. torch.profiler CUDA + CPU summary
    print("[PROFILE] Capturing torch.profiler CPU + CUDA operator & memory summary...")
    profiler_summary = run_torch_profiler_summary(
        model=model,
        train_dataset=train_ds,
        device=device,
        batch_size=config.batch_size,
        learning_rate=config.learning_rate,
    )
    print("[PROFILE] Top CUDA ops:\n" + profiler_summary["table_summary"])

    # Free trained model before controlled FP32 vs AMP VRAM benchmark
    del model, optimizer, lr_scheduler, grad_scaler
    gc.collect()
    torch.cuda.empty_cache()

    # 7. Controlled CUDA FP32 vs CUDA AMP FP16 Benchmark
    print("[BENCH] Running controlled CUDA FP32 vs CUDA AMP FP16 benchmark (bs=32, max_len=256)...")
    fp32_vs_amp = benchmark_fp32_vs_amp(
        config=config,
        train_dataset=train_ds,
        device=device,
        bench_batch_size=32,
        warmup_steps=5,
        timed_steps=30,
    )
    print(
        f"[BENCH] FP32: {fp32_vs_amp['cuda_fp32']['throughput_samples_per_sec']} smp/s, "
        f"{fp32_vs_amp['cuda_fp32']['mean_step_ms']} ms/step, peak_vram={fp32_vs_amp['cuda_fp32']['peak_vram_allocated_mb']} MB"
    )
    print(
        f"[BENCH] AMP FP16: {fp32_vs_amp['cuda_amp_fp16']['throughput_samples_per_sec']} smp/s, "
        f"{fp32_vs_amp['cuda_amp_fp16']['mean_step_ms']} ms/step, peak_vram={fp32_vs_amp['cuda_amp_fp16']['peak_vram_allocated_mb']} MB"
    )
    print(
        f"[BENCH] AMP Speedup: {fp32_vs_amp['comparison']['amp_speedup_ratio']}x | "
        f"VRAM Saved: {fp32_vs_amp['comparison']['peak_vram_allocated_saved_mb']} MB ({fp32_vs_amp['comparison']['peak_vram_allocated_saved_pct']}%)"
    )

    # 8. Live reload verification via LoRAStanceVerifier wrapper on CUDA
    print("[VERIFY] Reloading saved LoRA adapter via LoRAStanceVerifier on CUDA...")
    reloaded = LoRAStanceVerifier(adapter_dir=adapter_dir)
    smoke_pairs = [
        (
            "Fox 2000 Pictures released the film Soul Food.",
            "Soul Food is a 1997 American comedy-drama film produced by Kenneth Edmonds and released by Fox 2000 Pictures.",
        ),
        (
            "Telemundo is an English-language television network.",
            "Telemundo is an American Spanish-language terrestrial television network owned by Comcast through NBCUniversal.",
        ),
        (
            "The company opened a factory in Brazil in 2024.",
            "The company was founded in 1998 and maintains its global headquarters in Chicago.",
        ),
    ]
    smoke_preds = [
        {
            "claim": pair[0],
            "evidence": pair[1],
            **pred.model_dump(mode="json"),
        }
        for pair, pred in zip(smoke_pairs, reloaded.predict_batch(smoke_pairs))
    ]
    print(f"[VERIFY] Reloaded backend={reloaded.backend}, device={reloaded.device}")
    for sp in smoke_preds:
        print(f"  -> {sp['label']} (conf={sp['confidence']}, calibrated={sp['calibrated']}, T={sp['temperature']}) | {sp['claim']}")

    # Assemble final JSON artifact
    report: Dict[str, Any] = {
        "benchmark": "aegis_gpu_lora_stance_verifier",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "hardware": hw_info,
        "dataset": data_meta,
        "model_config": config_with_temp.model_dump(mode="json"),
        "parameter_efficiency": {
            **param_stats,
            "adapter_artifact_dir": "artifacts/lora_stance_adapter",
            "adapter_disk_size_mb": round(adapter_size_mb, 2),
        },
        "training_summary": {
            "total_wall_seconds": round(total_train_sec, 2),
            "best_epoch": best_epoch,
            "best_val_macro_f1": round(best_val_f1, 4),
            "peak_vram_allocated_mb": round(training_peak_alloc_mb, 1),
            "peak_vram_reserved_mb": round(training_peak_reserved_mb, 1),
            "epoch_history": epoch_history,
        },
        "validation_calibration": {
            "fitted_strictly_on_validation": True,
            "val_n_samples": len(val_samples),
            "scaler": lora_scaler.to_dict(),
            "val_metrics": val_metrics_final,
        },
        "held_out_test_comparison": {
            "cpu_heuristic_baseline": cpu_heuristic_metrics,
            "untuned_pretrained_head": untuned_metrics,
            "lora_r8_amp_fp16": lora_test_metrics,
            "deltas_vs_untuned": {
                "accuracy_delta": round(lora_test_metrics["accuracy"] - untuned_metrics["accuracy"], 4),
                "macro_f1_delta": round(lora_test_metrics["macro_f1"] - untuned_metrics["macro_f1"], 4),
                "calibrated_ece_delta": round(
                    lora_test_metrics["calibrated_ece"] - untuned_metrics["calibrated_ece"], 4
                ),
            },
            "deltas_vs_cpu_heuristic": {
                "accuracy_delta": round(lora_test_metrics["accuracy"] - cpu_heuristic_metrics["accuracy"], 4),
                "macro_f1_delta": round(lora_test_metrics["macro_f1"] - cpu_heuristic_metrics["macro_f1"], 4),
            },
        },
        "fp32_vs_amp_benchmark": fp32_vs_amp,
        "torch_profiler_summary": profiler_summary,
        "reloaded_adapter_smoke_test": {
            "backend": reloaded.backend,
            "device": reloaded.device,
            "predictions": smoke_preds,
        },
    }

    output_path = Path(args.output_json)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[DONE] Wrote verified GPU LoRA benchmark JSON to {output_path}")


if __name__ == "__main__":
    main()
