"""Fixtures compartidas para los tests unitarios del intent router."""
from __future__ import annotations

import numpy as np
import pytest


@pytest.fixture
def fake_embed_batch():
    """Embed determinista por hash del texto. Ignora tokenizer/session."""
    def _fake(texts, tokenizer, session, dim=1024):
        vecs = np.zeros((len(texts), dim), dtype=np.float32)
        for i, t in enumerate(texts):
            h = abs(hash(t)) % (2**31)
            v = np.random.default_rng(h).normal(0, 1, dim).astype(np.float32)
            vecs[i] = v / (np.linalg.norm(v) + 1e-9)
        return vecs
    return _fake


@pytest.fixture
def patch_embed_batch(monkeypatch, fake_embed_batch):
    """Monkeypatch embed_batch en el namespace del classifier."""
    monkeypatch.setattr(
        "src.intent_router.classifier.embed_batch", fake_embed_batch,
    )
    return fake_embed_batch


@pytest.fixture
def simple_dataset():
    """Dataset mínimo: 3 clases × 3 ejemplos con vocabulario separable."""
    texts = [
        "pago mañana pagar pronto",
        "pago efectivo transferencia depositar",
        "pagar el dia viernes",
        "no puedo pagar sin dinero",
        "no tengo plata para pagar",
        "dificil situación económica",
        "quiero queja reclamar supervisor",
        "pase supervisor reclamo jefe",
        "quiero hablar supervisor urgente",
    ]
    labels = [
        "promesa_pago", "promesa_pago", "promesa_pago",
        "no_puede_pagar", "no_puede_pagar", "no_puede_pagar",
        "queja", "queja", "queja",
    ]
    return texts, labels
