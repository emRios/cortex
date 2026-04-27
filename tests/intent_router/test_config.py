"""Tests de constantes y rutas de config."""
from __future__ import annotations

from pathlib import Path

from src.intent_router import (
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


def test_scalar_constants():
    assert ABSTAIN_LABEL == "unknown"
    assert DEFAULT_THRESHOLD == 0.40
    assert DEFAULT_MARGIN == 0.20
    assert EMBEDDING_DIM == 1024
    assert MAX_LENGTH == 512
    assert RANDOM_STATE == 42
    assert TEST_SIZE == 0.2


def test_clf_kwargs():
    assert CLF_KWARGS["C"] == 1.0
    assert CLF_KWARGS["class_weight"] == "balanced"
    assert CLF_KWARGS["max_iter"] == 500
    assert CLF_KWARGS["solver"] == "lbfgs"
    assert CLF_KWARGS["random_state"] == RANDOM_STATE


def test_csv_path_is_absolute_and_under_data_dir():
    assert isinstance(CSV_PATH, Path)
    assert CSV_PATH.is_absolute()
    assert CSV_PATH.name == "utterances_bam_mora30.csv"
    assert CSV_PATH.parent.name == "data"


def test_model_dir_is_ubuntu_onnx_path():
    # Literal del doc; no se mueve.
    assert MODEL_DIR == "/opt/models/bge-m3-onnx"
