"""
Tests de determinismo y precisión del Decision Engine v2.

Verifica que:
- Los mismos inputs siempre producen los mismos outputs (determinismo)
- Los operadores de condición se evalúan con exactitud en los límites (precisión)
- La aritmética de _safe_compute es precisa y segura
- El renderizado de templates es determinista y formatea correctamente
- La resolución de reglas respeta prioridad, producto y filtros de segmento
"""

import time
from decimal import Decimal

import pytest

from src.decision_engine.engine import (
    DecisionEngine,
    KnowledgeStore,
    ObjectionHandler,
    Rule,
    SessionContext,
    _compute_params,
    _evaluate_conditions,
    _render_template,
    _safe_compute,
)


# ---------------------------------------------------------------------------
# Helpers (sin DB, todo en memoria)
# ---------------------------------------------------------------------------

def make_store(*rules: Rule, objections: list[ObjectionHandler] | None = None) -> KnowledgeStore:
    store = KnowledgeStore()
    for rule in rules:
        key = (rule.campaign_id, rule.state, rule.intent)
        store._rules.setdefault(key, []).append(rule)
    store._rule_count = len(rules)
    if objections:
        for h in objections:
            key = (h.campaign_id, h.objection_type)
            store._objections.setdefault(key, []).append(h)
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


def make_rule(**kwargs) -> Rule:
    defaults = dict(
        rule_id="r1",
        campaign_id="bam_mora30",
        state="ESCUCHA_CLIENTE",
        intent="acepta_pagar",
        conditions={},
        action="go_to_payment",
        action_params={},
        product_code=None,
        priority=10,
        version=1,
        next_state="PAGO_TOTAL",
        templates=["Puede pagar su saldo de {outstanding_balance} hoy."],
        needs_llm=False,
        strategy_prompt=None,
        events=None,
        escalation=None,
    )
    defaults.update(kwargs)
    return Rule(**defaults)


def make_objection(**kwargs) -> ObjectionHandler:
    defaults = dict(
        objection_id="obj1",
        campaign_id="bam_mora30",
        objection_type="cant_pay",
        segment_filter=None,
        conditions={},
        action="offer_minimum",
        action_params={"min_amount": "outstanding_balance * 0.10"},
        response_templates=["¿Puede abonar {min_amount} quetzales?"],
        priority=10,
        next_state="PAGO_MINIMO",
        strategy_prompt=None,
        needs_llm=False,
        events=None,
    )
    defaults.update(kwargs)
    return ObjectionHandler(**defaults)


# ---------------------------------------------------------------------------
# 1. Determinismo: _evaluate_conditions
# ---------------------------------------------------------------------------

class TestEvaluateConditionsDeterminism:

    def test_same_conditions_same_result(self):
        ctx = make_ctx(days_past_due=10)
        cond = {"days_past_due": {"op": "<=", "value": 15}}
        results = {_evaluate_conditions(cond, ctx) for _ in range(30)}
        assert results == {True}

    def test_false_conditions_always_false(self):
        ctx = make_ctx(days_past_due=20)
        cond = {"days_past_due": {"op": "<=", "value": 15}}
        results = {_evaluate_conditions(cond, ctx) for _ in range(30)}
        assert results == {False}

    def test_multi_condition_deterministic(self):
        ctx = make_ctx(days_past_due=10, segment="A")
        cond = {
            "days_past_due": {"op": "<=", "value": 15},
            "segment": {"op": "in", "value": ["A", "B"]},
        }
        results = {_evaluate_conditions(cond, ctx) for _ in range(30)}
        assert results == {True}

    def test_empty_conditions_always_true(self):
        ctx = make_ctx()
        results = {_evaluate_conditions({}, ctx) for _ in range(20)}
        assert results == {True}


# ---------------------------------------------------------------------------
# 2. Precisión: operadores en límites exactos
# ---------------------------------------------------------------------------

