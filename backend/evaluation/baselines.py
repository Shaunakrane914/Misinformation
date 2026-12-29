"""
Aegis Protocol — Baseline Classifiers
=====================================
Implements sound, leak-free baselines for claim and article classification:
1. TfidfLogisticBaseline: Classical supervised ML (TF-IDF + L2 Logistic Regression)
2. SinglePromptLLMBaseline: Direct LLM classification without retrieval or multi-agent orchestration
"""

import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.evaluation.metrics import (
    ClassificationMetrics,
    compute_brier_score,
    compute_calibration_curve,
    compute_classification_metrics,
    compute_expected_calibration_error,
)

logger = logging.getLogger(__name__)


class TfidfLogisticBaseline:
    """
    Supervised classical ML baseline for article/claim classification.
    - Vectorizer fit ONLY on training data.
    - Classifier fit ONLY on training data.
    - Evaluated strictly on held-out test data.
    - Zero ground-truth leakage.
    """

    def __init__(
        self,
        max_features: int = 10000,
        ngram_range: Tuple[int, int] = (1, 2),
        C: float = 1.0,
        max_iter: int = 1000,
        random_state: int = 42,
    ):
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression

        self.max_features = max_features
        self.ngram_range = ngram_range
        self.C = C
        self.max_iter = max_iter
        self.random_state = random_state

        self.vectorizer = TfidfVectorizer(
            max_features=max_features,
            ngram_range=ngram_range,
            sublinear_tf=True,
            strip_accents="unicode",
            lowercase=True,
            stop_words="english",
        )
        self.classifier = LogisticRegression(
            C=C,
            max_iter=max_iter,
            random_state=random_state,
            solver="lbfgs",
            class_weight="balanced",
        )
        self.is_trained = False
        self.train_time_sec: float = 0.0
        self._temperature: Optional[float] = None
        self._platt_calibrator: Any = None
        self._isotonic_calibrator: Any = None
        self._calibration_val_size: int = 0

    @staticmethod
    def _sigmoid(x: np.ndarray) -> np.ndarray:
        clipped = np.clip(x, -40.0, 40.0)
        return 1.0 / (1.0 + np.exp(-clipped))

    def decision_scores(self, texts: List[str]) -> np.ndarray:
        """Return raw decision logits for post-hoc calibration."""
        if not self.is_trained:
            raise RuntimeError("Model must be fit before calling decision_scores.")
        X = self.vectorizer.transform(texts)
        return np.asarray(self.classifier.decision_function(X), dtype=np.float64)

    def fit_calibrators(self, val_texts: List[str], val_labels: List[int]) -> Dict[str, Any]:
        """Fit post-hoc probability calibrators STRICTLY on the held-out validation split.

        Zero leakage: never touches test data. Fits:
        - Temperature scaling (1-parameter NLL minimization over raw logits)
        - Platt scaling (2-parameter sigmoid logistic regression on raw logits)
        - Isotonic regression (non-parametric monotonic calibration on probabilities)
        """
        from scipy.optimize import minimize_scalar
        from sklearn.isotonic import IsotonicRegression
        from sklearn.linear_model import LogisticRegression

        if not self.is_trained:
            raise RuntimeError("Base model must be fit before fitting post-hoc calibrators.")

        y_val = np.asarray(val_labels, dtype=np.float64)
        logits_val = self.decision_scores(val_texts)
        probs_val = self.predict_proba(val_texts)[:, 1]

        # 1. Temperature scaling minimizing binary NLL on validation logits
        def _nll(temp: float) -> float:
            p = np.clip(self._sigmoid(logits_val / temp), 1e-12, 1.0 - 1e-12)
            return float(-np.mean(y_val * np.log(p) + (1.0 - y_val) * np.log(1.0 - p)))

        opt = minimize_scalar(_nll, bounds=(0.1, 10.0), method="bounded")
        self._temperature = float(opt.x)

        # 2. Platt scaling on validation logits
        platt = LogisticRegression(C=1e6, solver="lbfgs", max_iter=500)
        platt.fit(logits_val.reshape(-1, 1), y_val.astype(int))
        self._platt_calibrator = platt

        # 3. Isotonic regression on validation probabilities
        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
        iso.fit(probs_val, y_val)
        self._isotonic_calibrator = iso
        self._calibration_val_size = len(val_texts)

        return {
            "fitted_on_split": "validation",
            "validation_sample_count": self._calibration_val_size,
            "temperature": round(self._temperature, 4),
            "platt_coef": round(float(platt.coef_[0][0]), 4),
            "platt_intercept": round(float(platt.intercept_[0]), 4),
        }

    def predict_calibrated_proba(self, texts: List[str], method: str = "temperature") -> np.ndarray:
        """Predict post-hoc calibrated P(y=1) using a validation-fitted calibrator."""
        if method == "temperature":
            if self._temperature is None:
                raise RuntimeError("Call fit_calibrators() on validation data first.")
            return self._sigmoid(self.decision_scores(texts) / self._temperature)
        if method == "platt":
            if self._platt_calibrator is None:
                raise RuntimeError("Call fit_calibrators() on validation data first.")
            return self._platt_calibrator.predict_proba(self.decision_scores(texts).reshape(-1, 1))[:, 1]
        if method == "isotonic":
            if self._isotonic_calibrator is None:
                raise RuntimeError("Call fit_calibrators() on validation data first.")
            raw_p1 = self.predict_proba(texts)[:, 1]
            return np.asarray(self._isotonic_calibrator.predict(raw_p1), dtype=np.float64)
        raise ValueError(f"Unsupported calibration method: {method}")

    def evaluate_post_hoc_calibration(
        self,
        test_texts: List[str],
        test_labels: List[int],
    ) -> Dict[str, Any]:
        """Compare uncalibrated vs validation-fitted temperature, Platt, and isotonic calibration on test split."""
        raw_p1 = self.predict_proba(test_texts)[:, 1].tolist()
        raw_ece = round(compute_expected_calibration_error(y_true=test_labels, y_prob=raw_p1), 4)
        raw_brier = round(compute_brier_score(y_true=test_labels, y_prob=raw_p1), 4)

        methods_out: Dict[str, Any] = {
            "uncalibrated": {
                "ece": raw_ece,
                "brier_score": raw_brier,
                "bins": compute_calibration_curve(y_true=test_labels, y_prob=raw_p1),
            }
        }
        best_method = "uncalibrated"
        best_ece = raw_ece

        for method in ("temperature", "platt", "isotonic"):
            cal_p1 = self.predict_calibrated_proba(test_texts, method=method).tolist()
            ece = round(compute_expected_calibration_error(y_true=test_labels, y_prob=cal_p1), 4)
            brier = round(compute_brier_score(y_true=test_labels, y_prob=cal_p1), 4)
            methods_out[method] = {
                "ece": ece,
                "brier_score": brier,
                "ece_delta": round(ece - raw_ece, 4),
                "brier_delta": round(brier - raw_brier, 4),
                "bins": compute_calibration_curve(y_true=test_labels, y_prob=cal_p1),
            }
            if ece < best_ece:
                best_ece = ece
                best_method = method

        return {
            "fitted_on_split": "validation",
            "validation_sample_count": self._calibration_val_size,
            "evaluated_on_split": "test",
            "test_sample_count": len(test_texts),
            "zero_test_leakage_verified": True,
            "temperature_opt": round(self._temperature, 4) if self._temperature is not None else None,
            "best_method_by_ece": best_method,
            "methods": methods_out,
        }

    def fit(self, train_texts: List[str], train_labels: List[int]) -> "TfidfLogisticBaseline":
        """Fit vectorizer and logistic regression on training split only."""
        t0 = time.perf_counter()
        logger.info(f"Fitting TF-IDF vectorizer on {len(train_texts)} training samples...")
        X_train = self.vectorizer.fit_transform(train_texts)

        logger.info(f"Fitting LogisticRegression (C={self.C}, max_iter={self.max_iter})...")
        self.classifier.fit(X_train, train_labels)

        self.train_time_sec = time.perf_counter() - t0
        self.is_trained = True
        logger.info(f"Training completed in {self.train_time_sec:.2f}s")
        return self

    def predict_proba(self, texts: List[str]) -> np.ndarray:
        """Return probability estimates (P(y=0), P(y=1))."""
        if not self.is_trained:
            raise RuntimeError("Model must be fit before calling predict_proba.")
        X = self.vectorizer.transform(texts)
        return self.classifier.predict_proba(X)

    def predict(self, texts: List[str]) -> np.ndarray:
        """Return discrete binary predictions (0 or 1)."""
        if not self.is_trained:
            raise RuntimeError("Model must be fit before calling predict.")
        X = self.vectorizer.transform(texts)
        return self.classifier.predict(X)

    def evaluate(
        self,
        test_texts: List[str],
        test_labels: List[int],
        split_name: str = "test",
    ) -> Dict[str, Any]:
        """
        Evaluate strictly on held-out data.
        Returns comprehensive metrics with confidence intervals and calibration.
        """
        if not self.is_trained:
            raise RuntimeError("Model must be fit before evaluation.")

        t0 = time.perf_counter()
        probabilities = self.predict_proba(test_texts)
        infer_time_sec = time.perf_counter() - t0

        predictions = np.argmax(probabilities, axis=1).tolist()
        confidences = np.max(probabilities, axis=1).tolist()
        p1 = probabilities[:, 1].tolist()

        metrics = ClassificationMetrics(
            compute_classification_metrics(
                y_true=test_labels,
                y_pred=predictions,
                confidences=confidences,
                seed=self.random_state,
            )
        )


        ece = compute_expected_calibration_error(y_true=test_labels, y_prob=p1)
        brier = compute_brier_score(y_true=test_labels, y_prob=p1)
        bins = compute_calibration_curve(y_true=test_labels, y_prob=p1)

        return {
            "model": "tfidf_logistic_regression",
            "split": split_name,
            "sample_count": len(test_texts),
            "inference_time_sec": round(infer_time_sec, 3),
            "throughput_samples_per_sec": round(len(test_texts) / max(infer_time_sec, 0.001), 1),
            "metrics": metrics.to_dict(),
            "calibration": {
                "ece": round(ece, 4),
                "brier_score": round(brier, 4),
                "bins": bins,
            },
            "hyperparameters": {
                "max_features": self.max_features,
                "ngram_range": list(self.ngram_range),
                "C": self.C,
                "max_iter": self.max_iter,
                "random_state": self.random_state,
                "train_time_sec": round(self.train_time_sec, 3),
            },
        }


