"""
Tests del DecisionEngineAdapter.

Verifica:
- async→sync bridge (run_in_executor) funciona sin bloquear el event loop
- Timeout 2s → AdapterResult(resolved=False, fallback_reason="timeout"), sin excepción
- Errores del engine → fallback, sin excepción
- Fast path: decision tiene script_override, needs_llm=False
- LLM acotado: decision tiene strategy_prompt, needs_llm=True
- Escalación: decision tiene escalation dict, path="escalation"
- FakeGoldenBridge: simula la sesión de GB sin levantar Modal ni WebSocket
- Concurrencia: 10 resolves simultáneos sin deadlock ni condición de carrera
- _build_session_context: mapeo español↔inglés de campos
- _format_decision: contrato de claves garantizado
"""
import asyncio
import time
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from src.decision_engine.adapter import (
    AdapterResult,
    DecisionEngineAdapter,
    RuntimeSnapshot,
    _build_session_context,
    _format_decision,
    _to_decimal,
    _to_int,
)
from src.decision_engine.engine import (
    DecisionEngine,
    DecisionResult,
    KnowledgeStore,
    ObjectionHandler,
    Rule,
    SessionContext,
)


# ---------------------------------------------------------------------------
# FakeGoldenBridge — simula session de GB sin levantar Modal
# ---------------------------------------------------------------------------

class FakeGoldenBridge:
    """
    Simula suficiente de GoldenBridge para testear el Adapter de forma aislada.

    Registra todas las llamadas que el código de integración haría:
    - set_variables: variables actualizadas desde engine
    - fired_events: eventos disparados (CallEventNotification)
    - transitions: estados destino pedidos por el engine
    - tts_texts: textos enviados a TTS (fast path)
    - llm_calls: llamadas al LLM (llm acotado con strategy_prompt)
    """

    def __init__(
        self,
        campaign_id: str = "bam_mora30",
        state: str = "ESCUCHA_CLIENTE",
        variables: dict | None = None,
        session_id: str = "fake-session-001",
    ):
        self.campaign_id = campaign_id
        self.current_state = state
        self.variables = dict(variables or {})
        self.session_id = session_id

        # Registros de efectos
        self.fired_events: list[dict] = []
        self.transitions: list[str] = []
        self.tts_texts: list[str] = []
        self.llm_calls: list[dict] = []
        self.escalations: list[dict] = []

    def set_variables(self, new_vars: dict) -> None:
        self.variables.update(new_vars)

    async def fire_event(self, event: dict) -> None:
        self.fired_events.append(event)

    async def transition_to(self, state: str) -> None:
        self.transitions.append(state)
        self.current_state = state

    async def speak(self, text: str) -> None:
        self.tts_texts.append(text)

    async def llm_with_strategy(self, strategy_prompt: str, variables: dict) -> str:
        self.llm_calls.append({"strategy": strategy_prompt, "variables": variables})
        return "respuesta fake del LLM"

    async def escalate(self, escalation: dict) -> None:
        self.escalations.append(escalation)

    async def apply_decision(self, decision: dict) -> None:
        """
        Aplica un AdapterResult.decision a esta fake session.
        Replica lo que haría websocket_server.py al recibir el resultado del engine.
        """
        if decision.get("variables"):
            self.set_variables(decision["variables"])

        if decision.get("events"):
            for event in decision["events"]:
                await self.fire_event(event)

        if decision.get("escalation"):
            await self.escalate(decision["escalation"])
            return

        if decision.get("next_state"):
            await self.transition_to(decision["next_state"])

        if not decision.get("needs_llm"):
            # Fast path: TTS directo
            if decision.get("script_override"):
                await self.speak(decision["script_override"])
        else:
            # LLM acotado
            await self.llm_with_strategy(
                decision.get("strategy_prompt", ""),
                decision.get("variables", {}),
            )


# ---------------------------------------------------------------------------
# Helpers de fixtures
# ---------------------------------------------------------------------------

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


def make_store(*rules: Rule, objections: list | None = None) -> KnowledgeStore:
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


