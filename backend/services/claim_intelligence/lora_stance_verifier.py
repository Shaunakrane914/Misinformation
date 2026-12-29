"""GPU-Accelerated LoRA Claim-Evidence Stance Verifier.

Provides a compact transformer backbone adapted with PEFT LoRA (r=8, alpha=16,
dropout=0.1) for 3-class claim-evidence stance classification (SUPPORTED,
REFUTED, NEUTRAL), with:
- CUDA AMP FP16 autocast + GradScaler support and deterministic seeding
- Post-hoc temperature scaling fitted strictly on a held-out validation split
- Exact zero-overlap stratified train/val/test split verification
- Graceful CPU fallback to Aegis's deterministic lexical StanceAnalyzer when
  CUDA, PyTorch/PEFT, or local adapter weights are unavailable.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, TypeVar

from pydantic import BaseModel, Field, field_validator

from backend.services.claim_intelligence.models import AtomicClaim, StanceType
from backend.services.claim_intelligence.stance_analysis import StanceAnalyzer

logger = logging.getLogger(__name__)

STANCE_LABELS: Tuple[str, str, str] = ("SUPPORTED", "REFUTED", "NEUTRAL")
LABEL2ID: Dict[str, int] = {label: idx for idx, label in enumerate(STANCE_LABELS)}
ID2LABEL: Dict[int, str] = {idx: label for idx, label in enumerate(STANCE_LABELS)}

STANCE_TO_AEGIS_TYPE: Dict[str, StanceType] = {
    "SUPPORTED": StanceType.SUPPORTS,
    "REFUTED": StanceType.CONTRADICTS,
    "NEUTRAL": StanceType.MENTIONS,
}

AEGIS_TO_STANCE_LABEL: Dict[StanceType, str] = {
    StanceType.SUPPORTS: "SUPPORTED",
    StanceType.CONTRADICTS: "REFUTED",
    StanceType.MENTIONS: "NEUTRAL",
    StanceType.IRRELEVANT: "NEUTRAL",
}

T = TypeVar("T")


def resolve_lora_target_modules(model_name: str) -> Tuple[str, ...]:
    """Return attention projection module names appropriate for a backbone."""
    lower = (model_name or "").lower()
    if "deberta" in lower:
        return ("query_proj", "key_proj", "value_proj")
    if "distilbert" in lower and "roberta" not in lower:
        return ("q_lin", "k_lin", "v_lin")
    return ("query", "key", "value")


class LoRAStanceConfig(BaseModel):
    """Validated configuration for LoRA stance fine-tuning and inference."""

    model_name: str = Field(default="distilroberta-base")
    num_labels: int = Field(default=3, ge=2, le=10)
    lora_r: int = Field(default=8, ge=1, le=128)
    lora_alpha: int = Field(default=16, ge=1, le=512)
    lora_dropout: float = Field(default=0.1, ge=0.0, lt=1.0)
    target_modules: Tuple[str, ...] = Field(default=("query", "key", "value"))
    max_length: int = Field(default=256, ge=16, le=1024)
    batch_size: int = Field(default=16, ge=1, le=256)
    grad_accum_steps: int = Field(default=2, ge=1, le=64)
    learning_rate: float = Field(default=3e-4, gt=0.0, le=1.0)
    weight_decay: float = Field(default=0.01, ge=0.0, le=1.0)
    epochs: int = Field(default=3, ge=1, le=50)
    warmup_ratio: float = Field(default=0.1, ge=0.0, lt=1.0)
    use_amp: bool = Field(default=True)
    seed: int = Field(default=42, ge=0)
    temperature: float = Field(default=1.0, gt=0.0, le=100.0)

    @field_validator("model_name")
    @classmethod
    def _validate_model_name(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("model_name must be a non-empty string")
        return cleaned

    @field_validator("target_modules")
    @classmethod
    def _validate_target_modules(cls, value: Tuple[str, ...]) -> Tuple[str, ...]:
        cleaned = tuple(m.strip() for m in value if m and m.strip())
        if not cleaned:
            raise ValueError("target_modules must contain at least one module name")
        return cleaned


class LoRAStancePrediction(BaseModel):
    """Structured 3-class stance prediction with calibrated probabilities."""

    label: str
    aegis_stance: StanceType
    confidence: float = Field(ge=0.0, le=1.0)
    probabilities: Dict[str, float]
    calibrated: bool = False
    temperature: float = Field(default=1.0, gt=0.0)
    backend: str = Field(default="cpu_heuristic_fallback")
    device: str = Field(default="cpu")
    rationale: str = Field(default="")


def set_deterministic_seed(seed: int) -> None:
    """Seed Python, NumPy (if installed), and PyTorch/CUDA (if installed)."""
    random.seed(seed)
    try:
        import numpy as np  # type: ignore

        np.random.seed(seed)
    except ImportError:
        pass
    try:
        import torch  # type: ignore

        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed(seed)
            torch.cuda.manual_seed_all(seed)
            torch.backends.cudnn.deterministic = True
            torch.backends.cudnn.benchmark = False
    except ImportError:
        pass


def softmax_row(logits: Sequence[float], temperature: float = 1.0) -> List[float]:
    """Compute numerically stable softmax probabilities for a single logit row."""
    if temperature <= 0.0:
        raise ValueError(f"temperature must be > 0, got {temperature}")
    if not logits:
        raise ValueError("logits row must not be empty")
    scaled = [float(x) / float(temperature) for x in logits]
    max_val = max(scaled)
    exps = [math.exp(x - max_val) for x in scaled]
    total = sum(exps)
    if total <= 0.0 or not math.isfinite(total):
        uniform = 1.0 / len(scaled)
        return [uniform] * len(scaled)
    return [e / total for e in exps]


def softmax_logits(
    logits: Sequence[Sequence[float]],
    temperature: float = 1.0,
) -> List[List[float]]:
    """Apply temperature-scaled softmax over a batch of logit vectors."""
    return [softmax_row(row, temperature=temperature) for row in logits]


def compute_multiclass_nll(
    probs: Sequence[Sequence[float]],
    labels: Sequence[int],
    eps: float = 1e-12,
) -> float:
    """Compute mean multiclass negative log-likelihood (cross-entropy)."""
    if len(probs) != len(labels):
        raise ValueError("probs and labels must have equal length")
    if not labels:
        raise ValueError("labels must not be empty")
    total_loss = 0.0
    for row, y in zip(probs, labels):
        if y < 0 or y >= len(row):
            raise ValueError(f"label {y} out of range for {len(row)} classes")
        p = max(min(float(row[y]), 1.0), eps)
        total_loss -= math.log(p)
    return total_loss / len(labels)


def compute_multiclass_brier(
    probs: Sequence[Sequence[float]],
    labels: Sequence[int],
) -> float:
    """Compute mean multiclass Brier score."""
    if len(probs) != len(labels):
        raise ValueError("probs and labels must have equal length")
    if not labels:
        raise ValueError("labels must not be empty")
    total = 0.0
    for row, y in zip(probs, labels):
        for idx, p in enumerate(row):
            target = 1.0 if idx == y else 0.0
            diff = float(p) - target
            total += diff * diff
    return total / len(labels)


def compute_multiclass_ece(
    probs: Sequence[Sequence[float]],
    labels: Sequence[int],
    n_bins: int = 15,
) -> float:
    """Compute top-confidence Expected Calibration Error (ECE) over n_bins."""
    if len(probs) != len(labels):
        raise ValueError("probs and labels must have equal length")
    if not labels:
        raise ValueError("labels must not be empty")
    if n_bins < 1:
        raise ValueError("n_bins must be >= 1")

    bins: List[List[Tuple[float, float]]] = [[] for _ in range(n_bins)]
    for row, y in zip(probs, labels):
        pred_idx = max(range(len(row)), key=lambda i: row[i])
        conf = max(0.0, min(1.0, float(row[pred_idx])))
        correct = 1.0 if pred_idx == y else 0.0
        bin_idx = min(int(conf * n_bins), n_bins - 1)
        bins[bin_idx].append((conf, correct))

    n_total = len(labels)
    ece = 0.0
    for bucket in bins:
        if not bucket:
            continue
        avg_conf = sum(c for c, _ in bucket) / len(bucket)
        avg_acc = sum(a for _, a in bucket) / len(bucket)
        ece += (len(bucket) / n_total) * abs(avg_acc - avg_conf)
    return ece


class TemperatureScaler:
    """Post-hoc temperature scaling calibrator fitted strictly on validation logits.

    Uses deterministic log-space coarse grid search followed by golden-section
    refinement so calibration requires no heavy optimizer dependencies and is
    100% reproducible on CPU or GPU.
    """

    def __init__(self, temperature: float = 1.0) -> None:
        if temperature <= 0.0:
            raise ValueError("temperature must be positive")
        self.temperature: float = float(temperature)
        self.fitted: bool = False
        self.val_nll_before: Optional[float] = None
        self.val_nll_after: Optional[float] = None

    def fit(
        self,
        val_logits: Sequence[Sequence[float]],
        val_labels: Sequence[int],
        min_temp: float = 0.1,
        max_temp: float = 10.0,
    ) -> float:
        """Optimize scalar T > 0 to minimize NLL on validation logits."""
        if len(val_logits) != len(val_labels) or not val_labels:
            raise ValueError("val_logits and val_labels must be non-empty and aligned")
        if min_temp <= 0.0 or max_temp <= min_temp:
            raise ValueError("require 0 < min_temp < max_temp")

        def loss_fn(log_t: float) -> float:
            t = math.exp(log_t)
            probs = softmax_logits(val_logits, temperature=t)
            return compute_multiclass_nll(probs, val_labels)

        self.val_nll_before = loss_fn(0.0)

        lo_log = math.log(min_temp)
        hi_log = math.log(max_temp)
        grid_steps = 80
        step = (hi_log - lo_log) / grid_steps
        grid_points = [lo_log + i * step for i in range(grid_steps + 1)]
        losses = [loss_fn(x) for x in grid_points]
        best_idx = min(range(len(losses)), key=lambda i: losses[i])

        left = grid_points[max(0, best_idx - 1)]
        right = grid_points[min(len(grid_points) - 1, best_idx + 1)]
        phi = (math.sqrt(5.0) - 1.0) / 2.0

        c = right - phi * (right - left)
        d = left + phi * (right - left)
        fc = loss_fn(c)
        fd = loss_fn(d)
        for _ in range(40):
            if fc < fd:
                right = d
                d = c
                fd = fc
                c = right - phi * (right - left)
                fc = loss_fn(c)
            else:
                left = c
                c = d
                fc = fd
                d = left + phi * (right - left)
                fd = loss_fn(d)

        best_log_t = 0.5 * (left + right)
        self.temperature = math.exp(best_log_t)
        self.val_nll_after = loss_fn(best_log_t)
        self.fitted = True
        return self.temperature

    def calibrate_probs(self, logits: Sequence[Sequence[float]]) -> List[List[float]]:
        """Apply learned temperature to raw logits and return probabilities."""
        return softmax_logits(logits, temperature=self.temperature)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "temperature": round(self.temperature, 6),
            "fitted": self.fitted,
            "val_nll_before": None if self.val_nll_before is None else round(self.val_nll_before, 6),
            "val_nll_after": None if self.val_nll_after is None else round(self.val_nll_after, 6),
        }

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> "TemperatureScaler":
        scaler = cls(temperature=float(payload.get("temperature", 1.0)))
        scaler.fitted = bool(payload.get("fitted", False))
        scaler.val_nll_before = payload.get("val_nll_before")
        scaler.val_nll_after = payload.get("val_nll_after")
        return scaler


def canonical_pair_hash(claim: str, evidence: str) -> str:
    """Stable SHA-256 hash over normalized (claim, evidence) text pair."""
    norm_claim = " ".join((claim or "").lower().split())
    norm_evidence = " ".join((evidence or "").lower().split())
    return hashlib.sha256(f"{norm_claim}\x1f{norm_evidence}".encode("utf-8")).hexdigest()


def verify_zero_overlap(
    train_records: Sequence[T],
    val_records: Sequence[T],
    test_records: Sequence[T],
    key_fn: Callable[[T], str],
) -> Dict[str, int]:
    """Assert strict zero key overlap across train, val, and test splits."""
    train_keys = {key_fn(r) for r in train_records}
    val_keys = {key_fn(r) for r in val_records}
    test_keys = {key_fn(r) for r in test_records}

    overlap_tv = len(train_keys & val_keys)
    overlap_tt = len(train_keys & test_keys)
    overlap_vt = len(val_keys & test_keys)
    if overlap_tv or overlap_tt or overlap_vt:
        raise ValueError(
            f"Data leakage detected across splits: "
            f"train∩val={overlap_tv}, train∩test={overlap_tt}, val∩test={overlap_vt}"
        )
    return {
        "train_unique_keys": len(train_keys),
        "val_unique_keys": len(val_keys),
        "test_unique_keys": len(test_keys),
        "train_val_overlap": 0,
        "train_test_overlap": 0,
        "val_test_overlap": 0,
    }


def build_deterministic_non_overlapping_splits(
    records: Iterable[T],
    label_fn: Callable[[T], int],
    key_fn: Callable[[T], str],
    train_size: int,
    val_size: int,
    test_size: int,
    seed: int = 42,
    group_fn: Optional[Callable[[T], str]] = None,
) -> Tuple[List[T], List[T], List[T]]:
    """Build deterministic, deduplicated, zero-overlap stratified splits.

    Deduplicates records by `key_fn` (and optionally keeps all records sharing
    a `group_fn` key in a single split so shared premises/claims cannot leak
    across train/val/test).
    """
    if min(train_size, val_size, test_size) <= 0:
        raise ValueError("train_size, val_size, and test_size must all be > 0")

    # Deduplicate by content key preserving first-seen deterministic order
    seen_keys = set()
    unique_records: List[T] = []
    for rec in records:
        k = key_fn(rec)
        if k in seen_keys:
            continue
        seen_keys.add(k)
        unique_records.append(rec)

    rng = random.Random(seed)

    if group_fn is not None:
        # Group-aware split: each group stays strictly within one split, while
        # balancing class counts across splits.
        groups: Dict[str, List[T]] = defaultdict(list)
        for rec in unique_records:
            groups[group_fn(rec)].append(rec)

        # Keep one representative per group if groups are huge, or assign whole groups
        group_items = list(groups.items())
        rng.shuffle(group_items)

        # Bucket groups by their majority/first label for class stratification
        by_label: Dict[int, List[List[T]]] = defaultdict(list)
        for _, grp in group_items:
            rng.shuffle(grp)
            by_label[label_fn(grp[0])].append(grp)

        labels = sorted(by_label.keys())
        train_out: List[T] = []
        val_out: List[T] = []
        test_out: List[T] = []

        def _fill(target_list: List[T], target_n: int) -> None:
            per_label = max(1, target_n // max(1, len(labels)))
            # First pass: balanced per-label quota
            for lbl in labels:
                taken = 0
                bucket = by_label[lbl]
                while bucket and taken < per_label and len(target_list) < target_n:
                    grp = bucket.pop()
                    # Take at most remaining capacity from the group so exact counts hold
                    remaining = target_n - len(target_list)
                    chosen = grp[: min(remaining, max(1, per_label - taken))]
                    target_list.extend(chosen)
                    taken += len(chosen)
            # Second pass: top up any remainder round-robin
            while len(target_list) < target_n:
                progressed = False
                for lbl in labels:
                    if len(target_list) >= target_n:
                        break
                    bucket = by_label[lbl]
                    if bucket:
                        grp = bucket.pop()
                        remaining = target_n - len(target_list)
                        target_list.extend(grp[:remaining])
                        progressed = True
                if not progressed:
                    break

        _fill(test_out, test_size)
        _fill(val_out, val_size)
        _fill(train_out, train_size)

        if len(train_out) < train_size or len(val_out) < val_size or len(test_out) < test_size:
            raise ValueError(
                f"Insufficient unique grouped records for requested splits: "
                f"got train={len(train_out)}/{train_size}, "
                f"val={len(val_out)}/{val_size}, test={len(test_out)}/{test_size}"
            )

        verify_zero_overlap(train_out, val_out, test_out, key_fn=group_fn)
        verify_zero_overlap(train_out, val_out, test_out, key_fn=key_fn)
        rng.shuffle(train_out)
        rng.shuffle(val_out)
        rng.shuffle(test_out)
        return train_out, val_out, test_out

    by_label_flat: Dict[int, List[T]] = defaultdict(list)
    for rec in unique_records:
        by_label_flat[label_fn(rec)].append(rec)

    labels = sorted(by_label_flat.keys())
    for lbl in labels:
        rng.shuffle(by_label_flat[lbl])

    def _take_stratified(target_n: int) -> List[T]:
        out: List[T] = []
        base_quota = target_n // len(labels)
        rem = target_n % len(labels)
        for idx, lbl in enumerate(labels):
            want = base_quota + (1 if idx < rem else 0)
            bucket = by_label_flat[lbl]
            take = min(want, len(bucket))
            out.extend(bucket[:take])
            del bucket[:take]
        while len(out) < target_n:
            progressed = False
            for lbl in labels:
                if len(out) >= target_n:
                    break
                if by_label_flat[lbl]:
                    out.append(by_label_flat[lbl].pop(0))
                    progressed = True
            if not progressed:
                break
        return out

    test_out = _take_stratified(test_size)
    val_out = _take_stratified(val_size)
    train_out = _take_stratified(train_size)

    if len(train_out) < train_size or len(val_out) < val_size or len(test_out) < test_size:
        raise ValueError(
            f"Insufficient unique records for requested splits: "
            f"got train={len(train_out)}/{train_size}, "
            f"val={len(val_out)}/{val_size}, test={len(test_out)}/{test_size}"
        )

    verify_zero_overlap(train_out, val_out, test_out, key_fn=key_fn)
    rng.shuffle(train_out)
    rng.shuffle(val_out)
    rng.shuffle(test_out)
    return train_out, val_out, test_out


def count_model_parameters(model: Any) -> Dict[str, Any]:
    """Return exact trainable, total, and trainable percentage counts."""
    total = sum(p.numel() for p in model.parameters())
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    pct = (100.0 * trainable / total) if total > 0 else 0.0
    return {
        "trainable_params": int(trainable),
        "total_params": int(total),
        "trainable_pct": round(pct, 4),
    }


def build_lora_sequence_classifier(
    config: LoRAStanceConfig,
) -> Tuple[Any, Any, Dict[str, Any]]:
    """Construct tokenizer + PEFT LoRA sequence classifier on CPU (ready to move to CUDA)."""
    from peft import LoraConfig, TaskType, get_peft_model  # type: ignore
    from transformers import AutoModelForSequenceClassification, AutoTokenizer  # type: ignore

    tokenizer = AutoTokenizer.from_pretrained(config.model_name)
    base_model = AutoModelForSequenceClassification.from_pretrained(
        config.model_name,
        num_labels=config.num_labels,
        id2label=ID2LABEL,
        label2id=LABEL2ID,
    )
    lora_cfg = LoraConfig(
        task_type=TaskType.SEQ_CLS,
        r=config.lora_r,
        lora_alpha=config.lora_alpha,
        lora_dropout=config.lora_dropout,
        target_modules=list(config.target_modules),
        bias="none",
    )
    peft_model = get_peft_model(base_model, lora_cfg)
    param_stats = count_model_parameters(peft_model)
    return tokenizer, peft_model, param_stats


class LoRAStanceVerifier:
    """Inference wrapper for LoRA-adapted claim-evidence stance verification.

    Automatically uses CUDA + AMP FP16 when a trained LoRA adapter and CUDA GPU
    are available, CPU PyTorch when an adapter is available on CPU, and falls
    back cleanly to Aegis's deterministic lexical `StanceAnalyzer` when neither
    adapter weights nor deep-learning runtime dependencies are available.
    """

    def __init__(
        self,
        config: Optional[LoRAStanceConfig] = None,
        adapter_dir: Optional[str | Path] = None,
        device: Optional[str] = None,
        force_cpu_fallback: bool = False,
    ) -> None:
        self.config = config or LoRAStanceConfig()
        self.adapter_dir = Path(adapter_dir) if adapter_dir else None
        self.scaler = TemperatureScaler(temperature=self.config.temperature)
        self._fallback_analyzer = StanceAnalyzer()
        self._tokenizer: Any = None
        self._model: Any = None
        self._device: str = "cpu"
        self._backend: str = "cpu_heuristic_fallback"

        if not force_cpu_fallback and self.adapter_dir and self.adapter_dir.exists():
            self._try_load_adapter(self.adapter_dir, requested_device=device)

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def device(self) -> str:
        return self._device

    def _try_load_adapter(self, adapter_dir: Path, requested_device: Optional[str] = None) -> bool:
        """Load PEFT LoRA adapter + metadata if torch/transformers/peft are installed."""
        meta_path = adapter_dir / "lora_stance_meta.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if "config" in meta:
                    self.config = LoRAStanceConfig(**meta["config"])
                if "temperature_scaler" in meta:
                    self.scaler = TemperatureScaler.from_dict(meta["temperature_scaler"])
            except Exception as exc:
                logger.warning("Failed to read LoRA metadata at %s: %s", meta_path, exc)

        try:
            import torch  # type: ignore
            from peft import PeftModel  # type: ignore
            from transformers import AutoModelForSequenceClassification, AutoTokenizer  # type: ignore
        except ImportError as exc:
            logger.info("Deep-learning runtime unavailable (%s); using CPU heuristic fallback.", exc)
            self._backend = "cpu_heuristic_fallback"
            self._device = "cpu"
            return False

        try:
            if requested_device:
                target_device = requested_device
            else:
                target_device = "cuda" if torch.cuda.is_available() else "cpu"

            tokenizer = AutoTokenizer.from_pretrained(str(adapter_dir))
            base_model = AutoModelForSequenceClassification.from_pretrained(
                self.config.model_name,
                num_labels=self.config.num_labels,
                id2label=ID2LABEL,
                label2id=LABEL2ID,
            )
            model = PeftModel.from_pretrained(base_model, str(adapter_dir))
            model.to(target_device)
            model.eval()

            self._tokenizer = tokenizer
            self._model = model
            self._device = target_device
            self._backend = "cuda_lora" if target_device.startswith("cuda") else "cpu_lora"
            return True
        except Exception as exc:
            logger.warning("Could not load LoRA adapter from %s (%s); using CPU fallback.", adapter_dir, exc)
            self._tokenizer = None
            self._model = None
            self._device = "cpu"
            self._backend = "cpu_heuristic_fallback"
            return False

    def save_metadata(self, output_dir: str | Path) -> Path:
        """Persist config and fitted temperature scaler alongside adapter weights."""
        out_path = Path(output_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        meta_path = out_path / "lora_stance_meta.json"
        payload = {
            "config": self.config.model_dump(mode="json"),
            "temperature_scaler": self.scaler.to_dict(),
            "labels": list(STANCE_LABELS),
        }
        meta_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return meta_path

    def _predict_fallback_single(self, claim: str, evidence: str) -> LoRAStancePrediction:
        """Deterministic CPU fallback delegating to Aegis's lexical StanceAnalyzer."""
        atomic = AtomicClaim.create(raw_allegation=claim, target_entity="Claim")
        link = self._fallback_analyzer.evaluate_passage(
            claim=atomic,
            passage_text=evidence,
            source_id="fallback_cpu",
            source_url="https://local.aegis/fallback",
            publisher="local_fallback",
            full_source_text=evidence,
        )
        label = AEGIS_TO_STANCE_LABEL.get(link.stance, "NEUTRAL")
        primary_prob = max(0.34, min(0.95, float(link.confidence or 0.5)))
        rem_prob = (1.0 - primary_prob) / 2.0
        probs = {
            lbl: (primary_prob if lbl == label else rem_prob)
            for lbl in STANCE_LABELS
        }
        return LoRAStancePrediction(
            label=label,
            aegis_stance=STANCE_TO_AEGIS_TYPE[label],
            confidence=round(probs[label], 4),
            probabilities={k: round(v, 4) for k, v in probs.items()},
            calibrated=False,
            temperature=1.0,
            backend="cpu_heuristic_fallback",
            device="cpu",
            rationale=link.rationale or "CPU heuristic stance fallback.",
        )

    def predict(self, claim: str, evidence: str) -> LoRAStancePrediction:
        """Predict stance for a single (claim, evidence) pair."""
        return self.predict_batch([(claim, evidence)])[0]

    def predict_batch(
        self,
        pairs: Sequence[Tuple[str, str]],
    ) -> List[LoRAStancePrediction]:
        """Predict stance for a batch of (claim, evidence) pairs."""
        if not pairs:
            return []
        if self._model is None or self._tokenizer is None:
            return [self._predict_fallback_single(c, e) for c, e in pairs]

        import torch  # type: ignore

        claims = [c for c, _ in pairs]
        evidences = [e for _, e in pairs]
        encoded = self._tokenizer(
            claims,
            evidences,
            padding=True,
            truncation=True,
            max_length=self.config.max_length,
            return_tensors="pt",
        )
        encoded = {k: v.to(self._device) for k, v in encoded.items()}

        use_cuda_amp = self.config.use_amp and self._device.startswith("cuda")
        with torch.no_grad():
            if use_cuda_amp:
                with torch.amp.autocast("cuda", dtype=torch.float16):
                    logits_tensor = self._model(**encoded).logits
            else:
                logits_tensor = self._model(**encoded).logits

        raw_logits = logits_tensor.float().cpu().tolist()
        probs_batch = self.scaler.calibrate_probs(raw_logits)

        results: List[LoRAStancePrediction] = []
        for probs in probs_batch:
            best_idx = max(range(len(probs)), key=lambda i: probs[i])
            label = ID2LABEL[best_idx]
            prob_map = {STANCE_LABELS[i]: round(float(probs[i]), 6) for i in range(len(STANCE_LABELS))}
            results.append(
                LoRAStancePrediction(
                    label=label,
                    aegis_stance=STANCE_TO_AEGIS_TYPE[label],
                    confidence=round(float(probs[best_idx]), 6),
                    probabilities=prob_map,
                    calibrated=self.scaler.fitted,
                    temperature=round(self.scaler.temperature, 6),
                    backend=self._backend,
                    device=self._device,
                    rationale=f"LoRA ({self.config.model_name}, r={self.config.lora_r}) on {self._device}.",
                )
            )
        return results
