"""
DecisionEngineAdapter — async bridge entre GoldenBridge y Decision Engine.

Responsabilidades:
  1. async→sync bridge via run_in_executor (engine es sync, GoldenBridge es async)
  2. Timeout 2s con fallback automático a LLM normal (nunca lanza excepción)
  3. Extracción de datos desde session.variables de GoldenBridge
  4. Formateo del resultado al dict que consume websocket_server.py
  5. Completamente testeable sin Modal, sin WebSocket, con FakeGoldenBridge

Punto de integración futuro en websocket_server.py (~línea 2801):

    if name and name.startswith("_transition_to_"):
        target_state = name.replace("_transition_to_", "")

        # HOOK @decision_engine (15 líneas)
        if target_state == "@decision_engine" and hasattr(self, "decision_adapter"):
            result = await self.decision_adapter.resolve(
                campaign_id=session.campaign_id,
                state=sm.get_current_state_name(),
                intent=detected_intent,
                intent_confidence=confidence,
                session_variables=session.variables,
                session_id=session.session_id,
            )
            if result.resolved:
                await _apply_decision(result.decision, websocket, session)
                return
            # fallback: continúa flujo LLM normal sin cambios
"""
from __future__ import annotations

import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .engine import DecisionEngine, DecisionResult, KnowledgeStore, SessionContext

logger = logging.getLogger("decision_engine.adapter")


# ── Contrato de salida ───────────────────────────────────────

@dataclass
class AdapterResult:
    """
    Resultado del Adapter para que GoldenBridge lo consuma.

    resolved=True  → engine respondió correctamente, 'decision' tiene datos
    resolved=False → timeout o error, usar flujo LLM normal sin cambios
    """
    resolved: bool
    decision: dict[str, Any] | None
    fallback_reason: str | None = None
    resolve_ms: float = 0.0


# ── Adapter ──────────────────────────────────────────────────

class DecisionEngineAdapter:
    """
    Adapter async-safe entre GoldenBridge (async) y DecisionEngine (sync).

    El engine corre en un thread separado vía run_in_executor para no bloquear
    el event loop de GoldenBridge. Si tarda más de `timeout` segundos, devuelve
    AdapterResult(resolved=False) y GoldenBridge continúa con LLM normal.

    Ejemplo de uso (en websocket_server.py, cuando esté integrado):

        adapter = DecisionEngineAdapter(engine)
        result = await adapter.resolve(
            campaign_id="bam_mora30",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.92,
            session_variables=session.variables,
            session_id=session.session_id,
        )
        if result.resolved:
            d = result.decision
            session.variables.update(d["variables"])
            if d["next_state"]:
                await sm.execute_transition(d["next_state"])
            if not d["needs_llm"]:
                await self._speak_response(ws, session, d["script_override"])
            else:
                await self._speak_with_strategy(ws, session, d)
        # resolved=False → GoldenBridge no hace nada especial, LLM normal
    """

    DEFAULT_TIMEOUT: float = 2.0

    def __init__(
        self,
        engine: DecisionEngine,
        timeout: float = DEFAULT_TIMEOUT,
        executor: ThreadPoolExecutor | None = None,
    ) -> None:
        self._engine = engine
        self._timeout = timeout
        self._executor = executor  # None → asyncio usa su default ThreadPoolExecutor

    @classmethod
    def from_db(
        cls,
        db_conn,
        timeout: float = DEFAULT_TIMEOUT,
        executor: ThreadPoolExecutor | None = None,
    ) -> "DecisionEngineAdapter":
        """Bootstrap canónico: carga DB, crea store, engine y adapter."""
        store = KnowledgeStore()
        store.load_from_db(db_conn)
        return cls(DecisionEngine(store), timeout=timeout, executor=executor)

    async def resolve(
        self,
        campaign_id: str,
        state: str,
        intent: str,
        intent_confidence: float,
        session_variables: dict[str, Any],
        session_id: str = "",
    ) -> AdapterResult:
        """
        Resuelve una decisión con timeout y fallback automático.

        Nunca lanza excepciones — siempre retorna AdapterResult.
        El caller decide qué hacer cuando resolved=False.
        """
        start = time.monotonic()

        try:
            ctx = _build_session_context(
                campaign_id, state, intent, intent_confidence, session_variables
            )

            loop = asyncio.get_running_loop()
            result: DecisionResult = await asyncio.wait_for(
                loop.run_in_executor(self._executor, self._engine.resolve, ctx),
                timeout=self._timeout,
            )

            elapsed_ms = (time.monotonic() - start) * 1000

            logger.info(
                "Decision resolved session=%s campaign=%s state=%s intent=%s "
                "path=%s next_state=%s needs_llm=%s resolve_ms=%.2f",
                session_id, campaign_id, state, intent,
                result.path, result.next_state, result.needs_llm, elapsed_ms,
            )

            return AdapterResult(
                resolved=True,
                decision=_format_decision(result),
                resolve_ms=elapsed_ms,
            )

        except asyncio.TimeoutError:
            elapsed_ms = (time.monotonic() - start) * 1000
            logger.warning(
                "Decision engine timeout — falling back to LLM session=%s timeout_s=%.2f elapsed_ms=%.2f",
                session_id, self._timeout, elapsed_ms,
            )
            return AdapterResult(
                resolved=False,
                decision=None,
                fallback_reason="timeout",
                resolve_ms=elapsed_ms,
            )

        except Exception as exc:
            elapsed_ms = (time.monotonic() - start) * 1000
            logger.error(
                "Decision engine error — falling back to LLM session=%s error=%s(%s) elapsed_ms=%.2f",
                session_id, type(exc).__name__, exc, elapsed_ms,
            )
            return AdapterResult(
                resolved=False,
                decision=None,
                fallback_reason=f"{type(exc).__name__}: {exc}",
                resolve_ms=elapsed_ms,
            )

    def health(self) -> dict[str, Any]:
        """Health check del engine subyacente (sync, llamable directamente)."""
        return self._engine.health()

    async def reload(self, db_conn) -> dict[str, Any]:
        """
        Recarga conocimiento desde DB sin bloquear el event loop de GoldenBridge.

        KnowledgeStore.load_from_db prepara los datos fuera del lock y hace swap
        bajo lock, por lo que los resolves en vuelo ven la versión anterior o la
        nueva, no una mezcla de ambas.
        """
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            self._executor, self._engine._store.load_from_db, db_conn
        )
        return self.health()