class TestConditionOperatorPrecision:

    @pytest.mark.parametrize("days,op,limit,expected", [
        # <= boundary
        (14, "<=", 15, True),
        (15, "<=", 15, True),   # exactamente en el límite → True
        (16, "<=", 15, False),
        # < boundary
        (14, "<",  15, True),
        (15, "<",  15, False),  # exactamente en el límite → False
        (16, "<",  15, False),
        # >= boundary
        (14, ">=", 15, False),
        (15, ">=", 15, True),   # exactamente en el límite → True
        (16, ">=", 15, True),
        # > boundary
        (14, ">",  15, False),
        (15, ">",  15, False),  # exactamente en el límite → False
        (16, ">",  15, True),
        # == / !=
        (15, "==", 15, True),
        (14, "==", 15, False),
        (14, "!=", 15, True),
        (15, "!=", 15, False),
    ])
    def test_numeric_operator(self, days, op, limit, expected):
        ctx = make_ctx(days_past_due=days)
        cond = {"days_past_due": {"op": op, "value": limit}}
        assert _evaluate_conditions(cond, ctx) is expected

    @pytest.mark.parametrize("segment,expected", [
        ("A", True),
        ("B", True),
        ("C", False),
        ("",  False),
    ])
    def test_in_operator(self, segment, expected):
        ctx = make_ctx(segment=segment)
        cond = {"segment": {"op": "in", "value": ["A", "B"]}}
        assert _evaluate_conditions(cond, ctx) is expected

    @pytest.mark.parametrize("segment,expected", [
        ("A", False),
        ("C", True),
    ])
    def test_not_in_operator(self, segment, expected):
        ctx = make_ctx(segment=segment)
        cond = {"segment": {"op": "not_in", "value": ["A", "B"]}}
        assert _evaluate_conditions(cond, ctx) is expected

    def test_unknown_field_returns_false(self):
        ctx = make_ctx()
        cond = {"campo_inexistente": {"op": "==", "value": 1}}
        assert _evaluate_conditions(cond, ctx) is False

    def test_unknown_operator_returns_false(self):
        ctx = make_ctx(days_past_due=10)
        cond = {"days_past_due": {"op": "LIKE", "value": 10}}
        assert _evaluate_conditions(cond, ctx) is False

    def test_decimal_vs_int_normalization(self):
        """Decimal outstanding_balance debe compararse correctamente con int/float."""
        ctx = make_ctx(outstanding_balance=Decimal("1000"))
        assert _evaluate_conditions(
            {"outstanding_balance": {"op": "==", "value": 1000}}, ctx
        ) is True
        assert _evaluate_conditions(
            {"outstanding_balance": {"op": ">", "value": 999}}, ctx
        ) is True
        assert _evaluate_conditions(
            {"outstanding_balance": {"op": "<", "value": 1000}}, ctx
        ) is False


# ---------------------------------------------------------------------------
# 3. Precisión: AND lógico en condiciones múltiples
# ---------------------------------------------------------------------------

class TestMultiConditionAndLogic:

    def test_all_true_returns_true(self):
        ctx = make_ctx(days_past_due=10, segment="A", previous_attempts=1)
        cond = {
            "days_past_due": {"op": "<=", "value": 15},
            "segment": {"op": "in", "value": ["A", "B"]},
            "previous_attempts": {"op": ">=", "value": 1},
        }
        assert _evaluate_conditions(cond, ctx) is True

    def test_one_false_returns_false(self):
        ctx = make_ctx(days_past_due=10, segment="Z")
        cond = {
            "days_past_due": {"op": "<=", "value": 15},
            "segment": {"op": "in", "value": ["A", "B"]},  # ← falla
        }
        assert _evaluate_conditions(cond, ctx) is False

    def test_first_false_short_circuits(self):
        ctx = make_ctx(days_past_due=99, segment="Z")
        cond = {
            "days_past_due": {"op": "<=", "value": 15},  # ← falla primero
            "segment": {"op": "in", "value": ["A", "B"]},
        }
        assert _evaluate_conditions(cond, ctx) is False


# ---------------------------------------------------------------------------
# 4. Determinismo: _safe_compute
# ---------------------------------------------------------------------------

class TestSafeComputeDeterminism:

    def test_multiplication_deterministic(self):
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        results = {_safe_compute("outstanding_balance * 0.10", ctx) for _ in range(30)}
        assert len(results) == 1

    def test_division_deterministic(self):
        ctx = make_ctx(outstanding_balance=Decimal("3000"))
        results = {_safe_compute("outstanding_balance / 3", ctx) for _ in range(30)}
        assert len(results) == 1

    def test_chained_ops_deterministic(self):
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        results = {_safe_compute("outstanding_balance / 12 * 2", ctx) for _ in range(20)}
        assert len(results) == 1


# ---------------------------------------------------------------------------
# 5. Precisión: _safe_compute aritmética
# ---------------------------------------------------------------------------

