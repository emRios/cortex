"""Tests del LexiconRegistry + integración del léxico por campaña (L1 paso 3).

Cubre los tests del diseño §12 que aplican al paso 3:
- #13: concurrencia — misma key desde varios hilos → UNA entrada
  (put_if_absent), nunca un objeto a medio construir.
- #5 (análogo de caché): misma campaign_id con dos content_sha256 distintos
  (republish) → dos entradas aisladas, una no pisa a la otra.
- Hit NUNCA recompila (condición dura del lazy-compile, diseño §7).
- PAYOFF end-to-end: en modo lite, un intent arbitrario con frases de campaña
  clasifica y transiciona; sin léxico (BASE_LEXICON) se abstiene.
- #14 (informativo): benchmark de `compile_lexicon` de un léxico típico
  (presupuesto propuesto <5 ms — pregunta abierta 2 del diseño; no bloquea).
"""
from __future__ import annotations

import threading
import time

import pytest

from intent_classifier_adapter import IntentClassifierAdapter
from intent_router_lite import LexiconCacheKey, LexiconRegistry, compile_lexicon
from intent_router_lite.lexicon import canonical_json

LEXICON_OBJECION = {
    "intents": {
        "objecion": {"phrases": ["muy caro", "no me alcanza"]},
    }
}

LEXICON_OBJECION_V2 = {
    "intents": {
        "objecion": {"phrases": ["muy caro", "no me alcanza", "esta carisimo"]},
    }
}


# ---------------------------------------------------------------------------
# LexiconRegistry — unidad
# ---------------------------------------------------------------------------

def test_hit_devuelve_el_mismo_objeto_sin_recompilar(monkeypatch):
    """Segundo get con la misma key → mismo objeto; compile_lexicon corre 1 vez."""
    registry = LexiconRegistry()
    llamadas = []
    original = compile_lexicon

    def contado(raw, **kwargs):
        llamadas.append(raw)
        return original(raw, **kwargs)

    monkeypatch.setattr("intent_router_lite.registry.compile_lexicon", contado)

    kwargs = dict(
        campaign_id="ficohsa_v1", schema_version=1,
        content_sha256="sha-a", raw_lexicon=LEXICON_OBJECION,
    )
    primero = registry.get_or_compile(**kwargs)
    segundo = registry.get_or_compile(**kwargs)

    assert segundo is primero
    assert len(llamadas) == 1, "el hit NUNCA debe recompilar (diseño §7)"


def test_republish_dos_shas_entradas_aisladas():
    """#5 análogo: misma campaña, contenido distinto → dos entradas, cero mezcla."""
    registry = LexiconRegistry()
    viejo = registry.get_or_compile(
        campaign_id="ficohsa_v1", schema_version=1,
        content_sha256="sha-viejo", raw_lexicon=LEXICON_OBJECION,
    )
    nuevo = registry.get_or_compile(
        campaign_id="ficohsa_v1", schema_version=1,
        content_sha256="sha-nuevo", raw_lexicon=LEXICON_OBJECION_V2,
    )
    assert nuevo is not viejo
    assert len(registry._cache) == 2
    # La sesión pineada al sha viejo sigue recibiendo SU objeto intacto.
    assert registry.get_or_compile(
        campaign_id="ficohsa_v1", schema_version=1,
        content_sha256="sha-viejo", raw_lexicon=LEXICON_OBJECION,
    ) is viejo
    frases_viejo = {p.normalized for p in viejo.generic.intents["objecion"]}
    assert "esta carisimo" not in frases_viejo


