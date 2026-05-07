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
from typing import Any, Dict, List, Optional

import structlog

from intent_router.classifier import IntentClassifier
from intent_router.config import DEFAULT_MARGIN, DEFAULT_THRESHOLD, MODEL_DIR
from intent_router.embedder import embed_batch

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
        bundle_dir: str | Path | None = None,
        onnx_dir: str | Path | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        margin: float = DEFAULT_MARGIN,
    ) -> None:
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
        """Clasifica el intent del cliente y retorna `RouterResult`.

        Signature drop-in compatible con `IntentRouter` legacy: 9 parámetros
        idénticos a CORTEX_ACUERDOS.md sec. 3.

        Args:
            transcript: Texto del cliente a clasificar. **Requerido**. Si
                vacío o None → retorna `RouterResult()` (FR-003) sin invocar
                al classifier.
            current_state: Estado actual del FSM en GoldenBridge. **Requerido
                por contrato** (drop-in con legacy), pero **ignorado por el
                adapter** — el classifier opera sólo sobre `transcript`.
            transitions: Estados posibles desde `current_state`. **Requerido
                por contrato**, **ignorado y NO mutado por el adapter**
                (FR-009). Sólo se lee como referencia documental.
            state_objective: Objetivo del estado. **Ignorado por el adapter**.
            agent_last_message: Último mensaje del agente. **Ignorado**.
            system_prompt_modifier: Modificador de prompt. **Ignorado**.
            extract_fields: Lista de campos a extraer del transcript. Si está
                presente, **el adapter retorna `extracted=None`** (FR-008):
                la extracción es responsabilidad del LLM downstream, no del
                clasificador.
            intent_descriptions: Descripciones de intents. **Ignorado**.

        Returns:
            `RouterResult` inmutable con `intent`, `confidence` (softmax
            ∈ [0.0, 1.0]) y `latency_ms` poblados; `transition` y
            `extracted` siempre `None` en Fase 1.

        Raises:
            Cualquier excepción que propague desde `self.classifier.predict()`
            (RuntimeError, etc.). **No catchear** — Constitution Principio X:
            sin silent fallback.

        Notes:
            - **Constitution Principio II (Plano 3)**: cero queries DB, cero
              validación de modelo en runtime. Si `__init__` retornó, el
              modelo está garantizado cargado por construcción (FR-014).
            - Latencia medida con `time.monotonic()` cubriendo embedding +
              TF-IDF + LogReg + abstención (todo el pipeline).
        """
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
