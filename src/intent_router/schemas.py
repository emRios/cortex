"""Tipos de retorno del intent router.

Reemplaza los retornos tupla de predict_with_abstention/apply_abstention
en los 3 scripts de experimento.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ClassificationResult:
    intent: str
    confidence: float
    margin: float
    abstained: bool
    top2_intent: str
    top2_confidence: float