def make_snapshot(
    *,
    campaign_id: str = "bam_mora30",
    runtime_version_id: int = 1,
    decision_rules_version: int = 1,
    ready_for_traffic: bool = True,
    mode_by_state: dict[str, str] | None = None,
    mapping_by_state: dict[tuple[str, str], str] | None = None,
) -> RuntimeSnapshot:
    return RuntimeSnapshot(
        campaign_id=campaign_id,
        runtime_version_id=runtime_version_id,
        decision_rules_version=decision_rules_version,
        ready_for_traffic=ready_for_traffic,
        mode_by_state=mode_by_state
        if mode_by_state is not None
        else {
            "ESCUCHA_CLIENTE": "router_mapping",
            "s": "router_mapping",
        },
        mapping_by_state=mapping_by_state
        if mapping_by_state is not None
        else {
            ("ESCUCHA_CLIENTE", "acepta_pagar"): "acepta_pagar",
            ("ESCUCHA_CLIENTE", "rechaza"): "rechaza",
            ("s", "i"): "i",
        },
    )


def make_adapter(*rules: Rule, timeout: float = 2.0) -> DecisionEngineAdapter:
    store = make_store(*rules)
    engine = DecisionEngine(store)
    return DecisionEngineAdapter(
        engine,
        runtime_snapshots=[make_snapshot()],
        timeout=timeout,
    )


# Variables de sesión en formato GoldenBridge (strings)
GB_SESSION_VARS = {
    "customer_id": "C001",
    "dias_mora": "10",
    "amount_due": "1200.00",
    "segmento_cliente": "A",
    "product_code": "TC-BAM-GOLD",
    "client_name": "María López",
    "turn_count": "3",
}


# ---------------------------------------------------------------------------
# 1. Resolución correcta — fast path
# ---------------------------------------------------------------------------

class TestAdapterFastPath:

    @pytest.mark.asyncio
    async def test_resolved_true_on_match(self):
        adapter = make_adapter(make_rule())
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.95,
            session_variables=GB_SESSION_VARS,
            session_id="sess-001",
        )
        assert result.resolved is True
        assert result.decision is not None
        assert result.fallback_reason is None

    @pytest.mark.asyncio
    async def test_fast_path_decision_keys(self):
        adapter = make_adapter(make_rule())
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.95,
            session_variables=GB_SESSION_VARS,
        )
        d = result.decision
        # Contrato de claves — todas deben estar presentes
        required_keys = {
            "action", "next_state", "script_override", "needs_llm",
            "strategy_prompt", "filler_text", "variables", "events",
            "escalation", "path", "rule_id", "rule_version", "resolve_ms",
        }
        assert required_keys == set(d.keys())

    @pytest.mark.asyncio
    async def test_fast_path_values(self):
        adapter = make_adapter(make_rule(next_state="PAGO_TOTAL"))
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.95,
            session_variables=GB_SESSION_VARS,
        )
        d = result.decision
        assert d["path"] == "fast_path"
        assert d["needs_llm"] is False
        assert d["next_state"] == "PAGO_TOTAL"
        assert d["script_override"] is not None
        assert d["strategy_prompt"] is None

    @pytest.mark.asyncio
    async def test_resolve_ms_is_non_negative(self):
        adapter = make_adapter(make_rule())
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.95,
            session_variables=GB_SESSION_VARS,
        )
        assert isinstance(result.resolve_ms, float)
        assert result.resolve_ms >= 0


# ---------------------------------------------------------------------------
# 2. LLM acotado
# ---------------------------------------------------------------------------

class TestAdapterLLMFallback:

    @pytest.mark.asyncio
    async def test_llm_acotado_path(self):
        rule = make_rule(
            needs_llm=True,
            templates=[],
            strategy_prompt="Usa tono empático. Máximo 2 oraciones.",
            next_state="NEGOCIACION_OBJECIONES",
        )
        adapter = make_adapter(rule)
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )
        d = result.decision
        assert result.resolved is True
        assert d["path"] == "llm_fallback"
        assert d["needs_llm"] is True
        assert d["strategy_prompt"] is not None
        assert d["script_override"] is None

    @pytest.mark.asyncio
    async def test_no_match_llm_fallback(self):
        """Sin reglas → engine devuelve llm_fallback con strategy genérico."""
        adapter = make_adapter()  # sin reglas
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )
        d = result.decision
        assert result.resolved is True
        assert d["path"] == "llm_fallback"
        assert d["needs_llm"] is True
        assert "No hay regla definida" in d["strategy_prompt"]


# ---------------------------------------------------------------------------
# 3. Escalación
# ---------------------------------------------------------------------------