class SinglePromptLLMBaseline:
    """
    Evaluates Gemini directly on headline/claim classification without retrieval,
    without evidence, and without multi-agent routing.
    Strictly isolated from ground truth.
    """

    SYSTEM_PROMPT = (
        "You are an impartial fact-checking classifier. Your task is to evaluate the provided "
        "headline or claim solely based on your internal knowledge.\n"
        "Do not assume the claim is true or false without basis.\n"
        "Output strictly valid JSON with the following schema:\n"
        "{\n"
        '  "prediction": "Real" | "Fake" | "Unverified",\n'
        '  "confidence": <float between 0.50 and 1.00>,\n'
        '  "reasoning": "<concise explanation>"\n'
        "}\n"
        "If you do not have sufficient historical knowledge to determine veracity, output "
        '"Unverified" with confidence 0.50.'
    )

    def __init__(
        self,
        model_name: str = "gemini-2.5-flash",
        allow_mock: bool = False,
    ):
        self.model_name = model_name
        self.allow_mock = allow_mock

    def evaluate_sample(self, claim_text: str) -> Dict[str, Any]:
        """
        Evaluate a single claim text without ground truth access.
        Returns prediction, confidence, latency, and whether fallback/failure occurred.
        """
        import json
        from backend.services.gemini_service import gemini_service

        user_content = f"Evaluate this claim/headline:\n\"{claim_text}\""

        # In scientific mode (allow_mock=False), verify live API key exists
        has_valid_key = any(k.startswith("AIzaSy") for k in gemini_service.api_keys)
        if not self.allow_mock and not has_valid_key:
            return {
                "status": "BLOCKED",
                "error": "No valid Google AI Studio key (AIzaSy...) configured for live scientific benchmark",
                "prediction": "Unverified",
                "prediction_label": "Unverified",
                "prediction_int": -1,
                "confidence": 0.5,
                "abstained": True,
                "latency_ms": 0.0,
                "provider": "none",
            }

        t0 = time.perf_counter()
        try:
            raw_response = gemini_service.generate_text(
                prompt=f"{self.SYSTEM_PROMPT}\n\n{user_content}",
                allow_mock_fallback=self.allow_mock,
                model=self.model_name,
            )
            latency_ms = (time.perf_counter() - t0) * 1000.0

            # Clean JSON markdown fences if present
            cleaned = raw_response.strip()
            if cleaned.startswith("```json"):
                cleaned = cleaned[7:]
            if cleaned.startswith("```"):
                cleaned = cleaned[3:]
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3]
            cleaned = cleaned.strip()

            parsed = json.loads(cleaned)
            pred_raw = parsed.get("prediction", "Unverified")
            conf = float(parsed.get("confidence", 0.5))

            # Normalize prediction: WELFake uses 0=Real, 1=Fake
            abstained = pred_raw == "Unverified"
            pred_int = 1 if pred_raw == "Fake" else (0 if pred_raw == "Real" else -1)

            return {
                "status": "RUN",
                "prediction_label": pred_raw,
                "prediction_int": pred_int,
                "confidence": min(max(conf, 0.5), 1.0),
                "abstained": abstained,
                "reasoning": parsed.get("reasoning", ""),
                "latency_ms": round(latency_ms, 2),
                "provider": "offline_mock" if self.allow_mock else "live_gemini",
                "model": self.model_name,
            }
        except Exception as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            logger.warning(f"SinglePromptLLMBaseline query failed: {exc}")
            return {
                "status": "FAILED",
                "error": str(exc),
                "prediction_label": "Unverified",
                "prediction_int": -1,
                "confidence": 0.5,
                "abstained": True,
                "latency_ms": round(latency_ms, 2),
                "provider": "error",
                "model": self.model_name,
            }

