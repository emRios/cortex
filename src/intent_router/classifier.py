"""IntentClassifier — orquesta embedder + TF-IDF + LogReg + abstención.

Interfaz única para el adapter GoldenBridge (análogo a IClassificationService
en .NET). Reemplaza la lógica de pipeline inline en los 3 scripts de experimento.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import joblib
import numpy as np
from sklearn.linear_model import LogisticRegression

from .abstention import apply_abstention
from .config import (
    ABSTAIN_LABEL,
    CLF_KWARGS,
    DEFAULT_MARGIN,
    DEFAULT_THRESHOLD,
    MODEL_DIR,
)
from .embedder import embed_batch, load_onnx
from .features import build_hybrid_features, build_tfidf
from .schemas import ClassificationResult

if TYPE_CHECKING:
    import onnxruntime as ort
    from sklearn.pipeline import FeatureUnion
    from transformers import PreTrainedTokenizerBase


BUNDLE_METADATA = "metadata.json"
BUNDLE_TFIDF = "tfidf.joblib"
BUNDLE_LOGREG = "logreg.joblib"
METADATA_VERSION = 1


class IntentClassifier:
    """Pipeline TF-IDF + BGE-M3 + LogReg + abstención tras una sola interfaz."""

    def __init__(
        self,
        model_dir: str = MODEL_DIR,
        threshold: float = DEFAULT_THRESHOLD,
        margin: float = DEFAULT_MARGIN,
        *,
        tokenizer: PreTrainedTokenizerBase | None = None,
        session: ort.InferenceSession | None = None,
    ) -> None:
        self.model_dir = model_dir
        self.threshold = threshold
        self.margin = margin
        if tokenizer is None or session is None:
            tokenizer, session = load_onnx(model_dir)
        self.tokenizer = tokenizer
        self.session = session
        self.tfidf: FeatureUnion | None = None
        self.clf: LogisticRegression | None = None

    # ----- training -----
    def train(self, texts: list[str], labels: list[str]) -> None:
        self.tfidf = build_tfidf()
        X_tfidf = self.tfidf.fit_transform(texts)
        X_emb = embed_batch(list(texts), self.tokenizer, self.session)
        X = build_hybrid_features(X_tfidf, X_emb)
        self.clf = LogisticRegression(**CLF_KWARGS)
        self.clf.fit(X, labels)

    # ----- inference -----
    def predict(self, text: str) -> ClassificationResult:
        return self.predict_batch([text])[0]

    def predict_batch(self, texts: list[str]) -> list[ClassificationResult]:
        probs = self._predict_proba(texts)
        classes = self.clf.classes_
        preds = classes[probs.argmax(axis=1)]

        _, _, _, abstain_mask, _, _ = apply_abstention(
            probs, preds, self.threshold, self.margin,
        )

        results: list[ClassificationResult] = []
        for i in range(len(texts)):
            p = probs[i]
            sorted_idx = np.argsort(p)[::-1]
            top1_idx, top2_idx = sorted_idx[0], sorted_idx[1]
            top1_conf = float(p[top1_idx])
            top2_conf = float(p[top2_idx])
            top1_label = str(classes[top1_idx])
            top2_label = str(classes[top2_idx])
            abstained = bool(abstain_mask[i])
            results.append(ClassificationResult(
                intent=ABSTAIN_LABEL if abstained else top1_label,
                confidence=top1_conf,
                margin=top1_conf - top2_conf,
                abstained=abstained,
                top2_intent=top2_label,
                top2_confidence=top2_conf,
            ))
        return results

    def _predict_proba(self, texts: list[str]) -> np.ndarray:
        X_tfidf = self.tfidf.transform(texts)
        X_emb = embed_batch(list(texts), self.tokenizer, self.session)
        X = build_hybrid_features(X_tfidf, X_emb)
        return self.clf.predict_proba(X)

    # ----- persistence -----
    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        joblib.dump(self.tfidf, path / BUNDLE_TFIDF)
        joblib.dump(self.clf, path / BUNDLE_LOGREG)
        metadata = {
            "version": METADATA_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "threshold": self.threshold,
            "margin": self.margin,
            "classes": [str(c) for c in self.clf.classes_],
            "clf_kwargs": dict(CLF_KWARGS),
        }
        (path / BUNDLE_METADATA).write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def load(self, path: str | Path) -> None:
        path = Path(path)
        self.tfidf = joblib.load(path / BUNDLE_TFIDF)
        self.clf = joblib.load(path / BUNDLE_LOGREG)
        metadata = json.loads((path / BUNDLE_METADATA).read_text(encoding="utf-8"))
        self.threshold = metadata["threshold"]
        self.margin = metadata["margin"]
