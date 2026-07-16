"""Tests del matcher genérico (diseño §6; tests indispensables §12 #8 y #9).

El adapter todavía pasa BASE_LEXICON (generic vacío) — paso 2 del refactor L1.
El matcher se prueba en aislamiento construyendo un `LiteClassificationContext`
cuyo lexicon SÍ trae frases (`compile_lexicon({"intents": {...}})`); la
inyección del léxico por campaña end-to-end es el paso 3.
"""
from __future__ import annotations

from intent_router_lite import (
    BASE_LEXICON,
    LiteClassificationContext,
    LiteClassifier,
    compile_lexicon,
)

clf = LiteClassifier()

LEXICON = compile_lexicon({
    "intents": {
        "acepta": {"phrases": ["esta bien"]},
        "rechaza": {"phrases": ["no esta bien"]},
    }
})


def _ctx(text, *, lexicon=LEXICON, transition_keys=("acepta", "rechaza"),
         extract_fields=(), archetype=None):
    return LiteClassificationContext(
        text=text, current_state="PREGUNTA_X", transition_keys=transition_keys,
        archetype=archetype, lexicon=lexicon, extract_fields=extract_fields)


def test_gana_la_frase_mas_especifica():
    # "no está bien" matchea acepta:"esta bien" (2 tokens) y
    # rechaza:"no esta bien" (3 tokens) → gana la más específica (§6.6).
    r = clf.predict(_ctx("no está bien"))
    assert r.router_intent == "rechaza"
    assert r.intent == "rechaza"
    assert r.confidence == 0.95


def test_empate_de_especificidad_abstiene():
    # Dos frases de intents distintos con la MISMA especificidad
    # (2 tokens, 9 chars) matchean a la vez → abstención (§6.7).
    lex = compile_lexicon({"intents": {
        "a": {"phrases": ["me parece"]},
        "b": {"phrases": ["muy claro"]},
    }})
    r = clf.predict(_ctx("me parece muy claro", lexicon=lex,
                         transition_keys=("a", "b")))
    assert r.intent is None
    assert r.router_intent is None
    assert r.confidence == 0.0


def test_frase_un_token_solo_en_turno_corto():
    # Frase de 1 token: solo cuenta si el turno normalizado tiene ≤3
    # palabras (§6.4).
    lex = compile_lexicon({"intents": {"acepta": {"phrases": ["va"]}}})
    corto = clf.predict(_ctx("va pues", lexicon=lex, transition_keys=("acepta",)))
    assert corto.router_intent == "acepta"
    largo = clf.predict(_ctx("va a ser que mejor lo pensamos otro dia",
                             lexicon=lex, transition_keys=("acepta",)))
    assert largo.intent is None
    assert largo.confidence == 0.0


def test_extract_fields_abstiene():
    # §12 #9: el matcher genérico no sabe producir `extracted`; en estado con
    # extracción se abstiene aunque una frase matchee (§8.2).
    r = clf.predict(_ctx(
        "no está bien",
        extract_fields=({"name": "comentario", "type": "string"},),
    ))
    assert r.intent is None
    assert r.confidence == 0.0


def test_guard_de_canal_abstiene_en_camino_generico():
    # ⚠1: el guard de canal corre al inicio del camino genérico — una queja
    # de audio nunca resuelve por frase de campaña.
    lex = compile_lexicon({"intents": {"rechaza": {"phrases": ["se corta"]}}})
    r = clf.predict(_ctx("se corta la llamada", lexicon=lex,
                         transition_keys=("rechaza",)))
    assert r.intent is None
    assert r.confidence == 0.0


def test_solo_candidatos_del_estado():
    # Las frases se filtran por las claves de transición del estado (§6.3.1):
    # un intent fuera de los candidatos no matchea.
    r = clf.predict(_ctx("no está bien", transition_keys=("otra_cosa",)))
    assert r.intent is None
    assert r.confidence == 0.0


def test_base_lexicon_sin_frases_abstiene():
    # Campaña sin léxico (BASE_LEXICON, generic vacío) → comportamiento
    # actual exacto: intent arbitrario se abstiene → LLM.
    r = clf.predict(_ctx("no está bien", lexicon=BASE_LEXICON))
    assert r.intent is None
    assert r.confidence == 0.0