def test_concurrencia_misma_key_una_sola_entrada():
    """#13: N hilos en carrera con la misma key → una entrada, mismo objeto."""
    registry = LexiconRegistry()
    n_hilos = 8
    barrera = threading.Barrier(n_hilos)
    resultados = [None] * n_hilos

    def worker(i: int) -> None:
        barrera.wait()  # maximiza la carrera sobre el check-and-put
        resultados[i] = registry.get_or_compile(
            campaign_id="ficohsa_v1", schema_version=1,
            content_sha256="sha-a", raw_lexicon=LEXICON_OBJECION,
        )

    hilos = [threading.Thread(target=worker, args=(i,)) for i in range(n_hilos)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join()

    assert len(registry._cache) == 1, "put_if_absent debe deduplicar"
    ganador = resultados[0]
    assert all(r is ganador for r in resultados), (
        "todos los hilos deben recibir el MISMO value object publicado"
    )
    # Objeto completo, nunca a medio construir.
    assert ganador.generic.intents["objecion"]


def test_cache_key_es_inmutable():
    key = LexiconCacheKey("c1", 1, "sha")
    with pytest.raises(Exception):
        key.campaign_id = "otro"


# ---------------------------------------------------------------------------
# Integración adapter (modo lite) — PAYOFF del paso 3
# ---------------------------------------------------------------------------

@pytest.fixture
def lite_adapter(monkeypatch):
    """Adapter en modo lite: sin bundle ONNX, sin env vars, sin mocks."""
    monkeypatch.delenv("CORTEX_BUNDLE_DIR", raising=False)
    return IntentClassifierAdapter(intent_backend="lite")


# Estado con transición de intent arbitrario, SIN extract_fields (el matcher
# genérico se abstiene con extracción en L1 — diseño §8.2, fuera de este test).
TRANSITIONS_OBJECION = {
    "objecion": "MANEJO_OBJECION",
    "acepta_escuchar": "PITCH",
}


async def test_payoff_intent_arbitrario_clasifica_con_lexicon(lite_adapter):
    """Con frases de campaña, 'objecion' clasifica y transiciona end-to-end."""
    result = await lite_adapter.classify_intent(
        transcript="es que está muy caro",
        current_state="PITCH_INICIAL",
        transitions=TRANSITIONS_OBJECION,
        campaign_id="ficohsa_v1",
        lexicon=LEXICON_OBJECION,
    )
    assert result.intent == "objecion"
    assert result.transition == "MANEJO_OBJECION"
    assert result.confidence >= 0.7


async def test_payoff_sin_lexicon_se_abstiene(lite_adapter):
    """Mismo turno sin kwarg → BASE_LEXICON (generic vacío) → abstención."""
    result = await lite_adapter.classify_intent(
        transcript="es que está muy caro",
        current_state="PITCH_INICIAL",
        transitions=TRANSITIONS_OBJECION,
        campaign_id="ficohsa_v1",
    )
    assert result.transition is None
    assert result.confidence == 0.0


async def test_payoff_lexicon_sin_frases_para_el_intent_se_abstiene(lite_adapter):
    """Léxico presente pero sin frases del candidato → abstención (no inventa)."""
    result = await lite_adapter.classify_intent(
        transcript="es que está muy caro",
        current_state="PITCH_INICIAL",
        transitions={"acepta_escuchar": "PITCH"},
        campaign_id="ficohsa_v1",
        lexicon=LEXICON_OBJECION,
    )
    assert result.transition is None
    assert result.confidence == 0.0


async def test_lexicon_sin_sha_el_adapter_lo_computa(lite_adapter):
    """Decisión ronda 2: sha ausente → el adapter computa el del JSON canónico
    y cachea bajo esa identidad (no falla, no duplica)."""
    for _ in range(2):
        result = await lite_adapter.classify_intent(
            transcript="no me alcanza este mes",
            current_state="PITCH_INICIAL",
            transitions=TRANSITIONS_OBJECION,
            campaign_id="ficohsa_v1",
            lexicon=LEXICON_OBJECION,
        )
        assert result.intent == "objecion"
    cache = lite_adapter._lexicon_registry._cache
    assert len(cache) == 1
    sha_esperado = compile_lexicon(LEXICON_OBJECION).content_sha256
    assert next(iter(cache)).content_sha256 == sha_esperado


async def test_lexicon_como_json_canonico_str(lite_adapter):
    """GB pineará el JSON canónico (str, diseño §7) — misma clasificación."""
    result = await lite_adapter.classify_intent(
        transcript="está muy caro",
        current_state="PITCH_INICIAL",
        transitions=TRANSITIONS_OBJECION,
        campaign_id="ficohsa_v1",
        lexicon=canonical_json(LEXICON_OBJECION),
    )
    assert result.intent == "objecion"
    assert result.transition == "MANEJO_OBJECION"


async def test_lexicon_no_afecta_arquetipos_estandar(lite_adapter):
    """Con léxico de campaña, un estado de arquetipo (identidad) sigue
    resolviendo por sus reglas especializadas (prioridad §6)."""
    result = await lite_adapter.classify_intent(
        transcript="sí soy yo",
        current_state="SALUDO",
        transitions={
            "confirma_identidad": "MOTIVO_LLAMADA",
            "no_es_persona": "CIERRE",
        },
        campaign_id="ficohsa_v1",
        lexicon=LEXICON_OBJECION,
    )
    assert result.transition == "MOTIVO_LLAMADA"


# ---------------------------------------------------------------------------
# Benchmark informativo (#14) — no bloqueante
# ---------------------------------------------------------------------------

def test_benchmark_compile_lexicon_informativo():
    """Mide compile_lexicon de un léxico típico (presupuesto propuesto <5 ms,
    pregunta abierta 2 del diseño). Informativo: imprime, no bloquea.

    El número relevante es el FRÍO (primera compilación): el registry compila
    una sola vez por versión de contenido, así que en producción nunca hay
    iteraciones que calienten la caché de `re`. El mejor-de-N solo muestra el
    piso con regex ya cacheadas (en un proceso con >512 patrones vivos, la
    caché global de `re` hace thrash y cada compile paga el costo frío).
    """
    tipico = {
        "intents": {
            f"intent_{i}": {"phrases": [f"frase de ejemplo numero {j} para {i}"
                                        for j in range(10)]}
            for i in range(10)
        },
        "generic": {"afirma": {"add": ["de una"]}, "niega": {"add": ["que va"]}},
    }
    tiempos = []
    for _ in range(20):
        t0 = time.perf_counter()
        compile_lexicon(tipico)
        tiempos.append((time.perf_counter() - t0) * 1000)
    print(f"\ncompile_lexicon lexico tipico (100 frases): "
          f"fria={tiempos[0]:.2f} ms, mejor-de-20={min(tiempos):.2f} ms "
          f"(presupuesto propuesto: 5 ms; corre 1 vez por version — registry)")