class TestAdapterEscalation:

    @pytest.mark.asyncio
    async def test_escalation_path(self):
        rule = make_rule(
            escalation={"reason": "client_request", "target_queue": "supervisor", "priority": "high"},
            events=[{"event_type": "ESCALATION", "priority": "high"}],
            next_state="CIERRE_ESCALACION",
        )
        adapter = make_adapter(rule)
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )
        d = result.decision
        assert result.resolved is True
        assert d["path"] == "escalation"
        assert d["escalation"]["target_queue"] == "supervisor"
        assert d["next_state"] == "CIERRE_ESCALACION"
        assert d["events"] is not None
        assert len(d["events"]) == 1


# ---------------------------------------------------------------------------
# 4. Timeout — el caso más crítico del Adapter
# ---------------------------------------------------------------------------

class TestAdapterTimeout:

    @pytest.mark.asyncio
    async def test_timeout_returns_fallback(self):
        """Engine lento → timeout → resolved=False, sin excepción."""
        import time as _time

        def slow_resolve(ctx):
            _time.sleep(0.5)  # más que el timeout
            raise RuntimeError("no debería llegar aquí")

        engine = MagicMock()
        engine.resolve = slow_resolve
        engine.health.return_value = {"status": "ok", "rules_loaded": 0, "knowledge_version": "test"}

        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[make_snapshot()],
            timeout=0.05,
        )  # 50ms timeout
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )

        assert result.resolved is False
        assert result.fallback_reason == "timeout"
        assert result.decision is None

    @pytest.mark.asyncio
    async def test_timeout_does_not_raise(self):
        """El caller nunca recibe una excepción, siempre un AdapterResult."""
        engine = MagicMock()
        engine.resolve = lambda ctx: __import__("time").sleep(1)
        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[make_snapshot(campaign_id="x")],
            timeout=0.01,
        )

        # No debe lanzar excepción
        result = await adapter.resolve(
            campaign_id="x", state="s", intent="i",
            intent_confidence=0.9, session_variables={},
        )
        assert isinstance(result, AdapterResult)
        assert result.resolved is False

    @pytest.mark.asyncio
    async def test_timeout_resolve_ms_reflects_elapsed(self):
        """resolve_ms debe ser aproximadamente igual al timeout configurado."""
        engine = MagicMock()
        engine.resolve = lambda ctx: __import__("time").sleep(1)
        timeout = 0.1
        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[make_snapshot(campaign_id="x")],
            timeout=timeout,
        )

        result = await adapter.resolve(
            campaign_id="x", state="s", intent="i",
            intent_confidence=0.9, session_variables={},
        )
        # Debe estar cerca del timeout (dentro de 200ms de margen)
        assert result.resolve_ms >= timeout * 1000 - 50


# ---------------------------------------------------------------------------
# 5. Errores del engine → fallback sin excepción
# ---------------------------------------------------------------------------

class TestAdapterErrorHandling:

    @pytest.mark.asyncio
    async def test_engine_exception_returns_fallback(self):
        engine = MagicMock()
        engine.resolve.side_effect = ValueError("error simulado en engine")

        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[make_snapshot()],
            timeout=2.0,
        )
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )

        assert result.resolved is False
        assert "ValueError" in result.fallback_reason
        assert "error simulado" in result.fallback_reason
        assert result.decision is None

    @pytest.mark.asyncio
    async def test_engine_runtime_error_returns_fallback(self):
        engine = MagicMock()
        engine.resolve.side_effect = RuntimeError("DB connection lost")

        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[make_snapshot(campaign_id="x")],
            timeout=2.0,
        )
        result = await adapter.resolve(
            campaign_id="x", state="s", intent="i",
            intent_confidence=0.9, session_variables={},
        )

        assert result.resolved is False
        assert result.fallback_reason is not None
        assert isinstance(result, AdapterResult)


# ---------------------------------------------------------------------------
# 6. Runtime snapshot — contrato runtime en memoria
# ---------------------------------------------------------------------------