# ── Helpers ──────────────────────────────────────────────────

def _build_session_context(
    campaign_id: str,
    state: str,
    intent: str,
    intent_confidence: float,
    data: dict[str, Any],
) -> SessionContext:
    """
    Convierte session.variables de GoldenBridge (strings) a SessionContext tipado.

    Soporta nombres en español (dias_mora, segmento_cliente) y en inglés
    (days_past_due, segment) para compatibilidad con ambas convenciones.
    Todo el dict se pasa también en extra{} para campos no estándar.
    """
    return SessionContext(
        campaign_id=campaign_id,
        customer_id=data.get("customer_id"),
        state=state,
        intent=intent,
        intent_confidence=intent_confidence,
        days_past_due=_to_int(data.get("dias_mora", data.get("days_past_due", 0))),
        outstanding_balance=_to_decimal(
            data.get("amount_due", data.get("outstanding_balance", 0))
        ),
        segment=str(data.get("segmento_cliente", data.get("segment", ""))),
        product_code=str(data.get("product_code", "")),
        client_name=str(data.get("client_name", "")),
        previous_attempts=_to_int(
            data.get("contactos_previos", data.get("previous_attempts", 0))
        ),
        turn_count=_to_int(data.get("turn_count", 0)),
        extra=dict(data),  # pasa todo para campos no estándar
    )


def _format_decision(result: DecisionResult) -> dict[str, Any]:
    """
    Formatea DecisionResult al dict que GoldenBridge consume.
    Alineado con response_schema del YAML de campaña.
    """
    return {
        "action": result.action,
        "next_state": result.next_state,
        "script_override": result.script_override,
        "needs_llm": result.needs_llm,
        "strategy_prompt": result.strategy_prompt,
        "filler_text": result.filler_response,
        "variables": result.variables or {},
        "events": result.events,
        "escalation": result.escalation,
        "path": result.path,
        "rule_id": result.rule_id,
        "rule_version": result.rule_version,
        "resolve_ms": result.resolve_ms,
    }


def _to_int(val: Any) -> int:
    if val is None:
        return 0
    try:
        return int(val)
    except (ValueError, TypeError):
        return 0


def _to_decimal(val: Any) -> Decimal:
    if val is None:
        return Decimal("0")
    try:
        return Decimal(str(val))
    except Exception:
        return Decimal("0")
