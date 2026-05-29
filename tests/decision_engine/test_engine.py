"""
Tests del Decision Engine v2.
Validan: condiciones, templates, safe compute, resolve con next_state,
strategy_prompt, events, escalation, y velocidad.
"""
from decimal import Decimal
from src.decision_engine.engine import (
    DecisionEngine, KnowledgeStore, SessionContext, Rule, ObjectionHandler,
    _evaluate_conditions, _render_template, _compute_params, _safe_compute,
)


# ── Helpers ──────────────────────────────────────────────────

def make_store_with_rules(rules: list[Rule], objections: list[ObjectionHandler] | None = None) -> KnowledgeStore:
    store = KnowledgeStore()
    for rule in rules:
        key = (rule.campaign_id, rule.state, rule.intent)
        if key not in store._rules:
            store._rules[key] = []
        store._rules[key].append(rule)
    store._rule_count = len(rules)

    if objections:
        for handler in objections:
            key = (handler.campaign_id, handler.objection_type)
            if key not in store._objections:
                store._objections[key] = []
            store._objections[key].append(handler)

    store._version = "test"
    return store


def make_ctx(**kwargs) -> SessionContext:
    defaults = dict(
        campaign_id="bam_mora30",
        customer_id="C001",
        state="ESCUCHA_CLIENTE",
        intent="acepta_pagar",
        intent_confidence=0.95,
        days_past_due=10,
        outstanding_balance=Decimal("1200"),
        segment="A",
        product_code="TC-BAM-GOLD",
        client_name="María López",
        previous_attempts=0,
        turn_count=3,
    )
    defaults.update(kwargs)
    return SessionContext(**defaults)


# ── Fixtures: reglas alineadas con BAM mora30 ────────────────

RULE_ACEPTA_PAGAR_LOW = Rule(
    rule_id="bam30__escucha__acepta_pagar_low",
    campaign_id="bam_mora30",
    state="ESCUCHA_CLIENTE",
    intent="acepta_pagar",
    conditions={"days_past_due": {"op": "<=", "value": 15}},
    action="go_to_payment",
    action_params={},
    product_code=None,
    priority=20,
    version=1,
    next_state="PAGO_TOTAL",
    templates=[
        "Me alegra escuchar eso. Su saldo pendiente es de {amount_due} quetzales. ¿Puede realizarlo hoy?",
    ],
    needs_llm=False,
    strategy_prompt=None,
    events=None,
    escalation=None,
)

RULE_ACEPTA_PAGAR_MID = Rule(
    rule_id="bam30__escucha__acepta_pagar_mid",
    campaign_id="bam_mora30",
    state="ESCUCHA_CLIENTE",
    intent="acepta_pagar",
    conditions={"days_past_due": {"op": ">", "value": 15}},
    action="go_to_payment",
    action_params={},
    product_code=None,
    priority=10,
    version=1,
    next_state="ASEGURAR_FECHA_HORA",
    templates=["¿Me confirma qué día y a qué hora haría su pago?"],
    needs_llm=False,
    strategy_prompt=None,
    events=None,
    escalation=None,
)

RULE_RECHAZA_PREMIUM = Rule(
    rule_id="bam30__escucha__rechaza_seg_ab",
    campaign_id="bam_mora30",
    state="ESCUCHA_CLIENTE",
    intent="rechaza",
    conditions={"segment": {"op": "in", "value": ["A", "B"]}},
    action="retention_pitch",
    action_params={},
    product_code=None,
    priority=20,
    version=1,
    next_state="NEGOCIACION_OBJECIONES",
    templates=[],
    needs_llm=True,
    strategy_prompt="Cliente premium rechaza. Usa tono empático. Menciona historial crediticio. Máximo 2 oraciones.",
    events=None,
    escalation=None,
)

RULE_WITH_EVENTS = Rule(
    rule_id="bam30__fracc__rechaza_todo",
    campaign_id="bam_mora30",
    state="NEGOCIACION_FRACCIONAMIENTO",
    intent="rechaza_todo",
    conditions={},
    action="close_no_agreement",
    action_params={},
    product_code=None,
    priority=10,
    version=1,
    next_state="CIERRE_SIN_ACUERDO",
    templates=[],
    needs_llm=True,
    strategy_prompt="Cliente rechazó todo. Último intento. Menciona buró. Máximo 2 oraciones.",
    events=[{"event_type": "LAST_ATTEMPT", "priority": "medium"}],
    escalation=None,
)

RULE_WITH_ESCALATION = Rule(
    rule_id="test__escalation",
    campaign_id="bam_mora30",
    state="NEGOCIACION_OBJECIONES",
    intent="wants_supervisor",
    conditions={},
    action="escalate",
    action_params={},
    product_code=None,
    priority=30,
    version=1,
    next_state="CIERRE_SIN_ACUERDO",
    templates=["Permítame transferirlo con un especialista."],
    needs_llm=False,
    strategy_prompt=None,
    events=[{"event_type": "ESCALATION", "priority": "high"}],
    escalation={"reason": "client_request", "target_queue": "supervisor", "priority": "high"},
)