class TestSafeComputePrecision:

    def test_multiplication_exact(self):
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        assert _safe_compute("outstanding_balance * 0.10", ctx) == 120.0

    def test_division_exact(self):
        ctx = make_ctx(outstanding_balance=Decimal("3000"))
        assert _safe_compute("outstanding_balance / 3", ctx) == 1000.0

    def test_rounds_to_2_decimals(self):
        ctx = make_ctx(outstanding_balance=Decimal("1000"))
        result = _safe_compute("outstanding_balance / 3", ctx)
        # 1000/3 = 333.333... → 333.33
        assert result == 333.33

    def test_division_by_zero_returns_string(self):
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        result = _safe_compute("outstanding_balance / 0", ctx)
        assert isinstance(result, str)
        assert result == "outstanding_balance / 0"

    def test_unknown_field_returns_string(self):
        ctx = make_ctx()
        result = _safe_compute("campo_inexistente / 3", ctx)
        assert isinstance(result, str)

    def test_literal_number_division(self):
        ctx = make_ctx()
        result = _safe_compute("900 / 3", ctx)
        assert result == 300.0

    def test_left_to_right_no_precedence(self):
        """2 + 3 * 4 = (2+3)*4 = 20 (no precedencia, izq→der)."""
        ctx = make_ctx()
        result = _safe_compute("2 + 3 * 4", ctx)
        assert result == 20.0

    def test_sql_injection_safe(self):
        ctx = make_ctx()
        result = _safe_compute("drop table users", ctx)
        assert isinstance(result, str)  # no ejecuta código

    def test_empty_expression_returns_empty(self):
        ctx = make_ctx()
        result = _safe_compute("", ctx)
        assert result == ""

    def test_ctx_extra_field(self):
        ctx = make_ctx()
        ctx.extra["custom_val"] = 500
        result = _safe_compute("custom_val * 2", ctx)
        assert result == 1000.0


# ---------------------------------------------------------------------------
# 6. Determinismo: _render_template
# ---------------------------------------------------------------------------

class TestRenderTemplateDeterminism:

    def test_same_template_same_result(self):
        ctx = make_ctx(client_name="Ana")
        results = {_render_template("Hola {client_name}.", ctx, {}) for _ in range(20)}
        assert len(results) == 1

    def test_with_params_deterministic(self):
        ctx = make_ctx()
        results = {
            _render_template("{months} cuotas de {amount}.", ctx, {"months": 3, "amount": 400})
            for _ in range(20)
        }
        assert len(results) == 1


# ---------------------------------------------------------------------------
# 7. Precisión: _render_template formateo
# ---------------------------------------------------------------------------

class TestRenderTemplatePrecision:

    def test_string_substitution(self):
        ctx = make_ctx(client_name="Carlos")
        result = _render_template("Hola {client_name}.", ctx, {})
        assert result == "Hola Carlos."

    def test_decimal_integer_format(self):
        """Decimal sin decimales → formateado como entero (sin .00)."""
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        result = _render_template("{outstanding_balance}", ctx, {})
        assert result == "1,200"  # sin punto decimal

    def test_decimal_with_cents(self):
        """Decimal con centavos → 2 decimales."""
        ctx = make_ctx(outstanding_balance=Decimal("1200.50"))
        result = _render_template("Saldo: {outstanding_balance}.", ctx, {})
        assert "1,200.50" in result

    def test_unknown_var_preserved(self):
        result = _render_template("Valor: {campo_inexistente}.", make_ctx(), {})
        assert "{campo_inexistente}" in result

    def test_params_take_priority_over_ctx(self):
        """Params computados tienen precedencia sobre el contexto."""
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        result = _render_template("{outstanding_balance}", ctx, {"outstanding_balance": 99})
        assert "99" in result
        assert "1,200" not in result

    def test_ctx_extra_substituted(self):
        ctx = make_ctx()
        ctx.extra["amount_due"] = "1,500"
        result = _render_template("Debe {amount_due} quetzales.", ctx, {})
        assert "1,500" in result

    def test_no_variables_unchanged(self):
        text = "Buenos días, ¿cómo está usted?"
        result = _render_template(text, make_ctx(), {})
        assert result == text


# ---------------------------------------------------------------------------
# 8. Determinismo: _compute_params
# ---------------------------------------------------------------------------

