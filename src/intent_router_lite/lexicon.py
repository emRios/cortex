"""Léxicos semilla y modelo compilado del clasificador lite.

Las frases base provienen de los `system_prompt_modifier` de los YAML de
campaña de opción cerrada (p. ej. `test_admosa_repuestos_encuesta_v1.yaml`).
No es un modelo entrenado: es un diccionario auditable y editable por campaña.

Todo término se compara ya normalizado (minúsculas, sin acentos, sin
puntuación) — ver `normalize` (vive aquí para evitar el ciclo de imports
lexicon → classifier; diseño DISENO_LEXICO_DINAMICO_POR_CAMPANA §11 L1).

El modelo compilado (`CompiledCampaignLexicon`, `compile_lexicon`,
`BASE_LEXICON`) implementa §4 del diseño: value objects inmutables con regex
precompiladas (`re.escape`), fusión base ⊕ config de campaña, sin I/O.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Optional, Sequence


def normalize(text: str) -> str:
    """Minúsculas, sin acentos, sin puntuación, espacios colapsados."""
    t = text.lower().strip()
    t = "".join(
        c for c in unicodedata.normalize("NFD", t)
        if unicodedata.category(c) != "Mn"
    )
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()

# --- Afirmación / negación genéricas (compartidas por varios arquetipos) ---
AFIRMA = [
    "si", "sii", "sip", "claro", "correcto", "exacto", "exacta", "cabal",
    "asi es", "aja", "ok", "okay", "dale", "va", "esta bien", "de acuerdo",
    "confirmo", "afirmativo", "por supuesto", "efectivamente", "seguro",
    "hagamoslo", "proceda", "esta correcto", "muy bien",
]

NIEGA = [
    "no", "nop", "nope", "nunca", "jamas", "negativo",
]

# --- IDENTIDAD (SALUDO / ACLARACION_SALUDO) ---
# Fix 2b: un saludo CON enganche ("aló, buenas tardes", "hola, cuénteme") sí
# cuenta como confirmación — el dato real ADMOSA lo confirma, aunque la tabla
# resumen los marcara ambiguos. Por eso los saludos van aquí.
# Fix replay: "soy" exige "soy yo" (el "soy" suelto matcheaba "soy un
# asistente de llamadas" del buzón).
IDENT_CONFIRMA = AFIRMA + [
    "soy yo", "si soy", "con el habla", "con ella habla", "el habla", "ella habla",
    "le escucho", "escucho", "digame", "cuenteme", "cuentame", "adelante",
    "a la orden", "yo le atiendo", "atiendo", "habla", "aca es", "aqui es",
    "alo", "hola", "buenas", "buenos dias", "buenas tardes", "buenas noches",
    # El YAML los define como confirma (persona enganchada que deja continuar).
    "quien lo busca", "con quien tengo el gusto", "en que le puedo servir",
    "como le puedo ayudar",
]
IDENT_NIEGA = [
    "equivocado", "no lo conozco", "no soy", "no vive", "no es esa",
    "no es el", "no esta", "nadie", "numero equivocado", "no corresponde",
    "no soy yo", "aqui no vive", "desconocido",
    # Fix replay: fugas de buzón/tercero que llegan con texto (el detector
    # upstream no las atrapó): mensajes de contestadora u operadora.
    "no le pertenece", "soy un asistente", "estoy grabando", "deje su mensaje",
    "despues del tono", "buzon de voz", "casilla de mensajes",
]
# Contra-preguntas de origen: el cliente pide contexto antes de confirmar
# ("¿de dónde?", "¿quién llama?"). Mapean a respuesta_ambigua — el YAML ya
# maneja ese turno (ACLARACION_SALUDO re-explica de dónde llaman).
# Nota: "¿quién lo busca?" / "¿con quién tengo el gusto?" NO van aquí — el
# YAML los define como confirma_identidad (persona enganchada).
IDENT_CONTRAPREGUNTA = [
    "de donde", "de parte de quien", "quien llama", "quien me llama",
    "de que empresa", "de donde llama", "que numero es",
]

# --- Canal de la llamada (audio), NO contenido de la encuesta ---
# Guard: si la valoración es sobre el teléfono ("se oye mal"), abstenerse —
# grabarla como calificación contaminaría la encuesta. Términos normalizados.
CANAL_LLAMADA = [
    "no le escucho", "no lo escucho", "no la escucho", "no se escucha",
    "se escucha mal", "se oye mal", "no se oye", "se corta", "esta cortando",
    "mala senal", "la senal esta", "la comunicacion esta mala",
    "la comunicacion esta muy mala", "la llamada esta mala",
    "la llamada se escucha", "problemas con la llamada",
]

# --- ACEPTACION (MOTIVO_LLAMADA / ACLARACION_MOTIVO) ---
ACEPTA = AFIRMA + [
    "le escucho", "digame", "cuenteme", "cuentame", "a la orden",
    "claro que si", "no hay problema",
]
RECHAZA = [
    "no puedo", "estoy ocupado", "estoy ocupada", "ocupado", "ocupada",
    "no tengo tiempo", "no me interesa", "no necesito", "no deseo", "no quiero",
    "no gracias", "mejor no", "ahora no", "otro momento",
]

# --- SI/NO (P6, P9) ---
SINO_SI = AFIRMA + ["asi es"]
SINO_NO = ["no", "aun no", "todavia no", "no me", "esta mal", "no es",
           "no corresponde", "incorrecto", "revise", "reviselo"]

# --- ESCALA 1-5 (P1-P5, P7, P8). Orden: específicos antes que genéricos. ---
# El valor es el label enum tal cual lo espera el YAML (`extracted`).
ESCALA = [
    ("Muy malo", ["muy malo", "muy mala", "pesimo", "pesima", "terrible", "horrible"]),
    ("Muy bueno", ["muy bueno", "muy buena", "excelente", "genial", "muy bien",
                   "buenisimo", "perfecto"]),
    ("Regular", ["regular", "mas o menos", "normal", "ahi va", "ni bien ni mal",
                 "ni fu ni fa"]),
    ("Bueno", ["bueno", "buena", "bien", "aceptable"]),
    ("Malo", ["malo", "mala", "deficiente", "mal"]),
]
# Polaridad de cada nivel para mapear a transición respuesta_positiva/negativa.
ESCALA_POSITIVA = {"Muy bueno", "Bueno"}
ESCALA_NEGATIVA = {"Regular", "Malo", "Muy malo"}

# --- CONFORMIDAD (P9 costo/factura en taller: conforme/no_conforme) ---
# Polaridad + léxico de precio. La disconformidad (negación/queja de precio)
# domina, igual que en sino.
NO_CONFORME = [
    "no conforme", "no estoy de acuerdo", "no de acuerdo", "no me parece",
    "alto", "elevado", "caro", "carisimo", "excesivo", "muy caro",
    "un poco alto", "algo alto", "algo elevado", "inconveniente",
    "malo", "mala", "mucho", "demasiado",
]
CONFORME = AFIRMA + [
    "conforme", "de acuerdo", "justo", "razonable", "me parece bien",
    "todo bien", "accesible", "barato", "economico",
]

# --- COMENTARIO (COMENTARIOS_FINALES_*) ---
# Fix 2c: marcadores FUERTES de "sin comentario" — válidos aunque la frase sea
# larga ("...ninguna sugerencia nada más").
NO_COMENTARIO_FUERTE = [
    "ninguna", "ninguno", "ningun", "nada mas", "nada que", "ninguna sugerencia",
    "ninguna queja", "ningun comentario", "no tengo comentarios", "no tengo nada",
    "por el momento no", "de momento no",
]
# Marcadores débiles: solo cuentan en respuestas cortas (evita falsos positivos
# con quejas que contienen "no"/"nada" incidental).
SIN_COMENTARIO = [
    "no", "nada", "todo bien", "asi esta bien", "no gracias", "esta bien asi",
]


# ---------------------------------------------------------------------------
# Modelo compilado (diseño §4). Value objects inmutables; las listas de arriba
# son la semilla del BASE_LEXICON. Las reglas del classifier siguen leyendo
# las listas crudas hasta el paso 2 (LiteClassificationContext).
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CompiledPhrase:
    raw: str                 # como la escribió el usuario
    normalized: str          # normalize(): minúsculas, sin acentos, sin puntuación
    pattern: re.Pattern      # re.compile(rf"\b{re.escape(normalized)}\b")
    token_count: int
    char_count: int


def _compile_phrase(raw: str) -> CompiledPhrase:
    norm = normalize(raw)
    return CompiledPhrase(
        raw=raw,
        normalized=norm,
        pattern=re.compile(rf"\b{re.escape(norm)}\b"),
        token_count=len(norm.split()),
        char_count=len(norm),
    )


def _compile_phrases(raws: Iterable[str]) -> tuple[CompiledPhrase, ...]:
    return tuple(_compile_phrase(r) for r in raws)


@dataclass(frozen=True)
class CompiledStandardLexicon:
    """Reglas especializadas de encuesta (las listas semilla de este módulo,
    con overrides `generic` afirma/niega ya aplicados)."""
    afirma: tuple[CompiledPhrase, ...]
    niega: tuple[CompiledPhrase, ...]
    ident_confirma: tuple[CompiledPhrase, ...]
    ident_niega: tuple[CompiledPhrase, ...]
    ident_contrapregunta: tuple[CompiledPhrase, ...]
    acepta: tuple[CompiledPhrase, ...]
    rechaza: tuple[CompiledPhrase, ...]
    sino_si: tuple[CompiledPhrase, ...]
    sino_no: tuple[CompiledPhrase, ...]
    escala: tuple[tuple[str, tuple[CompiledPhrase, ...]], ...]
    escala_positiva: frozenset[str]
    escala_negativa: frozenset[str]
    conforme: tuple[CompiledPhrase, ...]
    no_conforme: tuple[CompiledPhrase, ...]
    no_comentario_fuerte: tuple[CompiledPhrase, ...]
    sin_comentario: tuple[CompiledPhrase, ...]
    channel_guards: tuple[CompiledPhrase, ...]   # CANAL_LLAMADA — global, no editable


@dataclass(frozen=True)
class CompiledGenericLexicon:
    """Intents arbitrarios definidos por la campaña (matcher genérico)."""
    intents: Mapping[str, tuple[CompiledPhrase, ...]]   # MappingProxyType


@dataclass(frozen=True)
class CompiledCampaignLexicon:
    schema_version: int
    content_sha256: str      # sha256 del bloque lexicon canónico — identidad del contenido
    standard: CompiledStandardLexicon
    generic: CompiledGenericLexicon
    state_intents: Mapping[str, Mapping[str, tuple[CompiledPhrase, ...]]]  # {} en L1

    def phrases_for(
        self, state: str, candidates: frozenset[str]
    ) -> Mapping[str, tuple[CompiledPhrase, ...]]:
        """Frases del matcher genérico para los candidatos: generic.intents
        filtrado ⊕ state_intents[state] (L2). Solo lookup; nunca recompila."""
        merged: dict[str, tuple[CompiledPhrase, ...]] = {
            intent: phrases
            for intent, phrases in self.generic.intents.items()
            if intent in candidates
        }
        for intent, phrases in self.state_intents.get(state, {}).items():
            if intent in candidates:
                merged[intent] = merged.get(intent, ()) + phrases
        return merged


def canonical_json(config: Mapping[str, Any] | None) -> str:
    """JSON canónico del bloque `lexicon` (mismo estilo que `_snapshot_sha256`
    en release_coordinator). Base de `content_sha256` y del pinning en GB."""
    return json.dumps(config or {}, sort_keys=True, separators=(",", ":"))


def _apply_overrides(
    base: Sequence[str], override: Optional[Mapping[str, Any]]
) -> list[str]:
    """add/remove del bloque `generic` sobre una lista semilla, comparando
    frases normalizadas."""
    if not override:
        return list(base)
    removed = {normalize(p) for p in override.get("remove") or ()}
    merged = [p for p in base if normalize(p) not in removed]
    present = {normalize(p) for p in merged}
    for p in override.get("add") or ():
        if normalize(p) not in present:
            merged.append(p)
            present.add(normalize(p))
    return merged


def _compile_standard(generic_overrides: Mapping[str, Any]) -> CompiledStandardLexicon:
    return CompiledStandardLexicon(
        afirma=_compile_phrases(_apply_overrides(AFIRMA, generic_overrides.get("afirma"))),
        niega=_compile_phrases(_apply_overrides(NIEGA, generic_overrides.get("niega"))),
        ident_confirma=_compile_phrases(IDENT_CONFIRMA),
        ident_niega=_compile_phrases(IDENT_NIEGA),
        ident_contrapregunta=_compile_phrases(IDENT_CONTRAPREGUNTA),
        acepta=_compile_phrases(ACEPTA),
        rechaza=_compile_phrases(RECHAZA),
        sino_si=_compile_phrases(SINO_SI),
        sino_no=_compile_phrases(SINO_NO),
        escala=tuple((nivel, _compile_phrases(ts)) for nivel, ts in ESCALA),
        escala_positiva=frozenset(ESCALA_POSITIVA),
        escala_negativa=frozenset(ESCALA_NEGATIVA),
        conforme=_compile_phrases(CONFORME),
        no_conforme=_compile_phrases(NO_CONFORME),
        no_comentario_fuerte=_compile_phrases(NO_COMENTARIO_FUERTE),
        sin_comentario=_compile_phrases(SIN_COMENTARIO),
        channel_guards=_compile_phrases(CANAL_LLAMADA),
    )


# Estándar base precompilado UNA sola vez. Se reutiliza cuando la campaña no trae
# bloque `generic` (el caso común: solo agrega `intents`), evitando recompilar los
# ~250 regex del léxico estándar por cada versión de contenido —y el thrash de la
# caché global de `re`. Solo se recompila el estándar cuando hay overrides `generic`.
_BASE_STANDARD: CompiledStandardLexicon = _compile_standard({})


def compile_lexicon(
    config: dict | str | None, *, schema_version: int = 1
) -> CompiledCampaignLexicon:
    """Fusión base + config de campaña (bloque `lexicon` del YAML).

    Acepta el dict o el JSON canónico pineado (str). Sin I/O (ni DB, ni
    filesystem, ni red); determinista y acotada. La caché por
    `LexiconCacheKey` es responsabilidad del registry (paso 3) — esta función
    NUNCA debe llamarse en hits. La validación semántica del bloque (§9) es
    responsabilidad de `prepare()`, no de la compilación.
    """
    parsed: Mapping[str, Any]
    if config is None:
        parsed = {}
    elif isinstance(config, str):
        parsed = json.loads(config) or {}
    else:
        parsed = config
    content_sha256 = hashlib.sha256(
        canonical_json(parsed).encode("utf-8")
    ).hexdigest()
    intents = MappingProxyType({
        intent: _compile_phrases(spec.get("phrases") or ())
        for intent, spec in (parsed.get("intents") or {}).items()
    })
    generic = parsed.get("generic") or {}
    return CompiledCampaignLexicon(
        schema_version=schema_version,
        content_sha256=content_sha256,
        # Sin overrides `generic` → reusa el estándar precompilado (caso común).
        standard=_compile_standard(generic) if generic else _BASE_STANDARD,
        generic=CompiledGenericLexicon(intents=intents),
        state_intents=MappingProxyType({}),   # by_state no existe en L1 (§3)
    )


# standard = listas semilla de este módulo; generic vacío; sha fijo del base.
BASE_LEXICON: CompiledCampaignLexicon = compile_lexicon(None)