class TestAdapterRuntimeSnapshot:

    @pytest.mark.asyncio
    async def test_runtime_not_ready_returns_hard_failure(self):
        store = make_store(make_rule())
        adapter = DecisionEngineAdapter(
            DecisionEngine(store),
            runtime_snapshots=[make_snapshot(ready_for_traffic=False)],
        )

        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )

        assert result.resolved is False
        assert result.fallback_reason == "runtime_not_ready_for_traffic"
        assert result.hard_failure is True

    @pytest.mark.asyncio
    async def test_unmapped_router_intent_returns_hard_failure(self):
        store = make_store(make_rule())
        adapter = DecisionEngineAdapter(
            DecisionEngine(store),
            runtime_snapshots=[make_snapshot(mapping_by_state={})],
        )

        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )

        assert result.resolved is False
        assert result.fallback_reason == "unmapped_router_intent"
        assert result.hard_failure is True

    @pytest.mark.asyncio
    async def test_llm_extractor_policy_short_circuits_engine(self):
        engine = MagicMock()
        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[
                make_snapshot(
                    mode_by_state={"ESCUCHA_CLIENTE": "llm_extractor"},
                    mapping_by_state={},
                )
            ],
        )

        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )

        assert result.resolved is False
        assert result.fallback_reason == "llm_extractor_required"
        assert result.hard_failure is False
        engine.resolve.assert_not_called()

    @pytest.mark.asyncio
    async def test_terminal_policy_short_circuits_engine(self):
        engine = MagicMock()
        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[
                make_snapshot(
                    mode_by_state={"ESCUCHA_CLIENTE": "terminal"},
                    mapping_by_state={},
                )
            ],
        )

        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
        )

        assert result.resolved is False
        assert result.fallback_reason == "terminal_state"
        assert result.hard_failure is False
        engine.resolve.assert_not_called()

    @pytest.mark.asyncio
    async def test_session_is_pinned_to_runtime_snapshot(self):
        rule_v1 = make_rule(
            rule_id="r_v1",
            version=1,
            next_state="PAGO_TOTAL",
        )
        rule_v2 = make_rule(
            rule_id="r_v2",
            version=2,
            next_state="PAGO_MINIMO",
        )
        adapter = make_adapter(rule_v1, rule_v2)

        first = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
            session_id="sess-pin",
        )

        adapter.replace_runtime_snapshots([
            make_snapshot(runtime_version_id=2, decision_rules_version=2)
        ])

        pinned = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
            session_id="sess-pin",
        )
        fresh = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=GB_SESSION_VARS,
            session_id="sess-new",
        )

        assert first.decision["next_state"] == "PAGO_TOTAL"
        assert pinned.decision["next_state"] == "PAGO_TOTAL"
        assert fresh.decision["next_state"] == "PAGO_MINIMO"


# ---------------------------------------------------------------------------
# 7. FakeGoldenBridge — integración completa sin Modal
# ---------------------------------------------------------------------------

