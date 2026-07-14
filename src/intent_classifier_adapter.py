"""IntentClassifierAdapter — drop-in replacement para IntentRouter legacy.

Adapter que conecta el IntentClassifier preentrenado (scikit-learn + BGE-M3 +
LogReg + abstención) con el contrato `classify_intent()` que GoldenBridge
espera. Retorna un `RouterResult` inmutable con 5 campos.

Contrato y boundaries:
- Especificación: specs/001-intent-classifier-adapter/spec.md
- Contrato técnico: specs/001-intent-classifier-adapter/contracts/classifier-contract.md
- Acuerdos: docs/CORTEX_ACUERDOS.md secciones 3 y 11
- Constitución: .specify/memory/constitution.md (Principios I, II, IV, X)

Diseño:
- Validación del modelo en `__init__` (Plano 2: bootstrap/reload).
- En turno (Plano 3) sólo ejecuta `classifier.predict()`; cero queries DB,
  cero validación de disponibilidad de modelo.
- Si `__init__` retorna exitosamente, `self.classifier` está garantizado
  cargado por construcción.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

import structlog

from intent_router.classifier import IntentClassifier
from intent_router.config import DEFAULT_MARGIN, DEFAULT_THRESHOLD, MODEL_DIR
from intent_router.embedder import embed_batch

if TYPE_CHECKING:
    # Spec 005: imports de tipos para orquestación opt-in.
    # `RAGRetriever` aún no existe (Acuerdos §12 — "Stub vacío"); usamos
    # forward reference por string en la firma del constructor hasta que la
    # clase esté implementada en una iteración futura.
    from decision_engine.adapter import DecisionEngineAdapter  # noqa: F401

    # Enganche lite (Fase 1): imports solo de tipos — el módulo lite no se
    # importa en runtime salvo que el bootstrap lo inyecte (sin ONNX, puro
    # stdlib, pero mantenemos el adapter desacoplado por simetría con el
    # resto de dependencias opt-in).
    from intent_router_lite.classifier import Archetype, LiteClassifier  # noqa: F401

log = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Constante y jerarquía de excepciones de bootstrap (Plano 2)
# ---------------------------------------------------------------------------

SUPPORTED_BUNDLE_VERSIONS: frozenset[int] = frozenset({1})


class AdapterBootstrapError(Exception):
    """Clase base para fallos de validación de integridad en bootstrap."""


class UnsupportedBundleVersionError(AdapterBootstrapError):
    """Version en metadata.json no está en SUPPORTED_BUNDLE_VERSIONS."""


class BundleIntegrityError(AdapterBootstrapError):
    """metadata.classes y clf.classes_ no coinciden."""


class EmbedderDimensionMismatchError(AdapterBootstrapError):
    """Dimensión de embedding ONNX incompatible con LogisticRegression."""


class MissingBundleConfigurationError(AdapterBootstrapError):
    """bundle_dir no configurado por ningún medio (parámetro ni CORTEX_BUNDLE_DIR)."""


# ---------------------------------------------------------------------------
# Contract con GoldenBridge — RouterResult inmutable (Constitution Principio I)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RouterResult:
    """Resultado inmutable de `classify_intent()`. Contrato GB versionado.

    Per **Constitution Principio I** (Immutable GoldenBridge Contracts) y
    CORTEX_ACUERDOS.md sec. 3, esta dataclass cumple:

    - **Exactamente 5 campos** — no añadir/quitar sin actualizar
      `classifier-contract.md` y coordinar con GoldenBridge.
    - **`frozen=True`** — cualquier mutación post-creación lanza
      `dataclasses.FrozenInstanceError`.
    - **Versión del contrato**: 1.0.0 (`classifier-contract.md`).

    Campos (orden y tipos fijos):
        intent: Label predicho por el clasificador. None si transcript vacío
            (FR-003).
        transition: Reservado para futura integración (Fase 2+); siempre None.
        confidence: Probabilidad softmax ∈ [0.0, 1.0] (FR-006). 0.0 si
            transcript vacío.
        extracted: Siempre None en Fase 1 — adapter no extrae; el LLM es
            responsable cuando `extract_fields` se solicita (FR-008).
        latency_ms: Tiempo total medido en `classify_intent()` en
            milisegundos (FR-004); ≥ 0.0.
    """

    intent: Optional[str] = None
    transition: Optional[str] = None
    confidence: float = 0.0
    extracted: Optional[Dict[str, Any]] = None
    latency_ms: float = 0.0


# ---------------------------------------------------------------------------
# IntentClassifierAdapter — drop-in replacement de IntentRouter legacy
# ---------------------------------------------------------------------------

class IntentClassifierAdapter:
    """Adapter híbrido que invoca IntentClassifier (+ Decision Engine opt-in)
    y retorna RouterResult.

    Drop-in replacement para `IntentRouter` legacy. Spec 005 (v1.4.0) extiende
    el contrato a 12 params en `classify_intent()` (los 9 originales + 3 opt-in
    al final) y suma orquestación opcional con `DecisionEngineAdapter` y
    `RAGRetriever` por inyección al constructor. Sin inyección, comportamiento
    byte-idéntico a v1.3.0 (Constitution Principio I + retrocompatibilidad con
    Specs 001-004).

    Lifecycle (Constitution Principios II y IV):
    - **Bootstrap (Plano 2)**: `__init__` carga y valida modelo. Si falla,
      propaga excepción → GoldenBridge no arranca con adapter roto.
    - **Turn (Plano 3)**: `classify_intent()` sólo ejecuta inferencia +
      (opcional) consulta al engine inyectado. Cero validación de modelo
      (asumido cargado), cero queries DB.

    Invariante de contrato: si `__init__` retorna exitosamente, `self.classifier`,
    `self._decision_engine`, `self._rag` y `self._threshold` están todos
    asignados. Estado `classifier=None` es imposible por construcción.
    """

    def __init__(
        self,
        bundle_dir: str | Path | None = None,
        onnx_dir: str | Path | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        margin: float = DEFAULT_MARGIN,
        decision_engine: "DecisionEngineAdapter | None" = None,
        rag: "RAGRetriever | None" = None,  # type: ignore[name-defined]
        lite_classifier: "LiteClassifier | None" = None,
        lite_state_archetypes: "Dict[str, Archetype] | None" = None,
    ) -> None:
        """Construye y valida el adapter en bootstrap (Plano 2).

        Args:
            bundle_dir: Ruta al directorio del bundle ML (tfidf+logreg+metadata).
                Si es ``None``, se resuelve desde ``CORTEX_BUNDLE_DIR``; si esa
                variable tampoco está definida, se levanta
                ``MissingBundleConfigurationError``. (Spec 004)
            onnx_dir: Ruta al directorio del modelo ONNX + tokenizer. Si es
                ``None``, se usa ``MODEL_DIR`` (que a su vez incorpora
                ``CORTEX_ONNX_DIR`` con fallback ``/opt/models/bge-m3-onnx``).
                (Spec 004)
            threshold: Mínimo de ``confidence`` que activa la resolución de
                ``transition`` (vía ``transitions.get`` o vía engine). Por
                debajo se retorna ``RouterResult`` con ``transition=None``
                (FR-012). Default ``DEFAULT_THRESHOLD = 0.40``.
            margin: Margen entre top-1 y top-2 usado por la abstención del
                classifier. Pasado como referencia; el adapter no lo consulta
                en runtime.
            decision_engine: ``DecisionEngineAdapter`` opcional (Spec 005). Si
                se inyecta junto con un ``campaign_id`` no vacío en cada
                turno, el adapter pre-resuelve ``transition`` y ``extracted``
                vía ``engine.resolve()``. Default ``None`` → comportamiento
                idéntico a v1.3.0.
            rag: ``RAGRetriever`` opcional (Spec 005). Reservado para iteración
                futura — la firma lo acepta pero ``classify_intent`` no lo
                invoca en v1.4.0. Default ``None``.
            lite_classifier: ``LiteClassifier`` opcional (enganche lite,
                Fase 1). Estrategia determinista sin modelo para estados de
                opción cerrada. Requiere ``lite_state_archetypes``. Default
                ``None`` → comportamiento byte-idéntico a v1.4.0.
            lite_state_archetypes: Mapa ``{estado: Archetype}`` materializado
                en bootstrap (ver ``intent_router_lite.build_state_archetypes``
                — Plano 2, nunca inferido por turno). Solo los estados
                presentes en el mapa usan la estrategia lite; el resto sigue
                el camino heavy sin cambios. Los estados con
                ``extract_fields`` NO deben incluirse (acuerdo de consumo GB:
                extracción → LLM obligatorio).

        Raises:
            ValueError: si se pasa ``lite_state_archetypes`` sin
                ``lite_classifier`` o viceversa (misconfiguración de
                bootstrap — falla en Plano 2, nunca en turno).
            MissingBundleConfigurationError: si ``bundle_dir`` no se pasa y
                tampoco está definida ``CORTEX_BUNDLE_DIR``.
            UnsupportedBundleVersionError: si ``metadata.json`` declara una
                versión fuera de ``SUPPORTED_BUNDLE_VERSIONS``.
            BundleIntegrityError: si ``metadata.classes`` no coincide con
                ``clf.classes_``.
            EmbedderDimensionMismatchError: si la dimensión del embedding ONNX
                no es compatible con el LogReg cargado.
            (Cualquier otra excepción del classifier o del filesystem propaga
            tal cual — Constitution Principio X.)
        """
        # Resolución de bundle_dir: param > CORTEX_BUNDLE_DIR > error (FR-001, FR-004, FR-005)
        if bundle_dir is None:
            env_bundle = os.environ.get("CORTEX_BUNDLE_DIR") or ""
            if not env_bundle:
                raise MissingBundleConfigurationError(
                    "bundle_dir no configurado. "
                    "Opciones: (1) definir variable de entorno CORTEX_BUNDLE_DIR, "
                    "o (2) pasar bundle_dir explícito al constructor."
                )
            bundle_dir = env_bundle

        # Resolución de onnx_dir: param > MODEL_DIR (que incorpora CORTEX_ONNX_DIR, FR-002, FR-006)
        # Se resuelve en el cuerpo (no en el default) para que monkeypatch sobre MODEL_DIR funcione.
        if onnx_dir is None:
            onnx_dir = MODEL_DIR

        log.info("model_load_started", bundle_dir=str(bundle_dir), onnx_dir=str(onnx_dir))

        # IntentClassifier(__init__) carga ONNX/tokenizer desde onnx_dir;
        # .load() carga tfidf+logreg+metadata desde bundle_dir.
        # Excepciones (FileNotFoundError, RuntimeError, OSError, etc.) se
        # propagan tal cual (Constitution Principio X). El punto del fallo
        # identifica el directorio culpable: constructor → ONNX, .load → bundle.
        self.bundle_dir = bundle_dir
        self.onnx_dir = onnx_dir
        self.classifier = IntentClassifier(
            model_dir=onnx_dir,
            threshold=threshold,
            margin=margin,
        )
        self.classifier.load(bundle_dir)

        # --- Validaciones de integridad (Plano 2 — una vez, nunca en turno) ---
        # json.JSONDecodeError propaga sin envolver si metadata.json está malformado
        # (corrupción de archivo, no error de integridad de bundle).
        metadata = json.loads(
            (Path(bundle_dir) / "metadata.json").read_text(encoding="utf-8")
        )

        # Validación 1: versión de bundle (campo es int, ej. 1)
        version = metadata.get("version")
        if version not in SUPPORTED_BUNDLE_VERSIONS:
            raise UnsupportedBundleVersionError(
                f"Bundle version '{version}' not supported. "
                f"Supported versions: {sorted(SUPPORTED_BUNDLE_VERSIONS)}. "
                f"Bundle dir: {bundle_dir}"
            )

        # Validación 2: coherencia de clases entre metadata y clf
        metadata_classes = set(metadata.get("classes", []))
        clf_classes = set(self.classifier.clf.classes_)
        if metadata_classes != clf_classes:
            diff = metadata_classes.symmetric_difference(clf_classes)
            raise BundleIntegrityError(
                f"Bundle integrity check failed: metadata.classes and clf.classes_ differ. "
                f"metadata count: {len(metadata_classes)}, clf count: {len(clf_classes)}. "
                f"Diff (symmetric): {diff}. "
                f"Bundle dir: {bundle_dir}"
            )

        # Validación 3: compatibilidad de dimensión de embedding ONNX ↔ LogReg
        emb = embed_batch(["test"], self.classifier.tokenizer, self.classifier.session)
        observed_dim = emb.shape[1]
        expected_dim = (
            self.classifier.clf.n_features_in_
            - self.classifier.tfidf.transform(["test"]).shape[1]
        )
        if observed_dim != expected_dim:
            raise EmbedderDimensionMismatchError(
                f"Embedding dimension mismatch. "
                f"Observed (ONNX output): {observed_dim}, Expected by LogReg: {expected_dim}. "
                f"Bundle dir: {bundle_dir}. ONNX dir: {onnx_dir}. "
                f"Suggested action: Retrain the bundle with the ONNX model at onnx_dir, "
                f"or use the ONNX model that matches the bundle's embedding dimension."
            )

        log.info(
            "model_load_success",
            bundle_dir=str(bundle_dir),
            onnx_dir=str(onnx_dir),
            intent_count=len(self.classifier.clf.classes_),
        )

        # Spec 005: dependencias opt-in para orquestación. Si quedan en None,
        # el camino de runtime es byte-idéntico a v1.3.0 (Constitution
        # Principio I + retrocompatibilidad con specs 001-004).
        self._decision_engine = decision_engine
        self._rag = rag
        self._threshold = threshold

        # Enganche lite (Fase 1): estrategia opt-in. Ambos params van juntos;
        # una mitad sola es misconfiguración de bootstrap → fallar acá (Plano
        # 2), nunca en turno (Constitution Principio X: sin silent fallback).
        if (lite_classifier is None) != (lite_state_archetypes is None):
            raise ValueError(
                "lite_classifier y lite_state_archetypes deben inyectarse "
                "juntos (o ninguno). Ver intent_router_lite.build_state_archetypes."
            )
        self._lite = lite_classifier
        # Copia defensiva: el mapa queda congelado en bootstrap; un reload
        # construye un adapter/mapa nuevo (no se muta in-place — Invariante 1).
        self._lite_states: Dict[str, "Archetype"] = dict(lite_state_archetypes or {})

    def __bool__(self) -> bool:
        """Adapter siempre truthy tras `__init__` exitoso (FR-010).

        GoldenBridge invoca `if self.intent_router: ...` antes de llamar al
        adapter. Esta implementación es defensa en profundidad: si en el
        futuro alguien añade `__len__` (p.ej. para retornar número de
        intents), Python evaluaría truthiness vía `__len__` y un valor 0
        haría al adapter falsy. Definir `__bool__` explícitamente blinda el
        contrato.
        """
        return True

    async def classify_intent(
        self,
        transcript: str,
        current_state: str,
        transitions: Dict[str, str],
        state_objective: str = "",
        agent_last_message: str = "",
        system_prompt_modifier: str = "",
        extract_fields: Optional[List[Dict[str, Any]]] = None,
        intent_descriptions: Optional[Dict[str, str]] = None,
        session_id: str = "",
        session_variables: Optional[Dict[str, Any]] = None,
        campaign_id: str = "",
        globals: Optional[List[tuple]] = None,
    ) -> RouterResult:
        """Clasifica el intent del cliente y retorna `RouterResult`.

        Spec 005 (v1.4.0): firma extendida a 12 parámetros (los 9 originales
        de Specs 001-004 + 3 opt-in al final). Cuando ``decision_engine`` está
        inyectado al constructor y se cumple el gate (FR-013), el adapter
        invoca al engine para pre-resolver ``transition`` y ``extracted``.
        Sin engine inyectado, comportamiento byte-idéntico a v1.3.0.

        Args:
            transcript: Texto del cliente a clasificar. **Requerido**. Si
                vacío, ``None`` o sólo whitespace → retorna ``RouterResult()``
                (FR-009) sin invocar al classifier ni al engine.
            current_state: Estado actual del FSM en GoldenBridge. Se pasa al
                engine como ``state``; ignorado por el classifier.
            transitions: Estados posibles desde ``current_state``. **NO mutado
                por el adapter** (FR-021). Se consulta vía ``transitions.get``
                como camino normal cuando engine no resuelve o no está
                inyectado.
            state_objective: Objetivo del estado. Ignorado por el adapter.
            agent_last_message: Último mensaje del agente. Ignorado.
            system_prompt_modifier: Modificador de prompt. Ignorado.
            extract_fields: Lista de campos a extraer del transcript. Si está
                presente y el engine no resuelve, **el adapter retorna
                ``extracted=None``**: la extracción es responsabilidad del
                LLM downstream.
            intent_descriptions: Descripciones de intents. Ignorado.
            session_id: (Spec 005) Identificador de sesión que se pasa al
                engine para pinear el ``RuntimeSnapshot`` por sesión. Default
                ``""`` → engine no pinea.
            session_variables: (Spec 005) Variables de sesión que el engine
                consume para construir ``SessionContext``. **Read-only** desde
                la perspectiva del adapter (FR-020) — nunca se muta el dict
                del caller. Si es ``None`` se pasa ``{}`` al engine.
            campaign_id: (Spec 005) Identificador de campaña. Si vacío, el
                gate de FR-013 falla y el engine **no** se invoca (camino
                normal con ``transitions.get``).
            globals: Keyword argument adicional que GoldenBridge puede pasar
                en L3. El adapter lo absorbe por compatibilidad de interfaz y
                hoy no lo usa ni lo propaga al engine.

        Returns:
            ``RouterResult`` inmutable con 5 campos (FR-022):
            - ``intent``: label predicho por el classifier.
            - ``transition``: ``decision["next_state"]`` si engine resolvió,
              o ``transitions.get(intent)`` en cualquier otro caso.
            - ``confidence``: softmax ∈ [0.0, 1.0].
            - ``extracted``: ``{"strategy_prompt": ..., **variables}`` si
              engine resolvió, ``None`` en otro caso.
            - ``latency_ms``: pipeline completo medido con ``time.monotonic()``.

        Raises:
            Cualquier excepción que propague desde
            ``self.classifier.predict()`` o ``self._decision_engine.resolve()``
            (incluyendo ``KeyError`` si una decisión resuelta carece de
            ``next_state`` — caso patológico). **No catchear** — Constitution
            Principio X: sin silent fallback.

        Notes:
            - **Constitution Principio II (Plano 3)**: cero queries DB, cero
              validación de modelo en runtime. El engine respeta su propio
              boundary (snapshot in-memory).
            - Latencia cubre classifier + engine opcional + empaquetado.
            - Log INFO ``engine_fallback`` solo cuando ``decision.resolved=False``
              (FR-016 + FR-027).
        """
        _ = globals
        # FR-009: transcript vacío → RouterResult vacío sin invocar al classifier.
        if not transcript:
            return RouterResult()

        # Plano 3 (turno): cero validación de modelo, cero queries DB.
        # La latencia cubre todo el pipeline: classifier + engine opcional + empaquetado.
        start = time.monotonic()

        # Enganche lite (Fase 1): si el estado está en el mapa materializado
        # en bootstrap, resuelve la estrategia lite (dict lookup + regex, µs)
        # y no se invoca ni el classifier pesado ni el engine. Estados fuera
        # del mapa siguen el camino heavy sin cambios.
        if self._lite is not None:
            lite_archetype = self._lite_states.get(current_state)
            if lite_archetype is not None:
                return self._classify_lite(
                    transcript, lite_archetype, transitions, start
                )

        cls_result = self.classifier.predict(transcript)

        # FR-012 (Spec 005): threshold check. Si la confianza está por debajo
        # del umbral del adapter, se retorna sin transition ni extracted y NO
        # se invoca al engine. GB descarta el turno con su lógica actual.
        if cls_result.confidence < self._threshold:
            latency_ms = (time.monotonic() - start) * 1000.0
            return RouterResult(
                intent=cls_result.intent,
                transition=None,
                confidence=cls_result.confidence,
                extracted=None,
                latency_ms=latency_ms,
            )

        # Spec 005 US2 — Gate de engine (FR-013): se invoca solo si el adapter
        # tiene engine inyectado, hay campaign_id no vacío y el classifier no
        # se abstuvo (intent no None). El threshold ya quedó cubierto arriba.
        should_invoke_engine = (
            self._decision_engine is not None
            and bool(campaign_id)
            and cls_result.intent is not None
        )
        if should_invoke_engine:
            decision = await self._decision_engine.resolve(
                campaign_id=campaign_id,
                state=current_state,
                intent=cls_result.intent,
                intent_confidence=cls_result.confidence,
                # FR-020: el adapter no muta el dict del caller; pasa {} solo
                # si recibió None (engine no soporta None).
                session_variables=(
                    session_variables if session_variables is not None else {}
                ),
                session_id=session_id,
            )
            if decision.resolved:
                # FR-015 + FR-019: empaquetar decisión del engine.
                latency_ms = (time.monotonic() - start) * 1000.0
                return self._pack_with_decision(cls_result, decision, latency_ms)

            # FR-016: fallback explícito con log INFO (Constitution Principio X —
            # transparencia operativa, no fallback silencioso). El adapter cae al
            # camino normal de transitions abajo.
            log.info(
                "engine_fallback",
                campaign_id=campaign_id,
                state=current_state,
                intent=cls_result.intent,
                reason=decision.fallback_reason,
                confidence=cls_result.confidence,
            )

        # FR-018: camino normal — transition fija desde el dict transitions
        # (sin mutarlo, FR-021). Aplica cuando: engine no inyectado, sin
        # campaign_id, intent abstuvo (None), o engine retornó resolved=False.
        latency_ms = (time.monotonic() - start) * 1000.0
        transition = transitions.get(cls_result.intent) if cls_result.intent else None
        return RouterResult(
            intent=cls_result.intent,
            transition=transition,
            confidence=cls_result.confidence,
            extracted=None,
            latency_ms=latency_ms,
        )

    # ------------------------------------------------------------------
    # Helpers privados — Spec 005 US2
    # ------------------------------------------------------------------

    def _classify_lite(
        self,
        transcript: str,
        archetype: "Archetype",
        transitions: Dict[str, str],
        start: float,
    ) -> RouterResult:
        """Camino lite (Fase 1): clasificación determinista de opción cerrada.

        Empaqueta el `LiteResult` interno en el `RouterResult` público:
        - `transition` ← `transitions.get(lite.router_intent)` (el lite emite
          la CLAVE de transición del FSM, no el estado destino).
        - Bajo `self._threshold` (incluye "ambigua", confidence 0.0) → mismo
          shape que el threshold check heavy (FR-012): `transition=None`,
          GB descarta y sigue su flujo LLM normal.
        - `extracted=None` siempre — Fase 1: la extracción es del LLM
          (acuerdo de consumo GB; los estados con `extract_fields` ni
          siquiera entran a este camino).
        - El engine NO se invoca: los estados lite resuelven su transición
          directamente del YAML, sin reglas de decisión.
        """
        lite = self._lite.predict(transcript, archetype)
        latency_ms = (time.monotonic() - start) * 1000.0
        if lite.confidence < self._threshold:
            return RouterResult(
                intent=lite.intent,
                transition=None,
                confidence=lite.confidence,
                extracted=None,
                latency_ms=latency_ms,
            )
        transition = (
            transitions.get(lite.router_intent) if lite.router_intent else None
        )
        return RouterResult(
            intent=lite.intent,
            transition=transition,
            confidence=lite.confidence,
            extracted=None,
            latency_ms=latency_ms,
        )

    def _pack_with_decision(
        self,
        classification: Any,  # ClassificationResult (sin import por no acoplar tipo)
        decision: Any,  # AdapterResult (sin import explícito en runtime)
        latency_ms: float,
    ) -> RouterResult:
        """Empaqueta una decisión resuelta del engine en `RouterResult` (FR-019).

        - `transition` ← `decision.decision["next_state"]` (lookup directo; si la
          key no existe el `KeyError` propaga al caller — Constitution Principio
          X. Por contrato del engine la key siempre existe cuando resolved=True).
        - `extracted` ← `{"strategy_prompt": ..., **variables}` (FR-019, FR-024).
          El adapter NO renombra ni filtra variables; lo que el engine ponga
          dentro de `decision.decision["variables"]` viaja tal cual.
        """
        extracted = {
            "strategy_prompt": decision.decision.get("strategy_prompt", ""),
            **decision.decision.get("variables", {}),
        }
        return RouterResult(
            intent=classification.intent,
            transition=decision.decision["next_state"],
            confidence=classification.confidence,
            extracted=extracted,
            latency_ms=latency_ms,
        )
