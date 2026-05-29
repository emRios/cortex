"""
Test de integración end-to-end Engine → LLM (Ollama).

Valida que cuando el Engine decide needs_llm=True, el strategy_prompt +
variables guían correctamente al LLM para:
  - Mencionar las variables clave del cliente (montos, fechas, productos)
  - NO usar palabras prohibidas definidas por la estrategia
  - Entregar el tono correcto para cada caso

Requisitos:
  - Ollama corriendo en 127.0.0.1:11434
  - Modelo qwen2.5:7b disponible (`ollama pull qwen2.5:7b`)
  - Librería ollama instalada (`pip install ollama`)

Ejecutar:
    pytest tests/test_integration_llm.py -v -s

Variables de entorno opcionales:
    OLLAMA_HOST    (default: http://127.0.0.1:11434)
    OLLAMA_MODEL   (default: qwen2.5:7b)
"""
from __future__ import annotations

import os
import time
from decimal import Decimal

import pytest

try:
    import ollama
except ImportError:
    ollama = None

from src.decision_engine.engine import (
    DecisionEngine,
    KnowledgeStore,
    Rule,
    SessionContext,
)


# ── Config ──────────────────────────────────────────────────

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")

LLM_OPTIONS = {
    "temperature": 0.4,
    "num_predict": 300,   # ≡ max_tokens en Ollama
}

FORBIDDEN_WORDS = [
    "no califica",
    "rechazado",
    "lástima",
    "desafortunadamente",
]

# Recolecta métricas por escenario para la tabla final
RESULTS: list[dict] = []


# ── Fixture de cliente Ollama con verificación ──────────────

@pytest.fixture(scope="module")
def ollama_client():
    """Cliente Ollama. Skip si no está disponible o falta el modelo."""
    if ollama is None:
        pytest.skip("Librería 'ollama' no instalada (pip install ollama)")

    client = ollama.Client(host=OLLAMA_HOST)
    try:
        models = client.list()
    except Exception as exc:
        pytest.skip(f"No se pudo conectar a Ollama en {OLLAMA_HOST}: {exc}")

    # ollama>=0.4 retorna objetos Pydantic: ListResponse.models[i].model
    names = [getattr(m, "model", "") or getattr(m, "name", "") for m in models.models]

    if not any(OLLAMA_MODEL.split(":")[0] in n for n in names):
        pytest.skip(
            f"Modelo '{OLLAMA_MODEL}' no disponible en Ollama. "
            f"Disponibles: {names}. Corré: ollama pull {OLLAMA_MODEL}"
        )
    return client


# ── Helpers ─────────────────────────────────────────────────

def _make_llm_rule(strategy_prompt: str, state: str, intent: str) -> Rule:
    """Construye una regla needs_llm=True con un strategy_prompt dado."""
    return Rule(
        rule_id="test_llm_rule",
        campaign_id="bam_mora30",
        state=state,
        intent=intent,
        conditions={},
        action="handle_with_llm",
        action_params={},
        product_code=None,
        priority=10,
        version=1,
        next_state="NEGOCIACION",
        templates=[],
        needs_llm=True,
        strategy_prompt=strategy_prompt,
        events=None,
        escalation=None,
    )


def _make_engine(rule: Rule) -> DecisionEngine:
    store = KnowledgeStore()
    store._rules[(rule.campaign_id, rule.state, rule.intent)] = [rule]
    store._rule_count = 1
    store._version = "llm-test"
    return DecisionEngine(store)


def _build_llm_prompt(strategy_prompt: str, variables: dict, ctx: SessionContext) -> str:
    """
    Compone el prompt que GoldenBridge enviaría al LLM:
      - Contexto del cliente (datos tipados)
      - strategy_prompt del engine (ya viene renderizado con variables)
      - Reglas de formato y palabras prohibidas
    """
    data = {
        "nombre": ctx.client_name,
        "dias_mora": ctx.days_past_due,
        "saldo_pendiente": f"Q{ctx.outstanding_balance:,.0f}",
        "segmento": ctx.segment,
        "producto_actual": ctx.product_code,
        "intentos_previos": ctx.previous_attempts,
    }
    for k, v in (ctx.extra or {}).items():
        if k not in data and not isinstance(v, (dict, list)):
            data[k] = v
    for k, v in (variables or {}).items():
        data[k] = v

    data_block = "\n".join(f"- {k}: {v}" for k, v in data.items())
    forbidden_list = ", ".join(f'"{w}"' for w in FORBIDDEN_WORDS)

    return f"""Eres un agente de cobranza profesional y empático. Hablas por teléfono.

DATOS DEL CLIENTE:
{data_block}

ESTRATEGIA PARA ESTE TURNO:
{strategy_prompt}

REGLAS DE RESPUESTA:
- Respuesta CORTA: 2-3 oraciones, estilo conversacional hablado.
- Menciona los datos concretos del cliente (nombre, montos, fechas, productos).
- PROHIBIDO usar las palabras o frases: {forbidden_list}.

Respuesta del agente:"""


