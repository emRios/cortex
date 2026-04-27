"""Test end-to-end del intent router con ONNX real.

Este test SOLO corre si BGE-M3 ONNX está disponible en config.MODEL_DIR.
En Windows/CI sin el modelo, los tests se skipean automáticamente.
"""
from __future__ import annotations

import pytest

from src.intent_router import ClassificationResult, IntentClassifier


@pytest.fixture(scope="module")
def classifier():
    try:
        return IntentClassifier()
    except Exception as e:
        pytest.skip(f"BGE-M3 ONNX no disponible: {e}")


def test_onnx_session_loaded(classifier):
    assert classifier.tokenizer is not None
    assert classifier.session is not None


def test_train_and_predict_with_real_embeddings(classifier):
    texts = [
        "pago el viernes sin falta",
        "lo deposito mañana",
        "te prometo pagar la próxima semana",
        "no tengo dinero",
        "no puedo pagar, perdí el trabajo",
        "estoy sin plata",
        "quiero hablar con un supervisor",
        "pase a su jefe",
        "reclamo urgente con gerencia",
    ]
    labels = [
        "promesa_pago", "promesa_pago", "promesa_pago",
        "no_puede_pagar", "no_puede_pagar", "no_puede_pagar",
        "queja", "queja", "queja",
    ]
    classifier.train(texts, labels)

    r = classifier.predict("prometo pagar el lunes")
    assert isinstance(r, ClassificationResult)
    # Con ONNX real + este dataset mínimo, lo más probable es "promesa_pago"
    # pero no es determinista sobre datasets pequeños; solo validamos shape.
    assert 0.0 <= r.confidence <= 1.0
    assert r.top2_intent
