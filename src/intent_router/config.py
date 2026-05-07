"""Configuración compartida del intent router.

Reemplaza las constantes repetidas en tests/test_hybrid_tfidf_bge.py,
tests/test_abstention_tuning.py y tests/test_expansion_promesa_pago.py.
"""
from __future__ import annotations

import os
from pathlib import Path

# ===== Rutas =====
PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
DATA_DIR: Path = PROJECT_ROOT / "data"
MODELS_DIR: Path = PROJECT_ROOT / "models"
CSV_FILENAME: str = "utterances_bam_mora30.csv"
CSV_PATH: Path = DATA_DIR / CSV_FILENAME

# Ruta al modelo ONNX. Se resuelve desde CORTEX_ONNX_DIR si está definida;
# de lo contrario mantiene /opt/models/bge-m3-onnx como fallback retrocompatible.
MODEL_DIR: Path = Path(os.environ.get("CORTEX_ONNX_DIR") or "/opt/models/bge-m3-onnx")

# ===== Abstención =====
# Default elegido tras experimento 4 (abstention_tuning).
# El 0.60 inicial daba 61.8% de abstención — demasiado agresivo.
DEFAULT_THRESHOLD: float = 0.40
DEFAULT_MARGIN: float = 0.20
ABSTAIN_LABEL: str = "unknown"

# ===== Embeddings =====
EMBEDDING_DIM: int = 1024
MAX_LENGTH: int = 512

# ===== Reproducibilidad =====
RANDOM_STATE: int = 42
TEST_SIZE: float = 0.2

# ===== LogReg =====
CLF_KWARGS: dict = dict(
    C=1.0,
    class_weight="balanced",
    max_iter=500,
    solver="lbfgs",
    random_state=RANDOM_STATE,
)
