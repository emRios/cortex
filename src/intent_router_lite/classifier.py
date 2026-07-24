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
transiciones del estado en el YAML — ver `infer_archetype`. Si el arquetipo no
resuelve (o el estado no tiene arquetipo), corre el matcher genérico sobre el
léxico dinámico del contexto (diseño §6); sin coincidencia, se abstiene.

`predict` recibe un `LiteClassificationContext` inmutable (diseño §4): el
texto, el estado, los candidatos (claves de transición) y el léxico compilado
de la campaña (`BASE_LEXICON` si la campaña no define nada).
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

from intent_router_lite.lexicon import (
    CompiledCampaignLexicon,
    CompiledPhrase,
    CompiledStandardLexicon,
    _compile_phrases,
    normalize,
)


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


@dataclass(frozen=True)
class LiteClassificationContext:
    """Contexto inmutable de un turno (diseño §4, hallazgo 2).

    `transition_keys` son los candidatos del estado (solo locales en L1);
    `archetype` es None para estados sin arquetipo conocido; `lexicon` es el
    léxico compilado de la campaña (`BASE_LEXICON` si no define ninguno).
    """
    text: str
    current_state: str
    transition_keys: tuple[str, ...]
    archetype: Optional[Archetype]
    lexicon: CompiledCampaignLexicon
    extract_fields: tuple = ()


@dataclass(frozen=True)
class PhraseMatch:
    """Coincidencia del matcher genérico (diseño §4, hallazgo 7)."""
    intent: str
    phrase: CompiledPhrase


# Confianzas fijas por tipo de acierto (regla, no probabilidad de modelo).
_CONF_FUERTE = 0.95   # término específico del arquetipo
_CONF_GENERICA = 0.80  # afirmación/negación genérica
_CONF_AMBIGUA = 0.0


def _has(text: str, phrases: tuple[CompiledPhrase, ...]) -> bool:
    return any(p.pattern.search(text) for p in phrases)


# Fix 2a: "no le escucho / no se escucha" es queja de audio, NO negación.
# Se elimina del texto antes de buscar negación en aceptación.
_QUEJA_AUDIO = re.compile(r"\bno\s+(le\s+|lo\s+|la\s+|se\s+)?(escuch\w*|oig\w*|oye\w*)\b")


def _sin_queja_audio(t: str) -> str:
    return _QUEJA_AUDIO.sub(" ", t)


# --- Reglas por arquetipo. Cada una recibe el texto normalizado y el léxico
# estándar compilado del contexto; retorna (intent, transition, extracted, conf). ---

# Afirmación fuerte de aceptación: semántica de la regla (anula un "no"
# incidental), no editable por campaña — por eso se compila aquí, no en el
# léxico dinámico.
_ACEPTA_FUERTE = _compile_phrases(("claro que si", "no hay problema"))


def _clasificar_identidad(t: str, std: CompiledStandardLexicon):
    confirma = _has(t, std.ident_confirma)
    if _has(t, std.ident_niega):
        return "no_es_persona", "no_es_persona", None, _CONF_FUERTE
    # Contra-pregunta de origen ("¿de dónde llama?"): pide contexto antes de
    # confirmar. El YAML ya maneja este turno (respuesta_ambigua →
    # ACLARACION_SALUDO re-explica de dónde llaman), así que se resuelve
    # determinista, con confianza sobre el threshold.
    if _has(t, std.ident_contrapregunta):
        return "contrapregunta", "respuesta_ambigua", None, _CONF_GENERICA
    # Fix 2b: un "no" inicial sin señal de confirmación = no es la persona
    # (responde "no" a "¿es usted X?").
    if (t == "no" or t.startswith("no ")) and not confirma:
        return "no_es_persona", "no_es_persona", None, _CONF_GENERICA
    if confirma:
        return "confirma_identidad", "confirma_identidad", None, _CONF_GENERICA
    return "ambigua", "respuesta_ambigua", None, _CONF_AMBIGUA


def _clasificar_aceptacion(t: str, std: CompiledStandardLexicon):
    # Afirmación fuerte anula un "no" incidental ("no hay problema, claro").
    if _has(t, _ACEPTA_FUERTE):
        return "acepta", "acepta", None, _CONF_FUERTE
    # Fix 2a: ignora la queja de audio ("no le escucho") al buscar negación.
    t_neg = _sin_queja_audio(t)
    # Cualquier negación (incl. "no" en cualquier posición) domina: en un turno
    # de permiso, la negación pesa más que un afirmativo genérico incidental.
    if _has(t_neg, std.niega) or _has(t_neg, std.rechaza):
        return "rechaza", "rechaza", None, _CONF_FUERTE
    if _has(t, std.acepta):
        return "acepta", "acepta", None, _CONF_GENERICA
    return "ambigua", "respuesta_ambigua", None, _CONF_AMBIGUA


def _clasificar_sino(t: str, std: CompiledStandardLexicon):
    neg = _has(t, std.sino_no) or t == "no" or t.startswith("no ")
    pos = _has(t, std.sino_si)
    if neg and not (pos and not t.startswith("no")):
        return "no", "respuesta_no", None, _CONF_GENERICA
    if pos:
        return "si", "respuesta_si", None, _CONF_GENERICA
    return "ambigua", None, None, _CONF_AMBIGUA