OBJECTION_CANT_PAY = ObjectionHandler(
    objection_id="bam30__obj__cant_pay",
    campaign_id="bam_mora30",
    objection_type="cant_pay",
    segment_filter=None,
    conditions={"days_past_due": {"op": "<=", "value": 20}},
    action="offer_minimum",
    action_params={"min_amount": "outstanding_balance * 0.10"},
    response_templates=["Entiendo. ¿Sería posible un abono de {min_amount} quetzales?"],
    priority=20,
    next_state="PAGO_MINIMO",
    strategy_prompt=None,
    needs_llm=False,
    events=None,
)

OBJECTION_NEEDS_LLM = ObjectionHandler(
    objection_id="bam30__obj__nueva_objecion",
    campaign_id="bam_mora30",
    objection_type="generic_objection",
    segment_filter=None,
    conditions={},
    action="handle_new_objection",
    action_params={},
    response_templates=[],
    priority=5,
    next_state="NEGOCIACION_OBJECIONES",
    strategy_prompt="El cliente presenta una nueva objeción. Escucha y valida. Redirige a pago mínimo. Máximo 2 oraciones.",
    needs_llm=True,
    events=None,
)


# ── Tests: Evaluación de condiciones ─────────────────────────

def test_conditions_simple_match():
    ctx = make_ctx(days_past_due=10)
    assert _evaluate_conditions({"days_past_due": {"op": "<=", "value": 15}}, ctx) is True

def test_conditions_simple_no_match():
    ctx = make_ctx(days_past_due=20)
    assert _evaluate_conditions({"days_past_due": {"op": "<=", "value": 15}}, ctx) is False

def test_conditions_in_operator():
    ctx = make_ctx(segment="B")
    assert _evaluate_conditions({"segment": {"op": "in", "value": ["A", "B"]}}, ctx) is True

def test_conditions_in_no_match():
    ctx = make_ctx(segment="D")
    assert _evaluate_conditions({"segment": {"op": "in", "value": ["A", "B"]}}, ctx) is False

def test_conditions_combined():
    ctx = make_ctx(days_past_due=10, segment="A")
    conds = {
        "days_past_due": {"op": "<=", "value": 15},
        "segment": {"op": "in", "value": ["A", "B"]},
    }
    assert _evaluate_conditions(conds, ctx) is True

def test_conditions_empty():
    assert _evaluate_conditions({}, make_ctx()) is True


# ── Tests: Safe compute (sin eval) ──────────────────────────

def test_safe_compute_division():
    ctx = make_ctx(outstanding_balance=Decimal("3000"))
    result = _safe_compute("outstanding_balance / 3", ctx)
    assert result == 1000.0

def test_safe_compute_multiplication():
    ctx = make_ctx(outstanding_balance=Decimal("1200"))
    result = _safe_compute("outstanding_balance * 0.10", ctx)
    assert result == 120.0

def test_safe_compute_division_by_zero():
    ctx = make_ctx(outstanding_balance=Decimal("1200"))
    result = _safe_compute("outstanding_balance / 0", ctx)
    assert result == "outstanding_balance / 0"  # devuelve string, no explota

def test_safe_compute_invalid_expr():
    ctx = make_ctx()
    result = _safe_compute("drop table users", ctx)
    assert isinstance(result, str)  # no ejecuta código, devuelve string

def test_safe_compute_unknown_field():
    ctx = make_ctx()
    result = _safe_compute("nonexistent_field / 3", ctx)
    assert result == "nonexistent_field / 3"


# ── Tests: Template rendering ────────────────────────────────

def test_render_template():
    ctx = make_ctx()
    ctx.extra["amount_due"] = "1,200"
    result = _render_template("Su saldo es de {amount_due} quetzales.", ctx, {})
    assert "1,200" in result

def test_render_with_params():
    ctx = make_ctx()
    result = _render_template("{months} cuotas de {amount} quetzales.", ctx, {"months": 3, "amount": 400.0})
    assert "3" in result
    assert "400" in result

def test_render_missing_var():
    result = _render_template("Hola {unknown}.", make_ctx(), {})
    assert "{unknown}" in result


# ── Tests: resolve — fast path con next_state ────────────────

def test_resolve_fast_path_returns_next_state():
    store = make_store_with_rules([RULE_ACEPTA_PAGAR_LOW, RULE_ACEPTA_PAGAR_MID])
    engine = DecisionEngine(store)
    ctx = make_ctx(days_past_due=10, intent="acepta_pagar")

    result = engine.resolve(ctx)

    assert result.path == "fast_path"
    assert result.next_state == "PAGO_TOTAL"
    assert result.needs_llm is False
    assert result.script_override is not None

def test_resolve_fast_path_different_state_by_conditions():
    store = make_store_with_rules([RULE_ACEPTA_PAGAR_LOW, RULE_ACEPTA_PAGAR_MID])
    engine = DecisionEngine(store)
    ctx = make_ctx(days_past_due=25, intent="acepta_pagar")

    result = engine.resolve(ctx)

    assert result.next_state == "ASEGURAR_FECHA_HORA"
    assert result.rule_id == "bam30__escucha__acepta_pagar_mid"


