"""Mapeo de resultados lite a los campos de extracción del YAML (Fase 2).

GB pasa en cada llamada el schema de los campos del estado
(`[{"name", "description", "type", "choices"?}]`, ver
websocket_server.py:2686-2697). Estas funciones convierten el intent del lite
al valor EXACTO que el YAML espera (`choices` con su casing) o al transcript
original (campos string). Regla dura: en un estado con extracción, o se
produce el valor o el lite se abstiene — nunca transicionar sin dato
(auditoría GB P3: transicionar saltaría la extracción LLM y el campo se
perdería).
"""
from __future__ import annotations

import re
from typing import Any, Optional, Sequence

from intent_router_lite.classifier import LiteResult
from intent_router_lite.lexicon import normalize

# Polaridad canónica para campos binarios (Si/No, Conforme/No conforme).
# Las claves están normalizadas (sin acentos, underscores → espacio).
_POSITIVE_INTENTS = frozenset({"si", "conforme"})
_NEGATIVE_INTENTS = frozenset({"no", "no conforme"})
_POSITIVE_CHOICES = frozenset({"si", "conforme"})
_NEGATIVE_CHOICES = frozenset({"no", "no conforme"})


def match_choice(text: str, choices: Sequence[str]) -> Optional[str]:
    """Matchea el texto contra los `choices` del enum por palabra completa.

    Retorna el choice EXACTO (casing del YAML) solo si el match es inequívoco:
    si varios choices matchean, gana el más específico únicamente cuando
    contiene a los demás ("muy bueno" ⊃ "bueno"); en cualquier otra
    ambigüedad retorna None (el turno se abstiene → LLM).

    Cubre enums sin arquetipo léxico propio, p.ej. PREGUNTA_10:
    "por ambos" → "Ambos", "la mano de obra" → "Mano de obra".
    """
    t = normalize(text)
    hits: list[tuple[str, str]] = []
    for choice in choices:
        cn = normalize(choice)
        if cn and re.search(rf"\b{re.escape(cn)}\b", t):
            hits.append((choice, cn))
    if not hits:
        return None
    hits.sort(key=lambda h: len(h[1]), reverse=True)
    top, top_norm = hits[0]
    if all(re.search(rf"\b{re.escape(hn)}\b", top_norm) for _, hn in hits[1:]):
        return top
    return None


def map_enum_value(intent: Optional[str], choices: Sequence[str]) -> Optional[str]:
    """Mapea el intent del lite al choice exacto del YAML.

    1) Match directo normalizado ("Muy bueno" ↔ "muy bueno").
    2) Polaridad binaria: si/conforme → choice positivo ("Si"),
       no/no_conforme → choice negativo ("No").
    """
    if intent is None:
        return None
    i = normalize(intent)
    for choice in choices:
        if normalize(choice) == i:
            return choice
    if i in _POSITIVE_INTENTS or i in _NEGATIVE_INTENTS:
        want_positive = i in _POSITIVE_INTENTS
        for choice in choices:
            cn = normalize(choice)
            if want_positive and cn in _POSITIVE_CHOICES:
                return choice
            if not want_positive and cn in _NEGATIVE_CHOICES:
                return choice
    return None


def build_extracted(
    lite: LiteResult,
    fields: Sequence[dict[str, Any]],
    transcript: str,
) -> tuple[Optional[dict[str, Any]], bool]:
    """Construye el dict `extracted` para RouterResult.

    Returns:
        (extracted, allow_transition):
        - Sin campos → (None, True): estados de identidad/aceptación.
        - Un campo enum → ({name: choice_exacto}, True) o (None, False) si
          el valor no mapea (abstención: nunca transicionar sin dato).
        - Un campo string (comentario) → transcript ORIGINAL (con acentos y
          puntuación, no el texto normalizado); `no_tiene_comentarios`
          transiciona sin dato (el campo queda legítimamente vacío).
        - Múltiples campos → (None, False): fuera de alcance, abstención.
    """
    if not fields:
        return None, True
    if len(fields) > 1:
        return None, False

    field = fields[0]
    name = field.get("name")
    if not name:
        return None, False

    if field.get("type") == "enum":
        choices = field.get("choices") or []
        value = map_enum_value(lite.intent, choices)
        if value is None:
            value = match_choice(transcript, choices)
        if value is None:
            return None, False
        return {name: value}, True

    # Campo string (comentario libre).
    if lite.router_intent == "no_tiene_comentarios":
        return None, True
    if lite.router_intent == "respuesta_obtenida":
        return {name: transcript.strip()}, True
    return None, False