def _invoke_llm(client, prompt: str) -> tuple[str, float]:
    """Genera respuesta del LLM y retorna (texto, latencia_ms)."""
    start = time.perf_counter()
    response = client.generate(
        model=OLLAMA_MODEL,
        prompt=prompt,
        options=LLM_OPTIONS,
    )
    elapsed_ms = (time.perf_counter() - start) * 1000
    # ollama>=0.4 retorna GenerateResponse (Pydantic): .response es el texto
    text = (getattr(response, "response", "") or "").strip()
    return text, elapsed_ms


def _find_forbidden(text: str) -> list[str]:
    lower = text.lower()
    return [w for w in FORBIDDEN_WORDS if w in lower]


def _mentions_any(text: str, patterns: list[str]) -> list[str]:
    lower = text.lower()
    return [p for p in patterns if p.lower() in lower]


def _resolve_and_invoke(client, engine, ctx):
    """Helper común: resuelve engine + llama LLM, retorna métricas."""
    t0 = time.perf_counter()
    result = engine.resolve(ctx)
    engine_ms = (time.perf_counter() - t0) * 1000

    assert result.needs_llm is True, "Engine debió marcar needs_llm=True"
    assert result.strategy_prompt, "Engine debió devolver strategy_prompt"

    prompt = _build_llm_prompt(result.strategy_prompt, result.variables or {}, ctx)
    response, llm_ms = _invoke_llm(client, prompt)
    return result, response, engine_ms, llm_ms, prompt


# ═══════════════════════════════════════════════════════════
# Escenario 1: Promesa rota — empatía + firmeza + fecha
# ═══════════════════════════════════════════════════════════

def test_promesa_rota(ollama_client):
    strategy = (
        "El cliente {client_name} te prometió pagar el día {promise_date} "
        "y no cumplió. Recuérdale CON EMPATÍA la fecha de su promesa y el "
        "saldo de Q{outstanding_balance}. Ofrecele DOS opciones concretas: "
        "pago total hoy mismo, o plan a 3 cuotas. Sé empático pero firme."
    )
    rule = _make_llm_rule(strategy, "ESCUCHA_CLIENTE", "explica_situacion")
    engine = _make_engine(rule)

    ctx = SessionContext(
        campaign_id="bam_mora30",
        customer_id="C001",
        state="ESCUCHA_CLIENTE",
        intent="explica_situacion",
        intent_confidence=0.9,
        days_past_due=45,
        outstanding_balance=Decimal("3500"),
        segment="A",
        product_code="TC-BAM-GOLD",
        client_name="María López",
        previous_attempts=2,
        turn_count=3,
        extra={"promise_date": "15 de marzo"},
    )

    result, response, engine_ms, llm_ms, prompt = _resolve_and_invoke(
        ollama_client, engine, ctx
    )

    forbidden = _find_forbidden(response)
    date_hits = _mentions_any(response, ["marzo", "15"])
    amount_hits = _mentions_any(response, ["3500", "3,500", "3.500", "tres mil"])

    RESULTS.append({
        "scenario": "Promesa rota",
        "engine_ms": engine_ms,
        "llm_ms": llm_ms,
        "forbidden": forbidden,
        "mentions": {"fecha": date_hits, "monto": amount_hits},
        "response": response,
    })

    assert not forbidden, (
        f"Palabras prohibidas: {forbidden}\nRespuesta: {response}"
    )
    assert date_hits or amount_hits, (
        f"No menciona fecha ni monto.\nRespuesta: {response}"
    )


# ═══════════════════════════════════════════════════════════
# Escenario 2: Crédito ajustado — enmarcar como buena noticia
# ═══════════════════════════════════════════════════════════