class TestComputeParamsDeterminism:

    def test_arithmetic_params_deterministic(self):
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        params = {"min_amount": "outstanding_balance * 0.10"}
        results = {str(_compute_params(params, ctx)) for _ in range(20)}
        assert len(results) == 1

    def test_static_params_unchanged(self):
        ctx = make_ctx()
        params = {"action": "call_back", "priority": "high"}
        result = _compute_params(params, ctx)
        assert result["action"] == "call_back"
        assert result["priority"] == "high"

    def test_mixed_params(self):
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        params = {"label": "pago", "amount": "outstanding_balance * 0.10"}
        result = _compute_params(params, ctx)
        assert result["label"] == "pago"
        assert result["amount"] == 120.0


# ---------------------------------------------------------------------------
# 9. Precisión: filtro por product_code en reglas
# ---------------------------------------------------------------------------

class TestProductCodeFilter:

    def test_rule_matches_correct_product(self):
        rule = make_rule(product_code="TC-BAM-GOLD", next_state="PAGO_TOTAL")
        store = make_store(rule)
        engine = DecisionEngine(store)
        ctx = make_ctx(product_code="TC-BAM-GOLD")
        result = engine.resolve(ctx)
        assert result.path == "fast_path"
        assert result.next_state == "PAGO_TOTAL"

    def test_rule_skips_wrong_product(self):
        rule = make_rule(product_code="TC-BAM-GOLD")
        store = make_store(rule)
        engine = DecisionEngine(store)
        ctx = make_ctx(product_code="OTRO-PRODUCTO")
        result = engine.resolve(ctx)
        assert result.path == "llm_fallback"  # no match → fallback

    def test_rule_none_product_matches_any(self):
        rule = make_rule(product_code=None, next_state="PAGO_TOTAL")
        store = make_store(rule)
        engine = DecisionEngine(store)
        for product in ["TC-BAM-GOLD", "OTRO", ""]:
            ctx = make_ctx(product_code=product)
            result = engine.resolve(ctx)
            assert result.path == "fast_path", f"product_code={product!r} debería matchear"


# ---------------------------------------------------------------------------
# 10. Precisión: prioridad de reglas
# ---------------------------------------------------------------------------

class TestRulePriorityPrecision:

    def test_higher_priority_wins(self):
        rule_low = make_rule(rule_id="low",  priority=5,  next_state="ESTADO_LOW",
                              conditions={"days_past_due": {"op": "<=", "value": 30}})
        rule_high = make_rule(rule_id="high", priority=20, next_state="ESTADO_HIGH",
                               conditions={"days_past_due": {"op": "<=", "value": 30}})
        store = make_store(rule_high, rule_low)
        engine = DecisionEngine(store)
        ctx = make_ctx(days_past_due=10)
        result = engine.resolve(ctx)
        assert result.rule_id == "high"
        assert result.next_state == "ESTADO_HIGH"

    def test_lower_priority_used_when_higher_fails_condition(self):
        rule_high = make_rule(rule_id="high", priority=20, next_state="ESTADO_HIGH",
                               conditions={"days_past_due": {"op": "<=", "value": 5}})
        rule_low = make_rule(rule_id="low",  priority=5,  next_state="ESTADO_LOW",
                              conditions={"days_past_due": {"op": "<=", "value": 30}})
        store = make_store(rule_high, rule_low)
        engine = DecisionEngine(store)
        ctx = make_ctx(days_past_due=10)  # no pasa condición de high
        result = engine.resolve(ctx)
        assert result.rule_id == "low"
        assert result.next_state == "ESTADO_LOW"

    def test_priority_deterministic_repeated_calls(self):
        rule_low = make_rule(rule_id="low",  priority=5,  next_state="LOW")
        rule_high = make_rule(rule_id="high", priority=20, next_state="HIGH")
        store = make_store(rule_high, rule_low)
        engine = DecisionEngine(store)
        ctx = make_ctx()
        results = {engine.resolve(ctx).rule_id for _ in range(20)}
        assert results == {"high"}


# ---------------------------------------------------------------------------
# 11. Determinismo: engine.resolve() path y next_state
# ---------------------------------------------------------------------------

