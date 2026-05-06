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

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import structlog

from intent_router.classifier import IntentClassifier
from intent_router.config import DEFAULT_MARGIN, DEFAULT_THRESHOLD, MODEL_DIR

log = structlog.get_logger(__name__)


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
    """Adapter que invoca IntentClassifier y retorna RouterResult.

    Drop-in replacement para `IntentRouter` legacy: misma signature
    `classify_intent()` (9 params, async, → RouterResult).

    Lifecycle (Constitution Principios II y IV):
    - **Bootstrap (Plano 2)**: `__init__` carga y valida modelo. Si falla,
      propaga excepción → GoldenBridge no arranca con adapter roto.
    - **Turn (Plano 3)**: `classify_intent()` sólo ejecuta inferencia. Cero
      validación de modelo (asumido cargado), cero queries DB.

    Invariante de contrato: si `__init__` retorna exitosamente, `self.classifier`
    está garantizado cargado. Estado `classifier=None` es imposible por
    construcción.
    """

    def __init__(
        self,
        classifier_dir: str = MODEL_DIR,
        threshold: float = DEFAULT_THRESHOLD,
        margin: float = DEFAULT_MARGIN,
    ) -> None:
        log.info("model_load_started", classifier_dir=classifier_dir)

        # IntentClassifier(__init__) carga ONNX/tokenizer; .load() carga
        # tfidf+logreg+metadata. Excepciones (FileNotFoundError, RuntimeError,
        # OSError, etc.) se propagan tal cual (Constitution Principio X).
        self.classifier_dir = classifier_dir
        self.classifier = IntentClassifier(
            model_dir=classifier_dir,
            threshold=threshold,
            margin=margin,
        )
        self.classifier.load(classifier_dir)

        log.info(
            "model_load_success",
            classifier_dir=classifier_dir,
            intent_count=len(self.classifier.clf.classes_),
        )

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
    ) -> RouterResult:
        # FR-003: transcript vacío → RouterResult vacío sin invocar al classifier.
        if not transcript:
            return RouterResult()

        # Plano 3 (turno): cero validación de modelo, cero queries DB.
        start = time.monotonic()
        cls_result = self.classifier.predict(transcript)
        latency_ms = (time.monotonic() - start) * 1000.0

        # Mapeo ClassificationResult (legacy, 6 campos) → RouterResult (5 campos).
        return RouterResult(
            intent=cls_result.intent,
            transition=None,
            confidence=cls_result.confidence,
            extracted=None,
            latency_ms=latency_ms,
        )
