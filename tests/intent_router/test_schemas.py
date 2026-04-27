"""Tests de ClassificationResult."""
from __future__ import annotations

import dataclasses

import pytest

from src.intent_router import ClassificationResult


def test_fields():
    r = ClassificationResult(
        intent="promesa_pago", confidence=0.85, margin=0.30,
        abstained=False, top2_intent="confirmacion_pago", top2_confidence=0.55,
    )
    assert r.intent == "promesa_pago"
    assert r.confidence == 0.85
    assert r.margin == 0.30
    assert r.abstained is False
    assert r.top2_intent == "confirmacion_pago"
    assert r.top2_confidence == 0.55


def test_is_frozen():
    r = ClassificationResult("x", 0.9, 0.1, False, "y", 0.8)
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.intent = "z"  # type: ignore[misc]


def test_equality_by_value():
    a = ClassificationResult("x", 0.9, 0.1, False, "y", 0.8)
    b = ClassificationResult("x", 0.9, 0.1, False, "y", 0.8)
    assert a == b
