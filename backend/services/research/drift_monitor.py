"""Lightweight Embedding & Query Distribution Drift Detector (PSI + Cosine Shift).

Tracks incoming query/passage embedding vectors against a reference baseline window
using bounded deques (zero unbounded memory growth) and computes:
  - Population Stability Index (PSI) over binned cosine similarity to the reference centroid
  - Cosine centroid shift (1 - cos(mu_live, mu_ref))
  - Mean L2 norm shift (|mean(||x_live||) - mean(||x_ref||)|)

Threshold guidance (standard PSI bands):
  - PSI < 0.10  -> NOMINAL
  - 0.10 <= PSI < 0.25 -> MODERATE_DRIFT
  - PSI >= 0.25 -> SIGNIFICANT_DRIFT
"""

from __future__ import annotations

from collections import deque
import math
import threading
from typing import Any, Deque, Dict, Iterable, List, Optional, Sequence

import numpy as np


def compute_psi(
    reference_values: Sequence[float],
    live_values: Sequence[float],
    *,
    num_bins: int = 10,
    eps: float = 1e-4,
) -> float:
    """Compute Population Stability Index (PSI) between reference and live 1D distributions."""
    ref = np.asarray(reference_values, dtype=np.float64)
    live = np.asarray(live_values, dtype=np.float64)
    if ref.size < 2 or live.size < 2:
        return 0.0

    # Quantile-based bin edges derived strictly from the reference distribution
    quantiles = np.linspace(0.0, 1.0, num_bins + 1)
    edges = np.quantile(ref, quantiles)
    edges[0] = -np.inf
    edges[-1] = np.inf
    # Deduplicate identical edges safely when reference variance is narrow
    unique_edges = np.unique(edges)
    if unique_edges.size < 3:
        lo = min(float(ref.min()), float(live.min())) - 1e-6
        hi = max(float(ref.max()), float(live.max())) + 1e-6
        unique_edges = np.linspace(lo, hi, max(3, num_bins + 1))
        unique_edges[0] = -np.inf
        unique_edges[-1] = np.inf

    ref_hist, _ = np.histogram(ref, bins=unique_edges)
    live_hist, _ = np.histogram(live, bins=unique_edges)

    ref_pct = np.clip(ref_hist / max(1, ref.size), eps, 1.0)
    live_pct = np.clip(live_hist / max(1, live.size), eps, 1.0)
    psi = float(np.sum((live_pct - ref_pct) * np.log(live_pct / ref_pct)))
    return max(0.0, round(psi, 6))


class EmbeddingDriftMonitor:
    """Thread-safe bounded-window embedding drift detector."""

    def __init__(
        self,
        *,
        window_size: int = 500,
        num_bins: int = 10,
        min_samples: int = 10,
    ) -> None:
        self.window_size = max(10, int(window_size))
        self.num_bins = max(3, int(num_bins))
        self.min_samples = max(2, int(min_samples))
        self._lock = threading.Lock()
        self._reference: Deque[np.ndarray] = deque(maxlen=self.window_size)
        self._live: Deque[np.ndarray] = deque(maxlen=self.window_size)

    @staticmethod
    def _to_vec(vec: Sequence[float]) -> Optional[np.ndarray]:
        arr = np.asarray(vec, dtype=np.float32).reshape(-1)
        if arr.size == 0 or not np.isfinite(arr).all():
            return None
        return arr

    def reset(self) -> None:
        with self._lock:
            self._reference.clear()
            self._live.clear()

    def set_reference(self, embeddings: Iterable[Sequence[float]]) -> int:
        vecs = [v for v in (self._to_vec(e) for e in embeddings) if v is not None]
        with self._lock:
            self._reference.clear()
            for v in vecs[-self.window_size:]:
                self._reference.append(v)
            return len(self._reference)

    def record_embedding(self, embedding: Sequence[float]) -> None:
        vec = self._to_vec(embedding)
        if vec is None:
            return
        with self._lock:
            if len(self._reference) < self.min_samples:
                self._reference.append(vec)
            else:
                self._live.append(vec)
        self._publish_metric_safe()

    def record_batch(self, embeddings: Iterable[Sequence[float]]) -> int:
        count = 0
        for emb in embeddings:
            vec = self._to_vec(emb)
            if vec is None:
                continue
            with self._lock:
                if len(self._reference) < self.min_samples:
                    self._reference.append(vec)
                else:
                    self._live.append(vec)
            count += 1
        if count:
            self._publish_metric_safe()
        return count

    def _publish_metric_safe(self) -> None:
        try:
            from backend.infrastructure.worker_pool_lru import metrics_collector

            report = self.compute_report()
            if report["psi"] is not None:
                metrics_collector.set_embedding_drift_psi(float(report["psi"]))
        except Exception:
            pass

    def compute_report(self) -> Dict[str, Any]:
        with self._lock:
            ref_list = list(self._reference)
            live_list = list(self._live)

        if len(ref_list) < self.min_samples or len(live_list) < self.min_samples:
            return {
                "status": "INSUFFICIENT_DATA",
                "psi": None,
                "cosine_centroid_shift": None,
                "mean_norm_shift": None,
                "reference_count": len(ref_list),
                "live_count": len(live_list),
                "min_samples_required": self.min_samples,
            }

        dim = ref_list[0].size
        ref_mat = np.vstack([v for v in ref_list if v.size == dim])
        live_mat = np.vstack([v for v in live_list if v.size == dim])
        if ref_mat.shape[0] < self.min_samples or live_mat.shape[0] < self.min_samples:
            return {
                "status": "INSUFFICIENT_DATA",
                "psi": None,
                "cosine_centroid_shift": None,
                "mean_norm_shift": None,
                "reference_count": int(ref_mat.shape[0]),
                "live_count": int(live_mat.shape[0]),
                "min_samples_required": self.min_samples,
            }

        ref_norms = np.linalg.norm(ref_mat, axis=1)
        live_norms = np.linalg.norm(live_mat, axis=1)
        ref_unit = ref_mat / np.maximum(ref_norms[:, None], 1e-12)
        live_unit = live_mat / np.maximum(live_norms[:, None], 1e-12)

        ref_centroid = ref_unit.mean(axis=0)
        ref_centroid = ref_centroid / max(float(np.linalg.norm(ref_centroid)), 1e-12)
        live_centroid = live_unit.mean(axis=0)
        live_centroid = live_centroid / max(float(np.linalg.norm(live_centroid)), 1e-12)

        # Project each sample onto the reference centroid (cosine similarity)
        ref_proj = (ref_unit @ ref_centroid).tolist()
        live_proj = (live_unit @ ref_centroid).tolist()

        psi = compute_psi(ref_proj, live_proj, num_bins=self.num_bins)
        cosine_shift = round(max(0.0, 1.0 - float(np.dot(ref_centroid, live_centroid))), 6)
        mean_norm_shift = round(abs(float(live_norms.mean()) - float(ref_norms.mean())), 6)

        if psi >= 0.25 or cosine_shift >= 0.25:
            status = "SIGNIFICANT_DRIFT"
        elif psi >= 0.10 or cosine_shift >= 0.10:
            status = "MODERATE_DRIFT"
        else:
            status = "NOMINAL"

        return {
            "status": status,
            "psi": round(psi, 4),
            "cosine_centroid_shift": cosine_shift,
            "mean_norm_shift": mean_norm_shift,
            "reference_count": int(ref_mat.shape[0]),
            "live_count": int(live_mat.shape[0]),
            "thresholds": {"moderate_psi": 0.10, "significant_psi": 0.25},
        }


embedding_drift_monitor = EmbeddingDriftMonitor()
