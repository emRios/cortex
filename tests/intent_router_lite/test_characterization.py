"""Characterization harness del clasificador lite (Fase 0.1).

Congela el comportamiento ACTUAL del camino lite completo como golden snapshots,
para probar que el refactor de `lexicon.py`/`classifier.py` (listas globales →
`Lexicon` dataclass) NO cambia resultados. Caracteriza, no valida corrección:
si hoy el lite se equivoca en un turno, ese error también queda congelado — el
objetivo es detectar cambios *accidentales*, no juzgar aciertos (para eso está
`scripts/replay_admosa.py` con juez humano).

Dos goldens, dos niveles:

1. `golden_classifier.json` — `LiteClassifier.predict(context)` sobre una
   rejilla arquetipo × frases (incluye todos los guards documentados). Fija
   `classifier.py` + `lexicon.py` de forma directa, sin ruido de extracción.
   El context se construye con BASE_LEXICON (mismos valores que el
   `predict(text, archetype)` original — paso 2 del refactor).
2. `golden_adapter.json` — `IntentClassifierAdapter.classify_intent(...)` en modo
   lite (camino completo: clasificador + extracción + rescate por choices) sobre
   la rejilla sintética por estado + los ~587 turnos reales de ADMOSA. Fija lo que
   GB realmente consume.

`latency_ms` se excluye a propósito (no determinista). El lite es determinista,
así que misma entrada → misma salida siempre: eso hace viable la caracterización.

Uso:
    # Generar/regenerar los goldens (revisar el diff antes de commitear):
    UPDATE_GOLDEN=1 pytest tests/intent_router_lite/test_characterization.py
    # Verificar contra los goldens (lo que corre en CI):
    pytest tests/intent_router_lite/test_characterization.py
"""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

from intent_classifier_adapter import IntentClassifierAdapter
from intent_router_lite import (
    BASE_LEXICON,
    Archetype,
    LiteClassificationContext,
    LiteClassifier,
)

ROOT = Path(__file__).resolve().parents[2]
CSV_TURNS = ROOT / "docs" / "admosa_turns_gt.csv"
YAML_TALLER = ROOT / "data" / "test_admosa_taller_encuesta_v3.yaml"

HERE = Path(__file__).resolve().parent
GOLDEN_CLF = HERE / "golden_classifier.json"
GOLDEN_ADP = HERE / "golden_adapter.json"

UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"


# --------------------------------------------------------------------------
# Rejilla sintética — arquetipo × frases. Cubre casos normales + TODOS los
# guards derivados de errores reales (fixes 2a/2b/2c, buzón, contra-pregunta,
# canal, "sin comentario" fuerte/débil, colapso de escala, dominancia negación).
# --------------------------------------------------------------------------
CURATED_PHRASES: dict[str, list[str]] = {
    "identidad": [
        "así es", "sí así es", "sí dígame", "aló sí", "con él habla",
        "número equivocado", "no lo conozco", "no soy yo", "aquí no vive",
        "aló buenas tardes", "hola cuénteme voy en moto", "no desconocido",
        "sí soy yo", "soy un asistente virtual",
        "Soy un asistente de llamadas y estoy grabando",
        "gracias por favor deje su mensaje después del tono",
        "¿de dónde perdón? ¿de dónde perdón?", "¿quién lo busca?",
        "¿con quién tengo el gusto?", "",
    ],
    "aceptacion": [
        "está bien", "sí claro", "claro que sí", "va", "dale cuénteme",
        "no puedo", "estoy ocupado", "no me interesa", "no gracias",
        "ahora no", "no hay problema",
        "eh sí no le escucho bien que voy manejando pero cuénteme",
    ],
    "sino": [
        "sí me informaron", "sí señor", "así es", "eh no",
        "aún no ha sido entregada", "no me entregaron nada", "sí", "no",
        "todavía no", "incorrecto",
    ],
    "escala": [
        "muy bueno", "es bueno", "muy bien", "buenísimo", "excelente",
        "regular", "más o menos", "malo", "muy malo", "pésimo", "deficiente",
        "sí", "no", "la comunicación está muy mala", "no le escucho bien",
        "la comunicación con el asesor fue muy buena", "ni fu ni fa",
    ],
    "conformidad": [
        "está bien el precio", "me parece justo", "conforme", "razonable",
        "me pareció un poquito alto", "algo elevado", "no estoy de acuerdo",
        "tengo un inconveniente", "caro", "cobraron de más", "malo, está bien",
    ],
    "comentario": [
        "no ninguna", "ninguna sugerencia", "no tengo comentarios",
        "me atendieron muy mal en caja",
        "una alguna sugerencia ninguna sugerencia nada más",
        "no", "nada", "todo bien",
        "el precio del repuesto me pareció muy caro, deberían revisarlo",
    ],
}


# --------------------------------------------------------------------------
# Loaders del corpus real (réplica de scripts/replay_admosa.py y del call site
# de GB en websocket_server.py:2686-2697).
# --------------------------------------------------------------------------
def _load_taller():
    doc = yaml.safe_load(YAML_TALLER.read_text(encoding="utf-8"))
    flow = doc["flow"]
    field_lookup = {f["name"]: f for f in doc["extraction"]["fields"]}
    return flow, field_lookup