class TestFakeGoldenBridgeIntegration:

    @pytest.mark.asyncio
    async def test_fast_path_applies_to_fake_gb(self):
        """fast_path: GB debe hacer TTS directo, no llamar al LLM."""
        rule = make_rule(
            next_state="PAGO_TOTAL",
            templates=["Su saldo de {outstanding_balance} quetzales está vencido."],
        )
        adapter = make_adapter(rule)
        gb = FakeGoldenBridge(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            variables=GB_SESSION_VARS,
        )

        result = await adapter.resolve(
            campaign_id=gb.campaign_id,
            state=gb.current_state,
            intent="acepta_pagar",
            intent_confidence=0.95,
            session_variables=gb.variables,
            session_id=gb.session_id,
        )
        assert result.resolved
        await gb.apply_decision(result.decision)

        # Verificar efectos en FakeGB
        assert gb.current_state == "PAGO_TOTAL"
        assert len(gb.tts_texts) == 1
        assert "1,200" in gb.tts_texts[0]
        assert len(gb.llm_calls) == 0  # no LLM en fast path

    @pytest.mark.asyncio
    async def test_llm_acotado_applies_to_fake_gb(self):
        """LLM acotado: GB debe llamar al LLM con strategy_prompt."""
        rule = make_rule(
            needs_llm=True,
            templates=[],
            strategy_prompt="Usa tono empático. Cliente con mora temprana.",
            next_state="NEGOCIACION_OBJECIONES",
        )
        adapter = make_adapter(rule)
        gb = FakeGoldenBridge(variables=GB_SESSION_VARS)

        result = await adapter.resolve(
            campaign_id=gb.campaign_id,
            state=gb.current_state,
            intent="acepta_pagar",
            intent_confidence=0.88,
            session_variables=gb.variables,
            session_id=gb.session_id,
        )
        assert result.resolved
        await gb.apply_decision(result.decision)

        assert gb.current_state == "NEGOCIACION_OBJECIONES"
        assert len(gb.llm_calls) == 1
        assert "empático" in gb.llm_calls[0]["strategy"]
        assert len(gb.tts_texts) == 0  # no TTS directo en LLM acotado

    @pytest.mark.asyncio
    async def test_events_fired_in_fake_gb(self):
        """Eventos del engine se disparan en la sesión de GB."""
        events = [
            {"event_type": "PURCHASE_INTENT_HIGH", "priority": "high"},
            {"event_type": "MORA_TEMPRANA", "priority": "medium"},
        ]
        rule = make_rule(events=events)
        adapter = make_adapter(rule)
        gb = FakeGoldenBridge(variables=GB_SESSION_VARS)

        result = await adapter.resolve(
            campaign_id=gb.campaign_id,
            state=gb.current_state,
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=gb.variables,
        )
        assert result.resolved
        await gb.apply_decision(result.decision)

        assert len(gb.fired_events) == 2
        assert gb.fired_events[0]["event_type"] == "PURCHASE_INTENT_HIGH"

    @pytest.mark.asyncio
    async def test_escalation_applied_in_fake_gb(self):
        """Escalación detiene el flujo (no hay TTS ni LLM)."""
        rule = make_rule(
            escalation={"reason": "client_request", "target_queue": "supervisor", "priority": "high"},
            next_state="CIERRE_ESCALACION",
        )
        adapter = make_adapter(rule)
        gb = FakeGoldenBridge(variables=GB_SESSION_VARS)

        result = await adapter.resolve(
            campaign_id=gb.campaign_id,
            state=gb.current_state,
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=gb.variables,
        )
        assert result.resolved
        await gb.apply_decision(result.decision)

        assert len(gb.escalations) == 1
        assert gb.escalations[0]["target_queue"] == "supervisor"
        # Escalación detiene el flujo — no debe haber TTS ni LLM
        assert len(gb.tts_texts) == 0
        assert len(gb.llm_calls) == 0

    @pytest.mark.asyncio
    async def test_variables_updated_in_fake_gb(self):
        """Variables calculadas por el engine se setean en session.variables."""
        rule = make_rule(
            action_params={"min_amount": "outstanding_balance * 0.10"},
        )
        adapter = make_adapter(rule)
        gb = FakeGoldenBridge(variables={**GB_SESSION_VARS, "amount_due": "2000"})

        result = await adapter.resolve(
            campaign_id=gb.campaign_id,
            state=gb.current_state,
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=gb.variables,
        )
        assert result.resolved
        await gb.apply_decision(result.decision)

        # outstanding_balance=2000 → min_amount=200
        assert gb.variables.get("min_amount") == 200.0

    @pytest.mark.asyncio
    async def test_fallback_no_side_effects_in_fake_gb(self):
        """Cuando el engine falla, GB no debe tener efectos colaterales."""
        engine = MagicMock()
        engine.resolve.side_effect = RuntimeError("fallo del engine")
        adapter = DecisionEngineAdapter(
            engine,
            runtime_snapshots=[make_snapshot()],
            timeout=2.0,
        )
        gb = FakeGoldenBridge(variables=GB_SESSION_VARS)

        result = await adapter.resolve(
            campaign_id=gb.campaign_id,
            state=gb.current_state,
            intent="acepta_pagar",
            intent_confidence=0.9,
            session_variables=gb.variables,
        )

        # No aplicar si resolved=False
        if not result.resolved:
            pass  # GoldenBridge continúa flujo LLM normal

        assert gb.current_state == "ESCUCHA_CLIENTE"  # sin cambios
        assert len(gb.tts_texts) == 0
        assert len(gb.fired_events) == 0


# ---------------------------------------------------------------------------
# 7. Concurrencia — 10 resolves simultáneos
# ---------------------------------------------------------------------------

