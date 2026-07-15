"""Clasificador lite de opción cerrada, condicionado al arquetipo de turno.

Alternativa sin modelo a `intent_router.IntentClassifier` para campañas de
respuesta cerrada (encuestas, confirmaciones). Determinista, auditable y de
latencia despreciable — no carga bundle ONNX ni embeddings.

`LiteResult` es el resultado INTERNO del módulo: `router_intent` contiene la
clave de transición del FSM (p.ej. "respuesta_positiva"), NO el estado destino.
Solo el adapter canónico (`IntentClassifierAdapter`) construye el `RouterResult`
público resolviendo `transitions.get(router_intent)`. El módulo NO importa de
otros componentes (autocontenido, como `intent_router`).

El clasificador es *condicionado al estado*: el arquetipo (qué se preguntó)
determina qué reglas aplican. El arquetipo se puede inferir del set de
transiciones del estado en el YAML — ver `infer_archetype`.
"""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from intent_router_lite import lexicon as lex


class Archetype(str, Enum):
    IDENTIDAD = "identidad"
    ACEPTACION = "aceptacion"
    SINO = "sino"
    ESCALA = "escala"
    CONFORMIDAD = "conformidad"
    COMENTARIO = "comentario"


@dataclass(frozen=True)
class LiteResult:
    """Resultado inmutable interno del clasificador lite.

    Semántica de campos (NO confundir con `RouterResult`):
    - `intent`: significado detallado (p.ej. "Muy bueno", "confirma_identidad").
    - `router_intent`: clave del dict `transitions` del estado (p.ej.
      "respuesta_positiva"). El estado destino lo resuelve el adapter canónico
      con `transitions.get(router_intent)`.
    """
    intent: Optional[str] = None
    router_intent: Optional[str] = None
    confidence: float = 0.0
    extracted: Optional[dict[str, Any]] = None
    latency_ms: float = 0.0


# Confianzas fijas por tipo de acierto (regla, no probabilidad de modelo).
_CONF_FUERTE = 0.95   # término específico del arquetipo
_CONF_GENERICA = 0.80  # afirmación/negación genérica
_CONF_AMBIGUA = 0.0


def normalize(text: str) -> str:
    """Minúsculas, sin acentos, sin puntuación, espacios colapsados."""
    t = text.lower().strip()
    t = "".join(
        c for c in unicodedata.normalize("NFD", t)
        if unicodedata.category(c) != "Mn"
    )
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _has(text: str, patterns) -> bool:
    return any(re.search(rf"\b{p}\b", text) for p in patterns)


# Fix 2a: "no le escucho / no se escucha" es queja de audio, NO negación.
# Se elimina del texto antes de buscar negación en aceptación.
_QUEJA_AUDIO = re.compile(r"\bno\s+(le\s+|lo\s+|la\s+|se\s+)?(escuch\w*|oig\w*|oye\w*)\b")


def _sin_queja_audio(t: str) -> str:
    return _QUEJA_AUDIO.sub(" ", t)


# --- Reglas por arquetipo. Cada una retorna (intent, transition, extracted, conf). ---

def _clasificar_identidad(t: str):
    confirma = _has(t, lex.IDENT_CONFIRMA)
    if _has(t, lex.IDENT_NIEGA):
        return "no_es_persona", "no_es_persona", None, _CONF_FUERTE
    # Contra-pregunta de origen ("¿de dónde llama?"): pide contexto antes de
    # confirmar. El YAML ya maneja este turno (respuesta_ambigua →
    # ACLARACION_SALUDO re-explica de dónde llaman), así que se resuelve
    # determinista, con confianza sobre el threshold.
    if _has(t, lex.IDENT_CONTRAPREGUNTA):
        return "contrapregunta", "respuesta_ambigua", None, _CONF_GENERICA
    # Fix 2b: un "no" inicial sin señal de confirmación = no es la persona
    # (responde "no" a "¿es usted X?").
    if (t == "no" or t.startswith("no ")) and not confirma:
        return "no_es_persona", "no_es_persona", None, _CONF_GENERICA
    if confirma:
        return "confirma_identidad", "confirma_identidad", None, _CONF_GENERICA
    return "ambigua", "respuesta_ambigua", None, _CONF_AMBIGUA


def _clasificar_aceptacion(t: str):
    # Afirmación fuerte anula un "no" incidental ("no hay problema, claro").
    if _has(t, ["claro que si", "no hay problema"]):
        return "acepta", "acepta", None, _CONF_FUERTE
    # Fix 2a: ignora la queja de audio ("no le escucho") al buscar negación.
    t_neg = _sin_queja_audio(t)
    # Cualquier negación (incl. "no" en cualquier posición) domina: en un turno
    # de permiso, la negación pesa más que un afirmativo genérico incidental.
    if _has(t_neg, lex.NIEGA) or _has(t_neg, lex.RECHAZA):
        return "rechaza", "rechaza", None, _CONF_FUERTE
    if _has(t, lex.ACEPTA):
        return "acepta", "acepta", None, _CONF_GENERICA
    return "ambigua", "respuesta_ambigua", None, _CONF_AMBIGUA