def _state_ctx(flow, field_lookup, state):
    """(transitions, extract_fields) del estado como los arma GB, o None si el
    estado es terminal / sin transiciones (nunca llegaría al clasificador)."""
    st = flow.get(state)
    if not st or st.get("is_terminal"):
        return None
    transitions = st.get("transitions") or {}
    if not transitions:
        return None
    efi = None
    if st.get("extract_fields"):
        efi = []
        for fname in st["extract_fields"]:
            fc = field_lookup.get(fname)
            if fc:
                info = {"name": fc["name"], "description": fc.get("description", ""),
                        "type": fc["type"]}
                if fc.get("choices"):
                    info["choices"] = fc["choices"]
                efi.append(info)
    return transitions, efi


# Estado canónico por arquetipo en taller_v3 (para que infer_archetype resuelva
# el arquetipo buscado y la extracción use los choices reales del enum).
_ARCHETYPE_STATE = {
    "identidad": "SALUDO",
    "aceptacion": "MOTIVO_LLAMADA",
    "escala": "PREGUNTA_1",
    "sino": "P5_TRAS_P4_NO",
    "conformidad": "P9_TRAS_P8_POSITIVO",
    "comentario": "COMENTARIOS_FINALES",
}


def _iter_synthetic(flow, field_lookup):
    """(key, texto, estado, transitions, extract_fields) de la rejilla sintética."""
    for arch, phrases in CURATED_PHRASES.items():
        state = _ARCHETYPE_STATE[arch]
        ctx = _state_ctx(flow, field_lookup, state)
        assert ctx is not None, f"estado canónico {state} sin contexto"
        transitions, efi = ctx
        for phrase in phrases:
            if not phrase:
                continue  # el vacío lo caracteriza el classifier-level; el adapter corta antes
            yield f"synth::{arch}::{state}::{phrase}", phrase, state, transitions, efi


def _iter_admosa(flow, field_lookup):
    """(key, texto, estado, transitions, extract_fields) de los turnos reales."""
    if not CSV_TURNS.exists():
        return
    calls: dict[str, list[dict]] = {}
    with open(CSV_TURNS, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            calls.setdefault(row["call_id"], []).append(row)
    for cid, rows in calls.items():
        for i, row in enumerate(rows):
            text = (row.get("user_text") or "").strip()
            if not text:
                continue  # el adapter corta a RouterResult() sin tocar el léxico
            ctx = _state_ctx(flow, field_lookup, row["state"])
            if ctx is None:
                continue
            transitions, efi = ctx
            yield f"admosa::{cid[:8]}::{i:02d}::{row['state']}", text, row["state"], transitions, efi


# --------------------------------------------------------------------------
# Captura de comportamiento
# --------------------------------------------------------------------------
def _capture_classifier() -> dict:
    clf = LiteClassifier()
    out: dict[str, dict] = {}
    for arch, phrases in CURATED_PHRASES.items():
        archetype = Archetype(arch)
        for phrase in phrases:
            # Camino de arquetipo puro: estado/candidatos irrelevantes con
            # BASE_LEXICON (generic vacío) — mismos valores que el golden.
            r = clf.predict(LiteClassificationContext(
                text=phrase, current_state="", transition_keys=(),
                archetype=archetype, lexicon=BASE_LEXICON))
            out[f"{arch}::{phrase}"] = {
                "intent": r.intent,
                "router_intent": r.router_intent,
                "confidence": round(r.confidence, 6),
                "extracted": r.extracted,
            }
    return out


async def _capture_adapter() -> dict:
    flow, field_lookup = _load_taller()
    adapter = IntentClassifierAdapter(intent_backend="lite")
    out: dict[str, dict] = {}
    for it in (_iter_synthetic(flow, field_lookup), _iter_admosa(flow, field_lookup)):
        for key, text, state, transitions, efi in it:
            r = await adapter.classify_intent(
                transcript=text, current_state=state,
                transitions=transitions, extract_fields=efi)
            out[key] = {
                "intent": r.intent,
                "transition": r.transition,
                "confidence": round(r.confidence, 6),
                "extracted": r.extracted,
            }
    return out


# --------------------------------------------------------------------------
# Comparación golden vs vivo
# --------------------------------------------------------------------------
def _dump(path: Path, data: dict) -> None:
    path.write_text(
        json.dumps(data, sort_keys=True, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _diff_message(golden: dict, live: dict, limit: int = 25) -> str:
    lines: list[str] = []
    for key in sorted(set(golden) | set(live)):
        g, l = golden.get(key, "<AUSENTE>"), live.get(key, "<AUSENTE>")
        if g != l:
            lines.append(f"  {key}\n      golden: {g}\n      vivo  : {l}")
    extra = len(lines) - limit
    head = "\n".join(lines[:limit])
    return (f"{len(lines)} entradas cambiaron respecto al golden "
            f"(el refactor alteró comportamiento):\n{head}"
            + (f"\n  … y {extra} más" if extra > 0 else ""))


def _check(golden_path: Path, live: dict) -> None:
    if UPDATE:
        _dump(golden_path, live)
        pytest.skip(f"golden regenerado: {golden_path.name} ({len(live)} entradas)")
    if not golden_path.exists():
        pytest.skip(f"golden ausente: {golden_path.name}; correr con UPDATE_GOLDEN=1")
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    assert live == golden, _diff_message(golden, live)


# --------------------------------------------------------------------------
# Tests
# --------------------------------------------------------------------------
def test_classifier_characterization():
    """LiteClassifier.predict sobre la rejilla arquetipo × frases == golden."""
    _check(GOLDEN_CLF, _capture_classifier())


async def test_adapter_characterization():
    """classify_intent (camino lite completo) sobre sintético + ADMOSA == golden."""
    if not YAML_TALLER.exists():
        pytest.skip(f"YAML de campaña no disponible: {YAML_TALLER}")
    _check(GOLDEN_ADP, await _capture_adapter())
