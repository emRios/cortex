"""Tests del modelo compilado de lexicon.py (L1 paso 1, diseño §4).

La retrocompatibilidad del refactor la prueba `test_characterization.py`;
aquí se cubre solo el API nuevo: `compile_lexicon`, `BASE_LEXICON` y
`phrases_for`.
"""
from __future__ import annotations

from intent_router_lite import lexicon as lex
from intent_router_lite.lexicon import BASE_LEXICON, canonical_json, compile_lexicon


def test_base_lexicon_compila_las_listas_semilla():
    std = BASE_LEXICON.standard
    assert [p.raw for p in std.afirma] == lex.AFIRMA
    assert [p.raw for p in std.niega] == lex.NIEGA
    assert [p.raw for p in std.channel_guards] == lex.CANAL_LLAMADA
    assert [nivel for nivel, _ in std.escala] == [nivel for nivel, _ in lex.ESCALA]
    assert std.escala_positiva == frozenset(lex.ESCALA_POSITIVA)
    assert std.escala_negativa == frozenset(lex.ESCALA_NEGATIVA)
    assert not BASE_LEXICON.generic.intents
    assert not BASE_LEXICON.state_intents


def test_compiled_phrase_normaliza_y_escapa():
    lx = compile_lexicon({"intents": {"objecion": {"phrases": ["¿está caro (mucho)?"]}}})
    (phrase,) = lx.generic.intents["objecion"]
    assert phrase.raw == "¿está caro (mucho)?"
    assert phrase.normalized == "esta caro mucho"
    assert phrase.pattern.search("si esta caro mucho senor")
    assert not phrase.pattern.search("esta carotida mucho")
    assert phrase.token_count == 3
    assert phrase.char_count == len("esta caro mucho")


def test_sha_igual_para_dict_y_json_canonico():
    cfg = {"intents": {"objecion": {"phrases": ["muy caro"]}}}
    por_dict = compile_lexicon(cfg)
    por_str = compile_lexicon(canonical_json(cfg))
    assert por_dict.content_sha256 == por_str.content_sha256
    assert por_dict.content_sha256 != BASE_LEXICON.content_sha256


def test_generic_add_remove_solo_toca_afirma_niega():
    lx = compile_lexicon({
        "generic": {
            "afirma": {"remove": ["va", "cabal"], "add": ["de una"]},
            "niega": {"add": ["que va"]},
        }
    })
    afirma = [p.raw for p in lx.standard.afirma]
    assert "va" not in afirma
    assert "cabal" not in afirma
    assert "de una" in afirma
    assert "que va" in [p.raw for p in lx.standard.niega]
    assert [p.raw for p in lx.standard.acepta] == \
        [p.raw for p in BASE_LEXICON.standard.acepta]


def test_phrases_for_filtra_por_candidatos():
    lx = compile_lexicon({
        "intents": {
            "objecion": {"phrases": ["muy caro"]},
            "acepta_escuchar": {"phrases": ["cuenteme"]},
        }
    })
    resultado = lx.phrases_for("MOTIVO_LLAMADA", frozenset({"objecion", "otro"}))
    assert set(resultado) == {"objecion"}
    assert lx.phrases_for("MOTIVO_LLAMADA", frozenset()) == {}
