"""Tests para IntentClassifierAdapter — Fase 1 con mocks.

Estrategia de testing (per Opción A):
- Mockear `IntentClassifier` completamente (no carga modelo real).
- Tests deterministas: no dependen del filesystem ni de archivos del modelo.
- Cobertura: signature, contrato RouterResult, propagación de excepciones,
  mapeo ClassificationResult → RouterResult, latencia, FRs específicos.

NO usar @pytest.mark.skipif: ningún test debería necesitar el modelo real.
"""
from __future__ import annotations

from typing import Iterator
from unittest.mock import MagicMock, patch

import pytest

from intent_router.schemas import ClassificationResult


# ---------------------------------------------------------------------------
# Fixtures compartidas
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_classifier_result() -> ClassificationResult:
    """ClassificationResult de referencia retornado por el mock por defecto."""
    return ClassificationResult(
        intent="promesa_pago",
        confidence=0.92,
        margin=0.45,
        abstained=False,
        top2_intent="negociacion",
        top2_confidence=0.47,
    )


@pytest.fixture
def patched_classifier(mock_classifier_result: ClassificationResult) -> Iterator[MagicMock]:
    """Patch de IntentClassifier dentro del adapter.

    Reemplaza la clase `IntentClassifier` importada por el adapter por un
    MagicMock cuya instancia retorna `mock_classifier_result` al llamar
    `predict(...)`. Permite instanciar el adapter sin cargar modelo real.
    """
    with patch("intent_classifier_adapter.IntentClassifier") as mock_cls:
        instance = MagicMock()
        instance.predict.return_value = mock_classifier_result
        # Para el log de model_load_success: simulamos clf.classes_ iterable.
        instance.clf.classes_ = [f"intent_{i}" for i in range(30)]
        mock_cls.return_value = instance
        yield mock_cls


@pytest.fixture
def adapter(patched_classifier: MagicMock):
    """Instancia del adapter con classifier mockeado.

    Usar esta fixture en tests de happy path. Para tests que verifican
    excepciones de `__init__`, configurar el mock manualmente con
    `patched_classifier.side_effect = ...` antes de instanciar.
    """
    from intent_classifier_adapter import IntentClassifierAdapter
    return IntentClassifierAdapter(classifier_dir="/fake/path")


# ---------------------------------------------------------------------------
# Phase 3 — User Story 1: Drop-In Replacement with Core Classification
# ---------------------------------------------------------------------------

# T009 — Contract test for method signature
def test_us1_classify_intent_signature_matches_contract():
    """classify_intent debe tener exactamente 9 parámetros, async, → RouterResult."""
    import inspect
    import typing

    from intent_classifier_adapter import IntentClassifierAdapter, RouterResult

    sig = inspect.signature(IntentClassifierAdapter.classify_intent)
    params = list(sig.parameters.values())

    # 9 parámetros: self + 8 nombrados
    assert len(params) == 9, f"Expected 9 params, got {len(params)}"

    expected_names = [
        "self",
        "transcript",
        "current_state",
        "transitions",
        "state_objective",
        "agent_last_message",
        "system_prompt_modifier",
        "extract_fields",
        "intent_descriptions",
    ]
    actual_names = [p.name for p in params]
    assert actual_names == expected_names, f"Param names mismatch: {actual_names}"

    # Async
    assert inspect.iscoroutinefunction(IntentClassifierAdapter.classify_intent)

    # Return type → RouterResult (resolver string anotaciones por
    # `from __future__ import annotations` en el módulo).
    hints = typing.get_type_hints(IntentClassifierAdapter.classify_intent)
    assert hints["return"] is RouterResult


# T010 — Basic classification (happy path)
async def test_us1_basic_classification_populates_intent_and_confidence(
    adapter, mock_classifier_result
):
    """Con transcript válido, classify_intent retorna RouterResult con
    intent y confidence del mock."""
    result = await adapter.classify_intent(
        transcript="cliente paga todo mañana",
        current_state="ESCUCHA_CLIENTE",
        transitions={"promesa_pago": "CONFIRMAR"},
    )

    assert result.intent == mock_classifier_result.intent
    assert result.confidence == mock_classifier_result.confidence
    # Campos no-clasificación per contrato:
    assert result.transition is None
    assert result.extracted is None


# T011 — Empty transcript handling (FR-003)
async def test_us1_empty_transcript_returns_empty_result(adapter, patched_classifier):
    """transcript="" debe retornar RouterResult() vacío sin invocar al classifier."""
    from intent_classifier_adapter import RouterResult

    result = await adapter.classify_intent(
        transcript="",
        current_state="X",
        transitions={},
    )

    # Default RouterResult: todos los campos en sus defaults
    assert result == RouterResult()
    assert result.intent is None
    assert result.confidence == 0.0
    assert result.latency_ms == 0.0
    assert result.transition is None
    assert result.extracted is None

    # FR-003: classifier NO debe ser invocado para transcript vacío
    instance = patched_classifier.return_value
    instance.predict.assert_not_called()


# T012 — Latency measurement (FR-004)
async def test_us1_latency_ms_is_measured_and_positive(adapter):
    """latency_ms debe ser > 0 (float) cuando hay clasificación real."""
    result = await adapter.classify_intent(
        transcript="cliente paga todo",
        current_state="ESCUCHA_CLIENTE",
        transitions={},
    )

    assert isinstance(result.latency_ms, float)
    assert result.latency_ms > 0.0


# T013 — Confidence range validation (FR-006)
async def test_us1_confidence_in_softmax_range(adapter):
    """confidence debe estar en el intervalo cerrado [0.0, 1.0]."""
    result = await adapter.classify_intent(
        transcript="cliente paga todo",
        current_state="ESCUCHA_CLIENTE",
        transitions={},
    )

    assert isinstance(result.confidence, float)
    assert 0.0 <= result.confidence <= 1.0