def _clasificar_sino(t: str):
    neg = _has(t, lex.SINO_NO) or t == "no" or t.startswith("no ")
    pos = _has(t, lex.SINO_SI)
    if neg and not (pos and not t.startswith("no")):
        return "no", "respuesta_no", None, _CONF_GENERICA
    if pos:
        return "si", "respuesta_si", None, _CONF_GENERICA
    return "ambigua", None, None, _CONF_AMBIGUA


def _clasificar_escala(t: str):
    # Guard de canal: "la comunicación está muy mala" habla del TELÉFONO, no
    # de la encuesta — grabarlo como calificación contaminaría el dato. Se
    # abstiene y el re-prompt/LLM maneja el turno.
    if _has(t, lex.CANAL_LLAMADA):
        return "ambigua", None, None, _CONF_AMBIGUA
    for nivel, terminos in lex.ESCALA:
        if _has(t, terminos):
            transicion = (
                "respuesta_positiva" if nivel in lex.ESCALA_POSITIVA
                else "respuesta_negativa"
            )
            return nivel, transicion, {"nivel": nivel}, _CONF_FUERTE
    # "sí"/"no" sin nivel = colapso: el estado necesita re-preguntar.
    return "ambigua", None, None, _CONF_AMBIGUA


def _clasificar_conformidad(t: str):
    # Disconformidad (queja de precio / negación) domina, como en sino.
    if _has(t, lex.NO_CONFORME) or t == "no" or t.startswith("no "):
        return "no_conforme", "no_conforme", None, _CONF_FUERTE
    if _has(t, lex.CONFORME):
        return "conforme", "conforme", None, _CONF_GENERICA
    return "ambigua", None, None, _CONF_AMBIGUA


def _clasificar_comentario(t: str):
    palabras = len(t.split())
    # Fix 2c: marcador fuerte de "sin comentario" vale aun en frase larga.
    if _has(t, lex.NO_COMENTARIO_FUERTE):
        return "no_tiene_comentarios", "no_tiene_comentarios", None, _CONF_GENERICA
    if _has(t, lex.SIN_COMENTARIO) and palabras <= 5:
        return "no_tiene_comentarios", "no_tiene_comentarios", None, _CONF_GENERICA
    if palabras >= 3:
        return "respuesta_obtenida", "respuesta_obtenida", {"comentario": t}, _CONF_GENERICA
    return "ambigua", None, None, _CONF_AMBIGUA


_REGLAS = {
    Archetype.IDENTIDAD: _clasificar_identidad,
    Archetype.ACEPTACION: _clasificar_aceptacion,
    Archetype.SINO: _clasificar_sino,
    Archetype.ESCALA: _clasificar_escala,
    Archetype.CONFORMIDAD: _clasificar_conformidad,
    Archetype.COMENTARIO: _clasificar_comentario,
}

# Firma de transiciones (del YAML) -> arquetipo. Permite que el runtime elija
# el arquetipo a partir del estado sin cablearlo a mano.
_FIRMA_ARQUETIPO = [
    ({"confirma_identidad", "no_es_persona"}, Archetype.IDENTIDAD),
    ({"acepta", "rechaza"}, Archetype.ACEPTACION),
    ({"conforme", "no_conforme"}, Archetype.CONFORMIDAD),
    ({"respuesta_positiva", "respuesta_negativa"}, Archetype.ESCALA),
    ({"respuesta_si", "respuesta_no"}, Archetype.SINO),
    ({"respuesta_obtenida", "no_tiene_comentarios"}, Archetype.COMENTARIO),
]


def infer_archetype(transition_keys, field_names=()) -> Optional[Archetype]:
    """Deriva el arquetipo de un estado del YAML.

    Usa el nombre del `extract_field` para comentario (señal más robusta que la
    transición, que varía por campaña: p.ej. motos usa un único
    `respuesta_positiva` que colisionaría con escala), y la firma de
    transiciones para el resto.
    """
    keys = set(transition_keys)
    fields = " ".join(field_names).lower()
    if any(k in fields for k in ("comentario", "queja", "sugerencia")):
        return Archetype.COMENTARIO
    for firma, arq in _FIRMA_ARQUETIPO:
        if firma & keys:
            return arq
    return None


class LiteClassifier:
    """Clasificador de opción cerrada condicionado al arquetipo.

    Sin estado ni modelo: se puede compartir entre turnos/hilos. `predict`
    exige el arquetipo del turno (el estado del flujo lo determina).
    """

    def predict(self, text: str, archetype: Archetype) -> LiteResult:
        start = time.perf_counter()
        if not text or not text.strip():
            return LiteResult(intent=None, confidence=0.0,
                              latency_ms=(time.perf_counter() - start) * 1000)
        t = normalize(text)
        intent, router_intent, extracted, conf = _REGLAS[archetype](t)
        return LiteResult(
            intent=intent,
            router_intent=router_intent,
            confidence=conf,
            extracted=extracted,
            latency_ms=(time.perf_counter() - start) * 1000,
        )