class TestResolvePathDeterminism:

    def test_fast_path_deterministic(self):
        rule = make_rule(next_state="PAGO_TOTAL")
        engine = DecisionEngine(make_store(rule))
        ctx = make_ctx()
        paths = {engine.resolve(ctx).path for _ in range(20)}
        next_states = {engine.resolve(ctx).next_state for _ in range(20)}
        assert paths == {"fast_path"}
        assert next_states == {"PAGO_TOTAL"}

    def test_llm_fallback_deterministic_path(self):
        rule = make_rule(needs_llm=True, templates=[], strategy_prompt="Sé empático.")
        engine = DecisionEngine(make_store(rule))
        ctx = make_ctx()
        paths = {engine.resolve(ctx).path for _ in range(20)}
        assert paths == {"llm_fallback"}

    def test_escalation_deterministic(self):
        rule = make_rule(
            escalation={"reason": "client_request", "target_queue": "supervisor", "priority": "high"},
            needs_llm=False,
            next_state="CIERRE",
        )
        engine = DecisionEngine(make_store(rule))
        ctx = make_ctx()
        paths = {engine.resolve(ctx).path for _ in range(20)}
        assert paths == {"escalation"}

    def test_no_match_fallback_deterministic(self):
        store = make_store()  # sin reglas
        engine = DecisionEngine(store)
        ctx = make_ctx()
        paths = {engine.resolve(ctx).path for _ in range(20)}
        assert paths == {"llm_fallback"}

    def test_resolve_rule_id_deterministic(self):
        rule = make_rule(rule_id="regla_unica")
        engine = DecisionEngine(make_store(rule))
        ctx = make_ctx()
        ids = {engine.resolve(ctx).rule_id for _ in range(20)}
        assert ids == {"regla_unica"}


# ---------------------------------------------------------------------------
# 12. Precisión: _try_objections — mapeo de intents y filtro de segmento
# ---------------------------------------------------------------------------

class TestObjectionHandlerPrecision:

    @pytest.mark.parametrize("intent,should_match", [
        ("cant_pay",       True),
        ("tiene_dificultad", True),   # alias de cant_pay
        ("already_paid",   False),    # distinto tipo, no hay handler
        ("unknown_intent", False),    # no en el mapa
    ])
    def test_intent_mapping(self, intent, should_match):
        handler = make_objection(objection_type="cant_pay")
        engine = DecisionEngine(make_store(objections=[handler]))
        ctx = make_ctx(intent=intent, state="PAGO_TOTAL")
        result = engine.resolve(ctx)
        if should_match:
            assert result.path == "fast_path"
            assert result.action == "offer_minimum"
        else:
            assert result.path == "llm_fallback"

    def test_segment_filter_match(self):
        handler = make_objection(segment_filter=["A", "B"])
        engine = DecisionEngine(make_store(objections=[handler]))
        ctx = make_ctx(intent="cant_pay", state="PAGO_TOTAL", segment="A")
        result = engine.resolve(ctx)
        assert result.path == "fast_path"

    def test_segment_filter_no_match(self):
        handler = make_objection(segment_filter=["A", "B"])
        engine = DecisionEngine(make_store(objections=[handler]))
        ctx = make_ctx(intent="cant_pay", state="PAGO_TOTAL", segment="Z")
        result = engine.resolve(ctx)
        assert result.path == "llm_fallback"  # handler skipped → fallback

    def test_objection_condition_boundary(self):
        handler = make_objection(
            conditions={"days_past_due": {"op": "<=", "value": 20}}
        )
        engine = DecisionEngine(make_store(objections=[handler]))

        ctx_pass = make_ctx(intent="cant_pay", days_past_due=20, state="PAGO_TOTAL")
        ctx_fail = make_ctx(intent="cant_pay", days_past_due=21, state="PAGO_TOTAL")

        assert engine.resolve(ctx_pass).path == "fast_path"
        assert engine.resolve(ctx_fail).path == "llm_fallback"

    def test_objection_computes_min_amount(self):
        handler = make_objection(
            action_params={"min_amount": "outstanding_balance * 0.10"},
            response_templates=["{min_amount}"],
        )
        engine = DecisionEngine(make_store(objections=[handler]))
        ctx = make_ctx(intent="cant_pay", state="PAGO_TOTAL", outstanding_balance=Decimal("2000"))
        result = engine.resolve(ctx)
        assert result.variables["min_amount"] == 200.0


# ---------------------------------------------------------------------------
# 13. Precisión: KnowledgeStore lookup
# ---------------------------------------------------------------------------