# T014 — extract_fields parameter behavior (FR-008)
async def test_us1_extract_fields_present_returns_extracted_none(adapter):
    """Si se pasa extract_fields, result.extracted debe ser None
    (clasificador no extrae; LLM es responsable)."""
    result = await adapter.classify_intent(
        transcript="cliente paga todo",
        current_state="ESCUCHA_CLIENTE",
        transitions={},
        extract_fields=[{"name": "monto", "type": "number"}],
    )

    assert result.extracted is None


# T024 — FR-013: __init__ propaga FileNotFoundError si modelo faltante
def test_init_propagates_file_not_found_when_model_missing(patched_classifier):
    """FR-013: si IntentClassifier raise FileNotFoundError en __init__, el adapter propaga."""
    patched_classifier.side_effect = FileNotFoundError("model.onnx not found")
    from intent_classifier_adapter import IntentClassifierAdapter
    with pytest.raises(FileNotFoundError):
        IntentClassifierAdapter(classifier_dir="/missing")


# T025 — FR-013: __init__ propaga RuntimeError si ONNX/tokenizer falla
def test_init_propagates_runtime_error_when_onnx_fails(patched_classifier):
    """FR-013: si IntentClassifier raise RuntimeError, el adapter propaga."""
    patched_classifier.side_effect = RuntimeError("onnx session failed")
    from intent_classifier_adapter import IntentClassifierAdapter
    with pytest.raises(RuntimeError):
        IntentClassifierAdapter(classifier_dir="/broken")


# ---------------------------------------------------------------------------
# Phase 4 — User Story 2: Truthy Adapter (FR-010)
# ---------------------------------------------------------------------------

# T026 — Adapter is truthy after successful __init__
def test_us2_adapter_is_truthy(adapter):
    """FR-010: bool(adapter) == True después de instanciación exitosa,
    para que `if self.intent_router:` en GoldenBridge sea True."""
    assert bool(adapter) is True


# T027 — Adapter passes `if adapter:` boolean context check
def test_us2_adapter_passes_if_check(adapter):
    """FR-010: el adapter pasa el check `if adapter:` sin excepción.
    Reproduce el patrón usado por GoldenBridge en main.py."""
    if adapter:
        invoked = True
    else:
        invoked = False
    assert invoked is True


# ---------------------------------------------------------------------------
# Phase 5 — User Story 3: RouterResult Contract Immutability (FR-002, FR-009)
# ---------------------------------------------------------------------------

# T031 — RouterResult is frozen (Constitution Principio I)
def test_us3_router_result_is_frozen():
    """FR-002 + Principio I: RouterResult debe ser inmutable (frozen=True).
    Cualquier intento de modificar campo después de creación debe fallar."""
    from dataclasses import FrozenInstanceError

    from intent_classifier_adapter import RouterResult

    r = RouterResult(intent="test", confidence=0.5)
    with pytest.raises(FrozenInstanceError):
        r.intent = "modified"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        r.confidence = 0.9  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        r.latency_ms = 1.0  # type: ignore[misc]


# T032 — RouterResult field types match contract
def test_us3_router_result_field_types():
    """FR-002: RouterResult debe tener exactamente los tipos definidos en
    classifier-contract.md."""
    import typing
    from typing import Any, Dict, Optional

    from intent_classifier_adapter import RouterResult

    hints = typing.get_type_hints(RouterResult)
    assert hints["intent"] == Optional[str]
    assert hints["transition"] == Optional[str]
    assert hints["confidence"] is float
    assert hints["extracted"] == Optional[Dict[str, Any]]
    assert hints["latency_ms"] is float


# T033 — RouterResult has exactly 5 fields, no additions
def test_us3_router_result_has_exactly_five_fields():
    """FR-002 + Principio I: RouterResult tiene exactamente 5 campos.
    Si alguien añade un campo, este test falla y rompe build (intencional)."""
    import dataclasses

    from intent_classifier_adapter import RouterResult

    fields = dataclasses.fields(RouterResult)
    field_names = [f.name for f in fields]
    expected = ["intent", "transition", "confidence", "extracted", "latency_ms"]
    assert field_names == expected, f"Field set drift: {field_names}"
    assert len(fields) == 5


# T034 — Empty RouterResult() has correct defaults
def test_us3_empty_router_result_defaults():
    """FR-002 + FR-003: RouterResult() (sin args) retorna defaults
    None/0.0/None/None/0.0 conforme a contrato."""
    from intent_classifier_adapter import RouterResult

    r = RouterResult()
    assert r.intent is None
    assert r.transition is None
    assert r.confidence == 0.0
    assert r.extracted is None
    assert r.latency_ms == 0.0


# T035 — FR-009: classify_intent does NOT mutate transitions dict
async def test_us3_transitions_dict_not_mutated(adapter):
    """FR-009: classify_intent() NO debe mutar el dict transitions
    recibido (pasa por valor de referencia; adapter sólo lee)."""
    transitions = {"promesa_pago": "CONFIRMAR", "rechaza": "NEGOCIACION"}
    original_id = id(transitions)
    snapshot = dict(transitions)

    await adapter.classify_intent(
        transcript="cliente paga todo",
        current_state="ESCUCHA_CLIENTE",
        transitions=transitions,
    )

    # id() identical (no rebinding/copy en el adapter del lado del caller).
    assert id(transitions) == original_id
    # Contenido idéntico (sin keys agregados/quitados/modificados).
    assert transitions == snapshot