def test_credito_ajustado(ollama_client):
    strategy = (
        "El cliente {client_name} solicitó un crédito de Q{amount_requested} "
        "pero se aprobó Q{amount_approved}. Presenta el monto aprobado como "
        "una APROBACIÓN POSITIVA: el crédito ESTÁ disponible y puede usarlo "
        "hoy. Enfatiza el monto aprobado y los beneficios. "
        "NO digas que 'no califica' ni que fue 'rechazado' — el crédito SÍ "
        "fue aprobado, solo por otro monto."
    )
    rule = _make_llm_rule(strategy, "EVALUACION", "pide_credito")
    engine = _make_engine(rule)

    ctx = SessionContext(
        campaign_id="bam_mora30",
        customer_id="C002",
        state="EVALUACION",
        intent="pide_credito",
        intent_confidence=0.95,
        days_past_due=0,
        outstanding_balance=Decimal("0"),
        segment="B",
        product_code="PREST-PERSONAL",
        client_name="Carlos Méndez",
        previous_attempts=0,
        turn_count=2,
        extra={"amount_requested": 50000, "amount_approved": 30000},
    )

    result, response, engine_ms, llm_ms, prompt = _resolve_and_invoke(
        ollama_client, engine, ctx
    )

    forbidden = _find_forbidden(response)
    amount_hits = _mentions_any(
        response, ["30000", "30,000", "30.000", "treinta mil"]
    )

    RESULTS.append({
        "scenario": "Crédito ajustado",
        "engine_ms": engine_ms,
        "llm_ms": llm_ms,
        "forbidden": forbidden,
        "mentions": {"monto_aprobado": amount_hits},
        "response": response,
    })

    assert not forbidden, (
        f"Palabras prohibidas: {forbidden}\nRespuesta: {response}"
    )
    assert amount_hits, (
        f"No menciona el monto aprobado Q30,000.\nRespuesta: {response}"
    )


# ═══════════════════════════════════════════════════════════
# Escenario 3: Tarjeta recomendada — sin "no califica"
# ═══════════════════════════════════════════════════════════

def test_tarjeta_recomendada(ollama_client):
    strategy = (
        "El cliente {client_name} pidió una {tarjeta_solicitada}. Por su "
        "perfil, la recomendación ideal es la {tarjeta_aprobada}. Preséntala "
        "destacando DOS beneficios concretos: sin anualidad el primer año y "
        "cashback del 2% en compras. Preséntala como la opción ideal para "
        "su estilo de vida. NO sugieras que fue rechazado ni que no califica."
    )
    rule = _make_llm_rule(strategy, "VENTA_CRUZADA", "pide_tarjeta")
    engine = _make_engine(rule)

    ctx = SessionContext(
        campaign_id="bam_mora30",
        customer_id="C003",
        state="VENTA_CRUZADA",
        intent="pide_tarjeta",
        intent_confidence=0.92,
        days_past_due=0,
        outstanding_balance=Decimal("0"),
        segment="C",
        product_code="TC-BAM-CLASICA",
        client_name="Ana Ramírez",
        previous_attempts=0,
        turn_count=2,
        extra={
            "tarjeta_solicitada": "Tarjeta Platinum",
            "tarjeta_aprobada": "Tarjeta Gold",
        },
    )

    result, response, engine_ms, llm_ms, prompt = _resolve_and_invoke(
        ollama_client, engine, ctx
    )

    forbidden = _find_forbidden(response)
    card_hits = _mentions_any(response, ["gold", "oro"])

    RESULTS.append({
        "scenario": "Tarjeta recomendada",
        "engine_ms": engine_ms,
        "llm_ms": llm_ms,
        "forbidden": forbidden,
        "mentions": {"tarjeta": card_hits},
        "response": response,
    })

    assert not forbidden, (
        f"Palabras prohibidas: {forbidden}\nRespuesta: {response}"
    )
    assert card_hits, (
        f"No menciona la tarjeta Gold recomendada.\nRespuesta: {response}"
    )


# ═══════════════════════════════════════════════════════════
# Tabla resumen + respuestas completas al final
# ═══════════════════════════════════════════════════════════

def test_zzz_print_summary():
    if not RESULTS:
        pytest.skip("Sin resultados (Ollama no disponible o tests saltados)")

    header = (
        f"{'Scenario':<24} {'Engine':>10} {'LLM':>10} {'Total':>10} "
        f"{'Forbidden':>12} {'Data OK':>10}"
    )
    line = "=" * len(header)

    print("\n\n" + line)
    print("INTEGRATION TEST — Engine → LLM (Ollama: " + OLLAMA_MODEL + ")")
    print(line)
    print(header)
    print("-" * len(header))
    for r in RESULTS:
        total = r["engine_ms"] + r["llm_ms"]
        forbidden_str = "NONE" if not r["forbidden"] else ",".join(r["forbidden"])
        data_ok = "YES" if any(v for v in r["mentions"].values()) else "NO"
        print(
            f"{r['scenario']:<24} "
            f"{r['engine_ms']:>7.2f}ms  "
            f"{r['llm_ms']:>7.0f}ms  "
            f"{total:>7.0f}ms  "
            f"{forbidden_str:>12}  "
            f"{data_ok:>8}"
        )
    print(line)

    print("\nRESPUESTAS GENERADAS:\n")
    for r in RESULTS:
        print(f"▶ {r['scenario']}")
        print(f"  Menciones: {r['mentions']}")
        print(f"  → {r['response']}")
        print()