class TestAdapterConcurrency:

    @pytest.mark.asyncio
    async def test_concurrent_resolves_no_deadlock(self):
        """10 resolves concurrentes deben completar sin deadlock."""
        rule = make_rule()
        adapter = make_adapter(rule)

        tasks = [
            adapter.resolve(
                campaign_id="bam_mora30",
                state="ESCUCHA_CLIENTE",
                intent="acepta_pagar",
                intent_confidence=0.9,
                session_variables=GB_SESSION_VARS,
                session_id=f"sess-{i}",
            )
            for i in range(10)
        ]

        results = await asyncio.gather(*tasks)

        assert len(results) == 10
        assert all(r.resolved is True for r in results)

    @pytest.mark.asyncio
    async def test_concurrent_resolves_same_result(self):
        """Concurrencia no debe causar contaminación entre sesiones."""
        rule = make_rule(next_state="PAGO_TOTAL")
        adapter = make_adapter(rule)

        tasks = [
            adapter.resolve(
                campaign_id="bam_mora30",
                state="ESCUCHA_CLIENTE",
                intent="acepta_pagar",
                intent_confidence=0.9,
                session_variables=GB_SESSION_VARS,
            )
            for _ in range(10)
        ]
        results = await asyncio.gather(*tasks)

        next_states = {r.decision["next_state"] for r in results}
        assert next_states == {"PAGO_TOTAL"}

    @pytest.mark.asyncio
    async def test_mixed_concurrent_sessions(self):
        """Sesiones con distintos intents no se contaminan entre sí."""
        rule_acepta = make_rule(
            rule_id="r_acepta",
            intent="acepta_pagar",
            next_state="PAGO_TOTAL",
        )
        rule_rechaza = make_rule(
            rule_id="r_rechaza",
            intent="rechaza",
            next_state="NEGOCIACION_OBJECIONES",
            templates=["Entiendo su posición."],
        )
        adapter = make_adapter(rule_acepta, rule_rechaza)

        tasks = (
            [
                adapter.resolve(
                    campaign_id="bam_mora30",
                    state="ESCUCHA_CLIENTE",
                    intent="acepta_pagar",
                    intent_confidence=0.9,
                    session_variables=GB_SESSION_VARS,
                    session_id=f"acepta-{i}",
                )
                for i in range(5)
            ]
            + [
                adapter.resolve(
                    campaign_id="bam_mora30",
                    state="ESCUCHA_CLIENTE",
                    intent="rechaza",
                    intent_confidence=0.9,
                    session_variables=GB_SESSION_VARS,
                    session_id=f"rechaza-{i}",
                )
                for i in range(5)
            ]
        )

        results = await asyncio.gather(*tasks)
        acepta_results = results[:5]
        rechaza_results = results[5:]

        assert all(r.decision["next_state"] == "PAGO_TOTAL" for r in acepta_results)
        assert all(r.decision["next_state"] == "NEGOCIACION_OBJECIONES" for r in rechaza_results)


# ---------------------------------------------------------------------------
# 8. _build_session_context — mapeo de campos
# ---------------------------------------------------------------------------

class TestBuildSessionContext:

    def test_spanish_field_names(self):
        """dias_mora y segmento_cliente deben mapearse correctamente."""
        ctx = _build_session_context(
            "camp1", "STATE", "intent", 0.9,
            {"dias_mora": "15", "segmento_cliente": "B", "amount_due": "500"},
        )
        assert ctx.days_past_due == 15
        assert ctx.segment == "B"
        assert ctx.outstanding_balance == Decimal("500")

    def test_english_field_names(self):
        """days_past_due y segment como alternativa en inglés."""
        ctx = _build_session_context(
            "camp1", "STATE", "intent", 0.9,
            {"days_past_due": "20", "segment": "A", "outstanding_balance": "1000"},
        )
        assert ctx.days_past_due == 20
        assert ctx.segment == "A"
        assert ctx.outstanding_balance == Decimal("1000")

    def test_spanish_takes_priority_over_english(self):
        """Si existen ambas versiones, la española tiene precedencia."""
        ctx = _build_session_context(
            "camp1", "STATE", "intent", 0.9,
            {"dias_mora": "10", "days_past_due": "99"},
        )
        assert ctx.days_past_due == 10  # español gana

    def test_string_amounts_converted_to_decimal(self):
        """amount_due como string "1200.50" debe convertirse a Decimal."""
        ctx = _build_session_context(
            "camp1", "STATE", "intent", 0.9,
            {"amount_due": "1200.50"},
        )
        assert ctx.outstanding_balance == Decimal("1200.50")
        assert isinstance(ctx.outstanding_balance, Decimal)

    def test_missing_optional_fields_use_defaults(self):
        """Campos opcionales ausentes no deben lanzar excepción."""
        ctx = _build_session_context(
            "camp1", "STATE", "intent", 0.9, {}
        )
        assert ctx.days_past_due == 0
        assert ctx.outstanding_balance == Decimal("0")
        assert ctx.segment == ""
        assert ctx.product_code == ""
        assert ctx.turn_count == 0

    def test_extra_fields_passed_through(self):
        """Campos no estándar van a ctx.extra para uso por engine."""
        ctx = _build_session_context(
            "camp1", "STATE", "intent", 0.9,
            {"campo_custom": "valor_custom", "historial_pagos": "puntual"},
        )
        assert ctx.extra.get("campo_custom") == "valor_custom"
        assert ctx.extra.get("historial_pagos") == "puntual"

    def test_campaign_id_state_intent_confidence_preserved(self):
        ctx = _build_session_context(
            "bam_mora30", "ESCUCHA_CLIENTE", "acepta_pagar", 0.92, {}
        )
        assert ctx.campaign_id == "bam_mora30"
        assert ctx.state == "ESCUCHA_CLIENTE"
        assert ctx.intent == "acepta_pagar"
        assert ctx.intent_confidence == 0.92