class TestKnowledgeStorePrecision:

    def test_exact_key_lookup(self):
        rule = make_rule(campaign_id="camp1", state="STATE_A", intent="intent_x")
        store = make_store(rule)
        found = store.get_rules("camp1", "STATE_A", "intent_x")
        assert len(found) == 1
        assert found[0].rule_id == "r1"

    def test_wrong_campaign_returns_empty(self):
        rule = make_rule(campaign_id="camp1", state="STATE_A", intent="intent_x")
        store = make_store(rule)
        assert store.get_rules("camp_OTHER", "STATE_A", "intent_x") == []

    def test_wrong_state_returns_empty(self):
        rule = make_rule(campaign_id="camp1", state="STATE_A", intent="intent_x")
        store = make_store(rule)
        assert store.get_rules("camp1", "STATE_B", "intent_x") == []

    def test_wrong_intent_returns_empty(self):
        rule = make_rule(campaign_id="camp1", state="STATE_A", intent="intent_x")
        store = make_store(rule)
        assert store.get_rules("camp1", "STATE_A", "intent_y") == []

    def test_rule_count_exact(self):
        rules = [make_rule(rule_id=f"r{i}") for i in range(5)]
        store = make_store(*rules)
        assert store.rule_count == 5

    def test_empty_store_returns_empty_list(self):
        store = KnowledgeStore()
        assert store.get_rules("any", "any", "any") == []
        assert store.get_objection_handlers("any", "any") == []


# ---------------------------------------------------------------------------
# 14. Precisión: eventos y escalación
# ---------------------------------------------------------------------------

class TestEventAndEscalationPrecision:

    def test_events_passed_through_exactly(self):
        events = [{"event_type": "PURCHASE_INTENT_HIGH", "priority": "high"}]
        rule = make_rule(events=events, needs_llm=True, templates=[], strategy_prompt="x")
        engine = DecisionEngine(make_store(rule))
        result = engine.resolve(make_ctx())
        assert result.events == events

    def test_no_events_returns_none(self):
        rule = make_rule(events=None)
        engine = DecisionEngine(make_store(rule))
        result = engine.resolve(make_ctx())
        assert result.events is None

    def test_escalation_dict_passed_through(self):
        escalation = {"reason": "client_request", "target_queue": "supervisor", "priority": "high"}
        rule = make_rule(escalation=escalation, needs_llm=False)
        engine = DecisionEngine(make_store(rule))
        result = engine.resolve(make_ctx())
        assert result.escalation == escalation
        assert result.path == "escalation"


# ---------------------------------------------------------------------------
# 15. Precisión: variables en DecisionResult
# ---------------------------------------------------------------------------

class TestDecisionResultVariablesPrecision:

    def test_computed_params_in_variables(self):
        rule = make_rule(
            action_params={"min_amount": "outstanding_balance * 0.10"},
        )
        engine = DecisionEngine(make_store(rule))
        ctx = make_ctx(outstanding_balance=Decimal("1200"))
        result = engine.resolve(ctx)
        assert result.variables["min_amount"] == 120.0

    def test_static_params_in_variables(self):
        rule = make_rule(action_params={"months": 6, "rate": "0.15"})
        engine = DecisionEngine(make_store(rule))
        result = engine.resolve(make_ctx())
        assert result.variables["months"] == 6

    def test_no_match_includes_intent_and_state(self):
        engine = DecisionEngine(make_store())
        ctx = make_ctx(state="ESTADO_X", intent="intent_y")
        result = engine.resolve(ctx)
        assert result.variables["original_intent"] == "intent_y"
        assert result.variables["state"] == "ESTADO_X"


# ---------------------------------------------------------------------------
# 16. Velocidad: 1000 resolves < 1 segundo
# ---------------------------------------------------------------------------

class TestResolveSpeed:

    def test_1000_resolves_under_1_second(self):
        rules = [
            make_rule(rule_id="r1", priority=20,
                      conditions={"days_past_due": {"op": "<=", "value": 15}}),
            make_rule(rule_id="r2", priority=10,
                      conditions={"days_past_due": {"op": ">", "value": 15}},
                      next_state="ASEGURAR_FECHA_HORA"),
        ]
        store = make_store(*rules)
        engine = DecisionEngine(store)
        ctx = make_ctx(days_past_due=10)

        start = time.monotonic()
        for _ in range(1000):
            engine.resolve(ctx)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert elapsed_ms < 1000, f"1000 resolves tardaron {elapsed_ms:.1f}ms (límite: 1000ms)"