# ── Tests: resolve — LLM acotado con strategy_prompt ─────────

def test_resolve_llm_with_strategy_prompt():
    store = make_store_with_rules([RULE_RECHAZA_PREMIUM])
    engine = DecisionEngine(store)
    ctx = make_ctx(intent="rechaza", segment="A")

    result = engine.resolve(ctx)

    assert result.path == "llm_fallback"
    assert result.needs_llm is True
    assert result.strategy_prompt is not None
    assert "empático" in result.strategy_prompt
    assert result.next_state == "NEGOCIACION_OBJECIONES"
    assert result.script_override is None
    assert result.filler_response is not None


# ── Tests: resolve — events ──────────────────────────────────

def test_resolve_returns_events():
    store = make_store_with_rules([RULE_WITH_EVENTS])
    engine = DecisionEngine(store)
    ctx = make_ctx(state="NEGOCIACION_FRACCIONAMIENTO", intent="rechaza_todo")

    result = engine.resolve(ctx)

    assert result.events is not None
    assert len(result.events) == 1
    assert result.events[0]["event_type"] == "LAST_ATTEMPT"


# ── Tests: resolve — escalation ──────────────────────────────

def test_resolve_escalation():
    store = make_store_with_rules([RULE_WITH_ESCALATION])
    engine = DecisionEngine(store)
    ctx = make_ctx(state="NEGOCIACION_OBJECIONES", intent="wants_supervisor")

    result = engine.resolve(ctx)

    assert result.path == "escalation"
    assert result.escalation is not None
    assert result.escalation["target_queue"] == "supervisor"
    assert result.next_state == "CIERRE_SIN_ACUERDO"
    assert result.events is not None


# ── Tests: resolve — objection handlers ──────────────────────

def test_resolve_objection_fast_path():
    store = make_store_with_rules([], objections=[OBJECTION_CANT_PAY])
    engine = DecisionEngine(store)
    ctx = make_ctx(state="PAGO_TOTAL", intent="tiene_dificultad", days_past_due=15)

    result = engine.resolve(ctx)

    assert result.path == "fast_path"
    assert result.action == "offer_minimum"
    assert result.next_state == "PAGO_MINIMO"
    assert result.script_override is not None

def test_resolve_objection_needs_llm():
    store = make_store_with_rules([], objections=[OBJECTION_NEEDS_LLM])
    engine = DecisionEngine(store)
    ctx = make_ctx(state="NEGOCIACION_OBJECIONES", intent="nueva_objecion")

    result = engine.resolve(ctx)

    assert result.path == "llm_fallback"
    assert result.needs_llm is True
    assert result.strategy_prompt is not None
    assert "objeción" in result.strategy_prompt
    assert result.next_state == "NEGOCIACION_OBJECIONES"


# ── Tests: resolve — fallback sin regla ──────────────────────

def test_resolve_no_match_falls_to_llm():
    store = make_store_with_rules([RULE_ACEPTA_PAGAR_LOW])
    engine = DecisionEngine(store)
    ctx = make_ctx(state="UNKNOWN_STATE", intent="unknown_intent")

    result = engine.resolve(ctx)

    assert result.path == "llm_fallback"
    assert result.needs_llm is True
    assert result.filler_response is not None
    assert result.strategy_prompt is not None
    assert "No hay regla definida" in result.strategy_prompt


# ── Tests: resolve — prioridad ───────────────────────────────

def test_priority_order():
    store = make_store_with_rules([RULE_ACEPTA_PAGAR_LOW, RULE_ACEPTA_PAGAR_MID])
    engine = DecisionEngine(store)
    ctx = make_ctx(days_past_due=10)

    result = engine.resolve(ctx)
    assert result.rule_id == "bam30__escucha__acepta_pagar_low"


# ── Tests: velocidad ─────────────────────────────────────────

def test_resolve_speed():
    store = make_store_with_rules([RULE_ACEPTA_PAGAR_LOW, RULE_ACEPTA_PAGAR_MID, RULE_RECHAZA_PREMIUM])
    engine = DecisionEngine(store)
    ctx = make_ctx(days_past_due=10)

    import time
    start = time.monotonic()
    for _ in range(1000):
        engine.resolve(ctx)
    elapsed_ms = (time.monotonic() - start) * 1000

    assert elapsed_ms < 1000, f"1000 resolves took {elapsed_ms:.1f}ms (should be <1000ms)"


# ── Run ──────────────────────────────────────────────────────

if __name__ == "__main__":
    tests = [v for k, v in globals().items() if k.startswith("test_")]
    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            print(f"  OK  {test.__name__}")
            passed += 1
        except AssertionError as e:
            print(f"  FAIL {test.__name__}: {e}")
            failed += 1
        except Exception as e:
            print(f"  ERROR {test.__name__}: {e}")
            failed += 1

    print(f"\n{passed} passed, {failed} failed")