def _clasificar_escala(t: str, std: CompiledStandardLexicon):
    # Guard de canal: "la comunicación está muy mala" habla del TELÉFONO, no
    # de la encuesta — grabarlo como calificación contaminaría el dato. Se
    # abstiene y el re-prompt/LLM maneja el turno.
    if _has(t, std.channel_guards):
        return "ambigua", None, None, _CONF_AMBIGUA
    for nivel, terminos in std.escala:
        if _has(t, terminos):
            transicion = (
                "respuesta_positiva" if nivel in std.escala_positiva
                else "respuesta_negativa"
            )
            return nivel, transicion, {"nivel": nivel}, _CONF_FUERTE
    # "sí"/"no" sin nivel = colapso: el estado necesita re-preguntar.
    return "ambigua", None, None, _CONF_AMBIGUA


def _clasificar_conformidad(t: str, std: CompiledStandardLexicon):
    # Disconformidad (queja de precio / negación) domina, como en sino.
    if _has(t, std.no_conforme) or t == "no" or t.startswith("no "):
        return "no_conforme", "no_conforme", None, _CONF_FUERTE
    if _has(t, std.conforme):
        return "conforme", "conforme", None, _CONF_GENERICA
    return "ambigua", None, None, _CONF_AMBIGUA


def _clasificar_comentario(t: str, std: CompiledStandardLexicon):
    palabras = len(t.split())
    # Fix 2c: marcador fuerte de "sin comentario" vale aun en frase larga.
    if _has(t, std.no_comentario_fuerte):
        return "no_tiene_comentarios", "no_tiene_comentarios", None, _CONF_GENERICA
    if _has(t, std.sin_comentario) and palabras <= 5:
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


def _match_generico(t: str, context: LiteClassificationContext) -> Optional[str]:
    """Matcher genérico sobre el léxico dinámico (diseño §6.3).

    Retorna la clave de transición ganadora o None (sin resolución). El guard
    de canal corre aquí, solo en el camino genérico: los arquetipos conservan
    su manejo interno actual (fix 2a en aceptación, guard propio en escala).
    """
    if _has(t, context.lexicon.standard.channel_guards):
        return None
    # L1: el matcher genérico no sabe producir `extracted`; transicionar sin
    # dato saltaría la extracción LLM (regla dura, diseño §8.2).
    if context.extract_fields:
        return None
    candidates = frozenset(context.transition_keys)
    phrase_map = context.lexicon.phrases_for(context.current_state, candidates)
    palabras = len(t.split())
    # Frases de 1 token solo en turnos cortos (≤3 palabras): alta tasa de
    # falsos positivos en frases largas (diseño §6.4, mismo espíritu que el
    # límite de SIN_COMENTARIO débil).
    matches = [
        PhraseMatch(intent, ph)
        for intent, phrases in phrase_map.items()
        for ph in phrases
        if (ph.token_count > 1 or palabras <= 3) and ph.pattern.search(t)
    ]
    if not matches:
        return None
    # Especificidad: token_count desc, luego char_count desc. Si el máximo
    # pertenece a un único intent gana; empate entre intents → abstención.
    top_key = max((m.phrase.token_count, m.phrase.char_count) for m in matches)
    ganadores = {
        m.intent for m in matches
        if (m.phrase.token_count, m.phrase.char_count) == top_key
    }
    if len(ganadores) == 1:
        return next(iter(ganadores))
    return None


class LiteClassifier:
    """Clasificador de opción cerrada condicionado al arquetipo.

    Stateless: una sola instancia compartida por todas las campañas (sin
    `set_lexicon()`, sin estado de campaña — el léxico viaja en el contexto).
    Prioridad de caminos (diseño §6): regla de arquetipo (con sus guards
    internos) → matcher genérico → abstención.
    """

    def predict(self, context: LiteClassificationContext) -> LiteResult:
        start = time.perf_counter()
        text = context.text
        if not text or not text.strip():
            return LiteResult(intent=None, confidence=0.0,
                              latency_ms=(time.perf_counter() - start) * 1000)
        t = normalize(text)
        intent, router_intent, extracted, conf = None, None, None, _CONF_AMBIGUA
        if context.archetype is not None:
            intent, router_intent, extracted, conf = _REGLAS[context.archetype](
                t, context.lexicon.standard
            )
            if conf > _CONF_AMBIGUA:
                return LiteResult(
                    intent=intent,
                    router_intent=router_intent,
                    confidence=conf,
                    extracted=extracted,
                    latency_ms=(time.perf_counter() - start) * 1000,
                )
        generico = _match_generico(t, context)
        if generico is not None:
            return LiteResult(
                intent=generico,
                router_intent=generico,
                confidence=_CONF_FUERTE,
                extracted=None,
                latency_ms=(time.perf_counter() - start) * 1000,
            )
        # Sin resolución: se preserva la forma ambigua de la regla (p.ej.
        # identidad retorna "ambigua"/"respuesta_ambigua") — con BASE_LEXICON
        # la salida es idéntica al comportamiento previo al matcher.
        return LiteResult(
            intent=intent,
            router_intent=router_intent,
            confidence=conf,
            extracted=extracted,
            latency_ms=(time.perf_counter() - start) * 1000,
        )
