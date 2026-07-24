"""Suite de validación del clasificador lite.

Dos frentes:
1. Frases cortas típicas (tabla real de la campaña): asserts exactos.
2. Subset de dataset_intents_contact_center_gt_v3.csv que solapa con los
   arquetipos: umbrales de accuracy sobre casos DECIDIDOS (no ambiguos).

v3 es de ventas/cobranza (monólogos largos) — es un test MÁS difícil que el
tráfico real de encuesta, por eso los umbrales de "decididos" son la métrica
válida, no el accuracy global.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from intent_router_lite import (
    BASE_LEXICON,
    Archetype,
    LiteClassificationContext,
    LiteClassifier,
    infer_archetype,
)

CSV = Path(__file__).resolve().parents[2] / "data" / "dataset_intents_contact_center_gt_v3.csv"

clf = LiteClassifier()


def _predict(text, archetype):
    """Equivalente al `predict(text, archetype)` previo al paso 2: context con
    BASE_LEXICON (generic vacío) — solo corre el camino de arquetipo."""
    return clf.predict(LiteClassificationContext(
        text=text, current_state="", transition_keys=(),
        archetype=archetype, lexicon=BASE_LEXICON))


# --------------------------------------------------------------------------
# 1. Frases cortas típicas de la campaña (tabla real)
# --------------------------------------------------------------------------
@pytest.mark.parametrize("text,esperado", [
    ("así es", "confirma_identidad"),
    ("sí así es", "confirma_identidad"),
    ("sí dígame", "confirma_identidad"),
    ("aló sí", "confirma_identidad"),
    ("número equivocado", "no_es_persona"),
    ("no lo conozco", "no_es_persona"),
])
def test_identidad_frases_cortas(text, esperado):
    assert _predict(text, Archetype.IDENTIDAD).intent == esperado


@pytest.mark.parametrize("text,esperado", [
    ("está bien", "acepta"),
    ("sí claro", "acepta"),
    ("claro que sí", "acepta"),
    ("no puedo", "rechaza"),
    ("estoy ocupado", "rechaza"),
    ("no me interesa", "rechaza"),
])
def test_aceptacion_frases_cortas(text, esperado):
    assert _predict(text, Archetype.ACEPTACION).intent == esperado


@pytest.mark.parametrize("text,esperado", [
    ("muy bueno", "Muy bueno"),
    ("es bueno", "Bueno"),
    ("muy bien", "Muy bueno"),
    ("regular", "Regular"),
    ("malo", "Malo"),
    ("muy malo", "Muy malo"),
])
def test_escala_frases_cortas(text, esperado):
    r = _predict(text, Archetype.ESCALA)
    assert r.intent == esperado
    assert r.extracted == {"nivel": esperado}


def test_escala_solo_si_es_ambiguo_para_reprompt():
    # Caso "colapsó a Sí/No": responde "sí" sin dar nivel -> ambiguo.
    assert _predict("sí", Archetype.ESCALA).intent == "ambigua"


@pytest.mark.parametrize("text,esperado", [
    ("sí me informaron", "si"),
    ("sí señor", "si"),
    ("eh no", "no"),
    ("aún no ha sido entregada", "no"),
])
def test_sino_frases_cortas(text, esperado):
    assert _predict(text, Archetype.SINO).intent == esperado


def test_comentario():
    assert _predict("no ninguna", Archetype.COMENTARIO).intent == "no_tiene_comentarios"
    r = _predict("me atendieron muy mal en caja", Archetype.COMENTARIO)
    assert r.intent == "respuesta_obtenida"
    assert "comentario" in r.extracted


# --- Regresión: fixes 2a/2b/2c derivados de gt_label ADMOSA ---
def test_fix_2a_no_le_escucho_no_es_negacion():
    # "no le escucho" es queja de audio, no rechazo; gana el "sí".
    r = _predict("eh sí no le escucho bien que voy manejando pero cuénteme",
                    Archetype.ACEPTACION)
    assert r.intent == "acepta"


def test_fix_2b_saludo_con_enganche_confirma():
    assert _predict("aló buenas tardes", Archetype.IDENTIDAD).intent == "confirma_identidad"
    assert _predict("hola cuénteme voy en moto", Archetype.IDENTIDAD).intent == "confirma_identidad"


def test_fix_2b_no_inicial_no_es_persona():
    assert _predict("no desconocido", Archetype.IDENTIDAD).intent == "no_es_persona"


def test_fix_2c_ninguna_en_frase_larga():
    r = _predict("una alguna sugerencia ninguna sugerencia nada más",
                    Archetype.COMENTARIO)
    assert r.intent == "no_tiene_comentarios"


# --- Regresión: fixes derivados del replay de llamadas reales (gt humano) ---
def test_fix_buzon_y_terceros_no_confirman_identidad():
    # Fugas del detector de buzón que llegan con texto: son negación, no confirma.
    assert _predict("Soy un asistente de llamadas y estoy grabando",
                       Archetype.IDENTIDAD).intent == "no_es_persona"
    assert _predict("aló, éste en este teléfono ya no le pertenece",
                       Archetype.IDENTIDAD).intent == "no_es_persona"
    assert _predict("gracias por favor deje su mensaje después del tono",
                       Archetype.IDENTIDAD).intent == "no_es_persona"


def test_fix_soy_suelto_ya_no_confirma_pero_soy_yo_si():
    assert _predict("sí soy yo", Archetype.IDENTIDAD).intent == "confirma_identidad"
    # "soy" dentro de frase de buzón ya no dispara confirmación.
    r = _predict("soy un asistente virtual", Archetype.IDENTIDAD)
    assert r.intent != "confirma_identidad"


def test_fix_contrapregunta_origen_resuelve_ambigua_determinista():
    # "¿De dónde perdón?" → respuesta_ambigua CON confianza (el YAML ya la
    # maneja: ACLARACION_SALUDO re-explica de dónde llaman). Sin LLM.
    r = _predict("¿De dónde perdón? ¿De dónde perdón?", Archetype.IDENTIDAD)
    assert r.router_intent == "respuesta_ambigua"
    assert r.confidence >= 0.7
    # Pero "¿quién lo busca?" sigue siendo confirma (así lo define el YAML).
    assert _predict("¿quién lo busca?", Archetype.IDENTIDAD).intent == "confirma_identidad"


def test_fix_guard_canal_en_escala():
    # Queja sobre el TELÉFONO, no sobre la encuesta → abstención (re-prompt).
    r = _predict("La comunicación está muy mala.", Archetype.ESCALA)
    assert r.intent == "ambigua"
    assert r.confidence == 0.0
    r = _predict("no le escucho bien", Archetype.ESCALA)
    assert r.intent == "ambigua"
    # Una calificación genuina que menciona comunicación con el ASESOR no se bloquea.
    assert _predict("la comunicación con el asesor fue muy buena",
                       Archetype.ESCALA).intent == "Muy bueno"


# --- CONFORMIDAD (P9 taller: conforme/no_conforme) ---
@pytest.mark.parametrize("text,esperado", [
    ("está bien el precio", "conforme"),
    ("me parece justo", "conforme"),
    ("conforme", "conforme"),
    ("me pareció un poquito alto", "no_conforme"),
    ("algo elevado", "no_conforme"),
    ("no estoy de acuerdo", "no_conforme"),
    ("tengo un inconveniente", "no_conforme"),
    ("malo, está bien", "no_conforme"),  # disconformidad domina
])
def test_conformidad(text, esperado):
    assert _predict(text, Archetype.CONFORMIDAD).intent == esperado


def test_build_state_archetypes_respeta_gate_de_extraccion():
    """Fase 1: solo estados sin extract_fields ni terminales entran al mapa.

    Valida contra los YAML reales de producción (motos_v1, taller_v3):
    identidad + aceptación entran; escala/sino/conformidad/comentario quedan
    fuera (acuerdo GB: extract_fields → LLM obligatorio).
    """
    yaml = pytest.importorskip("yaml")
    from intent_router_lite import build_state_archetypes

    esperados = {
        "SALUDO": Archetype.IDENTIDAD,
        "ACLARACION_SALUDO": Archetype.IDENTIDAD,
        "MOTIVO_LLAMADA": Archetype.ACEPTACION,
        "ACLARACION_MOTIVO": Archetype.ACEPTACION,
    }
    for nombre in ("test_admosa_motos_encuesta_v1.yaml",
                   "test_admosa_taller_encuesta_v3.yaml"):
        path = Path(__file__).resolve().parents[2] / "data" / nombre
        if not path.exists():
            pytest.skip(f"YAML de campaña no disponible: {path}")
        flow = yaml.safe_load(path.read_text(encoding="utf-8"))["flow"]
        mapa = build_state_archetypes(flow)
        assert mapa == esperados, f"{nombre}: mapa inesperado {mapa}"


def test_infer_archetype_conformidad_y_colision():
    # firma real de P9 en taller_v3
    assert infer_archetype({"conforme", "no_conforme"}) is Archetype.CONFORMIDAD
    # colisión resuelta: comment de motos usa un único respuesta_positiva,
    # que sin el field se confundiría con escala.
    assert infer_archetype({"respuesta_positiva"}, ["p7_comentarios"]) is Archetype.COMENTARIO
    assert infer_archetype({"respuesta_obtenida", "no_tiene_comentarios"},
                           ["queja_comentario_sugerencia"]) is Archetype.COMENTARIO
    # sin field de comentario, respuesta_positiva/negativa sigue siendo escala
    assert infer_archetype({"respuesta_positiva", "respuesta_negativa"}) is Archetype.ESCALA


# --------------------------------------------------------------------------
# 2. infer_archetype desde transiciones del YAML
# --------------------------------------------------------------------------
def test_infer_archetype_desde_transiciones():
    assert infer_archetype({"confirma_identidad", "no_es_persona", "respuesta_ambigua"}) is Archetype.IDENTIDAD
    assert infer_archetype({"acepta", "rechaza", "respuesta_ambigua"}) is Archetype.ACEPTACION
    assert infer_archetype({"respuesta_positiva", "respuesta_negativa"}) is Archetype.ESCALA
    assert infer_archetype({"respuesta_si", "respuesta_no"}) is Archetype.SINO
    assert infer_archetype({"respuesta_obtenida", "no_tiene_comentarios"}) is Archetype.COMENTARIO
    assert infer_archetype({"algo_raro"}) is None


# --------------------------------------------------------------------------
# 3. Accuracy sobre subset de v3 que solapa
# --------------------------------------------------------------------------
def _accuracy_decididos(archetype, labels, mapa):
    """mapa: label v3 -> intent canónico esperado."""
    if not CSV.exists():
        pytest.skip(f"dataset v3 no disponible: {CSV}")
    rows = []
    with open(CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["intent"] in labels:
                rows.append((r["text"], r["intent"]))
    correct = decided = 0
    for text, y in rows:
        pred = _predict(text, archetype).intent
        if pred == "ambigua":
            continue
        decided += 1
        if pred == mapa[y]:
            correct += 1
    assert decided > 0
    return correct / decided, decided / len(rows)


def test_v3_identidad_accuracy():
    acc, cov = _accuracy_decididos(
        Archetype.IDENTIDAD,
        {"confirma_identidad", "no_es_titular"},
        {"confirma_identidad": "confirma_identidad", "no_es_titular": "no_es_persona"},
    )
    assert acc >= 0.90, f"accuracy decididos={acc:.1%}"
    assert cov >= 0.60, f"cobertura={cov:.1%}"


def test_v3_aceptacion_accuracy():
    acc, cov = _accuracy_decididos(
        Archetype.ACEPTACION,
        {"acepta", "rechaza"},
        {"acepta": "acepta", "rechaza": "rechaza"},
    )
    assert acc >= 0.88, f"accuracy decididos={acc:.1%}"
    assert cov >= 0.60, f"cobertura={cov:.1%}"


def test_v3_sino_accuracy():
    acc, cov = _accuracy_decididos(
        Archetype.SINO,
        {"confirma", "niega"},
        {"confirma": "si", "niega": "no"},
    )
    assert acc >= 0.80, f"accuracy decididos={acc:.1%}"
