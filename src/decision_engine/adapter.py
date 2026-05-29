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
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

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
    hard_failure: bool = False


@dataclass(frozen=True)
class RuntimeSnapshot:
    campaign_id: str
    runtime_version_id: int
    decision_rules_version: int
    ready_for_traffic: bool
    mode_by_state: dict[str, str]
    mapping_by_state: dict[tuple[str, str], str]


class RuntimeSnapshotLoader(Protocol):
    def load(self, db_conn: Any | None = None) -> list[RuntimeSnapshot]:
        ...


class DatabaseRuntimeSnapshotLoader:
    """
    Carga el contrato runtime activo desde DB para uso en memoria.

    Esta clase se usa en from_db()/reload(). No debe invocarse por turno: el
    hot path conversa contra RuntimeSnapshot, no contra tablas runtime.
    """

    def __init__(self, db_conn):
        self._db_conn = db_conn

    def load(self, db_conn: Any | None = None) -> list[RuntimeSnapshot]:
        conn = db_conn or self._db_conn
        cur = conn.execute(
            """
            SELECT rv.runtime_version_id,
                   rv.campaign_id,
                   rv.decision_rules_version,
                   ar.ready_for_traffic
            FROM campaign_activation_registry ar
            JOIN runtime_version rv
              ON rv.campaign_id = ar.campaign_id
             AND rv.runtime_version_id = ar.active_runtime_version_id
            WHERE rv.status = 'active'
              AND rv.validation_passed = TRUE
            """
        )
        snapshots: list[RuntimeSnapshot] = []
        for row in cur.fetchall():
            runtime_version_id = int(_row_get(row, 0, "runtime_version_id"))
            campaign_id = str(_row_get(row, 1, "campaign_id"))
            decision_rules_version = int(_row_get(row, 2, "decision_rules_version"))
            ready_for_traffic = bool(_row_get(row, 3, "ready_for_traffic"))

            snapshots.append(
                RuntimeSnapshot(
                    campaign_id=campaign_id,
                    runtime_version_id=runtime_version_id,
                    decision_rules_version=decision_rules_version,
                    ready_for_traffic=ready_for_traffic,
                    mode_by_state=self._load_modes(conn, runtime_version_id),
                    mapping_by_state=self._load_mappings(conn, runtime_version_id),
                )
            )
        return snapshots

    def _load_modes(self, conn, runtime_version_id: int) -> dict[str, str]:
        cur = conn.execute(
            """
            SELECT state, resolution_mode
            FROM campaign_state_resolution_policy
            WHERE runtime_version_id = %s
            """,
            (runtime_version_id,),
        )
        return {
            str(_row_get(row, 0, "state")): str(_row_get(row, 1, "resolution_mode"))
            for row in cur.fetchall()
        }

    def _load_mappings(self, conn, runtime_version_id: int) -> dict[tuple[str, str], str]:
        cur = conn.execute(
            """
            SELECT state, router_intent, engine_intent
            FROM campaign_intent_mapping
            WHERE runtime_version_id = %s
            """,
            (runtime_version_id,),
        )
        return {
            (
                str(_row_get(row, 0, "state")),
                str(_row_get(row, 1, "router_intent")),
            ): str(_row_get(row, 2, "engine_intent"))
            for row in cur.fetchall()
        }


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
        runtime_loader: RuntimeSnapshotLoader | None = None,
        runtime_snapshots: list[RuntimeSnapshot] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        executor: ThreadPoolExecutor | None = None,
    ) -> None:
        self._engine = engine
        self._runtime_loader = runtime_loader
        self._timeout = timeout
        self._executor = executor  # None → asyncio usa su default ThreadPoolExecutor
        self._snapshot_lock = threading.RLock()
        self._runtime_by_campaign: dict[str, RuntimeSnapshot] = {}
        self._runtime_by_key: dict[tuple[str, int], RuntimeSnapshot] = {}
        self._session_runtime_refs: dict[str, tuple[str, int]] = {}
        self.replace_runtime_snapshots(runtime_snapshots or [])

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
        runtime_loader = DatabaseRuntimeSnapshotLoader(db_conn)
        return cls(
            DecisionEngine(store),
            runtime_loader=runtime_loader,
            runtime_snapshots=runtime_loader.load(),
            timeout=timeout,
            executor=executor,
        )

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
            snapshot = self._select_runtime_snapshot(campaign_id, session_id)
            if snapshot is None:
                return AdapterResult(
                    resolved=False,
                    decision=None,
                    fallback_reason="no_active_runtime",
                    resolve_ms=(time.monotonic() - start) * 1000,
                    hard_failure=True,
                )

            if not snapshot.ready_for_traffic:
                return AdapterResult(
                    resolved=False,
                    decision=None,
                    fallback_reason="runtime_not_ready_for_traffic",
                    resolve_ms=(time.monotonic() - start) * 1000,
                    hard_failure=True,
                )

            engine_intent, fallback_reason, hard_failure = _resolve_runtime_intent(
                snapshot, state, intent
            )
            if fallback_reason is not None:
                return AdapterResult(
                    resolved=False,
                    decision=None,
                    fallback_reason=fallback_reason,
                    resolve_ms=(time.monotonic() - start) * 1000,
                    hard_failure=hard_failure,
                )

            ctx = _build_session_context(
                campaign_id,
                state,
                engine_intent,
                intent_confidence,
                session_variables,
                decision_rules_version=snapshot.decision_rules_version,
            )

            loop = asyncio.get_running_loop()
            result: DecisionResult = await asyncio.wait_for(
                loop.run_in_executor(self._executor, self._engine.resolve, ctx),
                timeout=self._timeout,
            )

            elapsed_ms = (time.monotonic() - start) * 1000

            logger.info(
                "Decision resolved session=%s campaign=%s state=%s intent=%s "
                "runtime_version=%s path=%s next_state=%s needs_llm=%s resolve_ms=%.2f",
                session_id, campaign_id, state, engine_intent, snapshot.runtime_version_id,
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
        health = self._engine.health()
        with self._snapshot_lock:
            health["active_runtime_campaigns"] = len(self._runtime_by_campaign)
            health["pinned_sessions"] = len(self._session_runtime_refs)
        return health

    async def reload(self, db_conn) -> dict[str, Any]:
        """
        Recarga conocimiento y snapshots runtime sin bloquear GoldenBridge.

        KnowledgeStore.load_from_db prepara los datos fuera del lock y hace swap
        bajo lock. Los snapshots se reemplazan atómicamente después de cargar.
        """
        def _reload_blocking() -> list[RuntimeSnapshot] | None:
            self._engine._store.load_from_db(db_conn)
            if self._runtime_loader is None:
                return None
            return self._runtime_loader.load(db_conn)

        loop = asyncio.get_running_loop()
        snapshots = await loop.run_in_executor(self._executor, _reload_blocking)
        if snapshots is not None:
            self.replace_runtime_snapshots(snapshots)
        return self.health()

    def replace_runtime_snapshots(self, snapshots: list[RuntimeSnapshot]) -> None:
        """
        Reemplaza snapshots activos preservando snapshots ya pineados a sesiones.

        Esto permite que una llamada ya iniciada continúe con su runtime aunque
        reload() active una versión nueva de la campaña.
        """
        active_by_campaign: dict[str, RuntimeSnapshot] = {}
        by_key: dict[tuple[str, int], RuntimeSnapshot] = {}

        for snapshot in snapshots:
            active_by_campaign[snapshot.campaign_id] = snapshot
            by_key[(snapshot.campaign_id, snapshot.runtime_version_id)] = snapshot

        with self._snapshot_lock:
            for key in self._session_runtime_refs.values():
                if key not in by_key and key in self._runtime_by_key:
                    by_key[key] = self._runtime_by_key[key]
            self._runtime_by_campaign = active_by_campaign
            self._runtime_by_key = by_key

    def release_session(self, session_id: str) -> None:
        """Libera el pin de runtime de una sesión finalizada."""
        if not session_id:
            return
        with self._snapshot_lock:
            self._session_runtime_refs.pop(session_id, None)

    def _select_runtime_snapshot(
        self, campaign_id: str, session_id: str
    ) -> RuntimeSnapshot | None:
        with self._snapshot_lock:
            if session_id:
                pinned_key = self._session_runtime_refs.get(session_id)
                if pinned_key is not None:
                    pinned = self._runtime_by_key.get(pinned_key)
                    if pinned is not None and pinned.campaign_id == campaign_id:
                        return pinned
                    self._session_runtime_refs.pop(session_id, None)

            snapshot = self._runtime_by_campaign.get(campaign_id)
            if snapshot is not None and session_id:
                self._session_runtime_refs[session_id] = (
                    snapshot.campaign_id,
                    snapshot.runtime_version_id,
                )
            return snapshot


# ── Helpers ──────────────────────────────────────────────────

def _resolve_runtime_intent(
    snapshot: RuntimeSnapshot,
    state: str,
    router_intent: str,
) -> tuple[str | None, str | None, bool]:
    mode = snapshot.mode_by_state.get(state)
    if mode is None:
        return None, "state_policy_not_found", True

    if mode == "router_mapping":
        engine_intent = snapshot.mapping_by_state.get((state, router_intent))
        if engine_intent is None:
            return None, "unmapped_router_intent", True
        return engine_intent, None, False

    if mode == "llm_extractor":
        return None, "llm_extractor_required", False

    if mode == "llm_decision":
        return None, "llm_decision_required", False

    if mode == "terminal":
        return None, "terminal_state", False

    if mode == "disabled":
        return None, "state_disabled", True

    return None, "unsupported_resolution_mode", True


def _row_get(row: Any, index: int, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, TypeError, IndexError):
        return row[index]


def _build_session_context(
    campaign_id: str,
    state: str,
    intent: str,
    intent_confidence: float,
    data: dict[str, Any],
    decision_rules_version: int | None = None,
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
        decision_rules_version=decision_rules_version,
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
