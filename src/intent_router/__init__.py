"""Intent router — clasificación de intents para GoldenBridge."""
from __future__ import annotations

from .abstention import apply_abstention
from .classifier import IntentClassifier
from .config import (
    ABSTAIN_LABEL,
    CLF_KWARGS,
    CSV_PATH,
    DEFAULT_MARGIN,
    DEFAULT_THRESHOLD,
    EMBEDDING_DIM,
    MAX_LENGTH,
    MODEL_DIR,
    RANDOM_STATE,
    TEST_SIZE,
)
from .embedder import embed_batch, load_onnx
from .features import build_hybrid_features, build_tfidf
from .schemas import ClassificationResult

__all__ = [
    "ABSTAIN_LABEL",
    "CLF_KWARGS",
    "CSV_PATH",
    "ClassificationResult",
    "DEFAULT_MARGIN",
    "DEFAULT_THRESHOLD",
    "EMBEDDING_DIM",
    "IntentClassifier",
    "MAX_LENGTH",
    "MODEL_DIR",
    "RANDOM_STATE",
    "TEST_SIZE",
    "apply_abstention",
    "build_hybrid_features",
    "build_tfidf",
    "embed_batch",
    "load_onnx",
]