# ---------------------------------------------------------------------------
# 9. _format_decision — contrato de claves garantizado
# ---------------------------------------------------------------------------

class TestFormatDecision:

    def _make_result(self, **kwargs) -> DecisionResult:
        defaults = dict(
            action="go_to_payment",
            next_state="PAGO_TOTAL",
            variables={"amount": 120},
            script_override="Pague hoy.",
            needs_llm=False,
            strategy_prompt=None,
            filler_response=None,
            events=None,
            escalation=None,
            path="fast_path",
            rule_id="r1",
            rule_version=1,
            template_variant=1,
            resolve_ms=0.5,
        )
        defaults.update(kwargs)
        return DecisionResult(**defaults)

    def test_all_keys_present(self):
        d = _format_decision(self._make_result())
        required = {
            "action", "next_state", "script_override", "needs_llm",
            "strategy_prompt", "filler_text", "variables", "events",
            "escalation", "path", "rule_id", "rule_version", "resolve_ms",
        }
        assert required == set(d.keys())

    def test_filler_response_mapped_to_filler_text(self):
        """filler_response del engine → filler_text para GoldenBridge."""
        result = self._make_result(filler_response="Un momento...")
        d = _format_decision(result)
        assert d["filler_text"] == "Un momento..."
        assert "filler_response" not in d

    def test_none_variables_becomes_empty_dict(self):
        """variables=None del engine → {} para GoldenBridge (nunca None)."""
        result = self._make_result(variables=None)
        d = _format_decision(result)
        assert d["variables"] == {}

    def test_values_passed_through(self):
        result = self._make_result(
            action="offer_minimum",
            next_state="PAGO_MINIMO",
            path="escalation",
            rule_id="bam30__escucha__cant_pay",
        )
        d = _format_decision(result)
        assert d["action"] == "offer_minimum"
        assert d["next_state"] == "PAGO_MINIMO"
        assert d["path"] == "escalation"
        assert d["rule_id"] == "bam30__escucha__cant_pay"


# ---------------------------------------------------------------------------
# 10. _to_int / _to_decimal — conversión de tipos defensiva
# ---------------------------------------------------------------------------

class TestTypeConversions:

    @pytest.mark.parametrize("val,expected", [
        ("10", 10),
        (10, 10),
        (10.9, 10),
        (None, 0),
        ("abc", 0),
        ("", 0),
    ])
    def test_to_int(self, val, expected):
        assert _to_int(val) == expected

    @pytest.mark.parametrize("val,expected", [
        ("1200.50", Decimal("1200.50")),
        (1200, Decimal("1200")),
        (1200.50, Decimal("1200.5")),
        (None, Decimal("0")),
        ("abc", Decimal("0")),
    ])
    def test_to_decimal(self, val, expected):
        result = _to_decimal(val)
        assert isinstance(result, Decimal)
        assert result == expected


# ---------------------------------------------------------------------------
# 11. Health check
# ---------------------------------------------------------------------------

class TestAdapterHealth:

    def test_health_returns_dict(self):
        adapter = make_adapter(make_rule())
        h = adapter.health()
        assert isinstance(h, dict)
        assert "status" in h
        assert h["status"] == "ok"

    def test_health_includes_rules_loaded(self):
        adapter = make_adapter(make_rule(), make_rule(rule_id="r2", intent="rechaza"))
        h = adapter.health()
        assert "rules_loaded" in h
        assert h["rules_loaded"] >= 1
