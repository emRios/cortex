"""Tests para IntentClassifierAdapter — Fase 1 con mocks.

Estrategia de testing (per Opción A):
- Mockear `IntentClassifier` completamente (no carga modelo real).
- Tests deterministas: no dependen del filesystem ni de archivos del modelo.
- Cobertura: signature, contrato RouterResult, propagación de excepciones,
  mapeo ClassificationResult → RouterResult, latencia, FRs específicos.

NO usar @pytest.mark.skipif: ningún test debería necesitar el modelo real.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from intent_router.schemas import ClassificationResult


# ---------------------------------------------------------------------------
# Fixtures compartidas
# ---------------------------------------------------------------------------

@pytest.fixture
def valid_bundle_dir(tmp_path: Path) -> Path:
    """Crea un bundle_dir mínimo válido con metadata.json version 1."""
    metadata = {
        "version": 1,
        "classes": [f"intent_{i}" for i in range(7)],
        "threshold": 0.4,
        "margin": 0.2,
    }
    (tmp_path / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    return tmp_path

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
        # 7 clases coincide con valid_bundle_dir (intent_0..intent_6).
        instance.clf.classes_ = [f"intent_{i}" for i in range(7)]
        # Para validación de dimensión: 512 (embed) + 100 (tfidf) = 612 total.
        instance.clf.n_features_in_ = 612
        instance.tfidf.transform.return_value = MagicMock(shape=(1, 100))
        mock_cls.return_value = instance
        yield mock_cls


@pytest.fixture
def patched_embed_batch():
    """Patch de embed_batch en el adapter — retorna embeddings de shape (1, 512)."""
    with patch("intent_classifier_adapter.embed_batch") as mock_eb:
        mock_eb.return_value = np.zeros((1, 512), dtype=np.float32)
        yield mock_eb


@pytest.fixture
def adapter(patched_classifier: MagicMock, valid_bundle_dir: Path, patched_embed_batch):
    """Instancia del adapter con classifier mockeado.

    Usar esta fixture en tests de happy path. Para tests que verifican
    excepciones de `__init__`, configurar el mock manualmente con
    `patched_classifier.side_effect = ...` antes de instanciar.
    """
    from intent_classifier_adapter import IntentClassifierAdapter
    return IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir), onnx_dir="/fake/onnx")


# ---------------------------------------------------------------------------
# Phase 3 — User Story 1: Drop-In Replacement with Core Classification
# ---------------------------------------------------------------------------

# T009 — Contract test for method signature (Spec 005 + compat GB: 13 params)
def test_us1_classify_intent_signature_matches_contract():
    """classify_intent debe tener exactamente 16 parámetros, async, → RouterResult.

    Spec 005 (v1.4.0) extiende la firma con 3 params opt-in al final
    (session_id, session_variables, campaign_id). El bridge de GB añade además
    `globals`, que el adapter debe absorber sin romper el contrato async.
    L1 paso 3 añade 3 kwargs opt-in del léxico dinámico (lexicon,
    lexicon_schema_version, lexicon_sha256) — default None/1/"" → camino
    idéntico al previo.
    """
    import inspect
    import typing

    from intent_classifier_adapter import IntentClassifierAdapter, RouterResult

    sig = inspect.signature(IntentClassifierAdapter.classify_intent)
    params = list(sig.parameters.values())

    # 16 parámetros: self + 12 nombrados (Spec 005) + 3 opt-in del léxico
    # dinámico por campaña (L1 paso 3, diseño DISENO_LEXICO §7: kwargs
    # opcionales al final; los routers que no los usan los ignoran).
    assert len(params) == 16, f"Expected 16 params, got {len(params)}"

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
        "session_id",
        "session_variables",
        "campaign_id",
        "globals",
        "lexicon",
        "lexicon_schema_version",
        "lexicon_sha256",
    ]
    actual_names = [p.name for p in params]
    assert actual_names == expected_names, f"Param names mismatch: {actual_names}"

    # Async
    assert inspect.iscoroutinefunction(IntentClassifierAdapter.classify_intent)

    # Return type → RouterResult (resolver string anotaciones por
    # `from __future__ import annotations` en el módulo).
    hints = typing.get_type_hints(IntentClassifierAdapter.classify_intent)
    assert hints["return"] is RouterResult


# T010 — Basic classification (happy path) — Spec 005 v1.4.0 actualiza transition
async def test_us1_basic_classification_populates_intent_and_confidence(
    adapter, mock_classifier_result
):
    """Con transcript válido, classify_intent retorna RouterResult con
    intent y confidence del mock.

    Spec 005 / US1 #1: cuando confidence ≥ threshold y el intent está mapeado en
    `transitions`, `result.transition = transitions.get(intent)` (era `None` en
    v1.3.0). El mock devuelve intent='promesa_pago' con confidence=0.92, y
    `transitions={"promesa_pago": "CONFIRMAR"}`, por lo tanto el resultado
    esperado es transition='CONFIRMAR'.
    """
    result = await adapter.classify_intent(
        transcript="cliente paga todo mañana",
        current_state="ESCUCHA_CLIENTE",
        transitions={"promesa_pago": "CONFIRMAR"},
    )

    assert result.intent == mock_classifier_result.intent
    assert result.confidence == mock_classifier_result.confidence
    # Spec 005 US1 #1: transition resuelta desde el dict transitions cuando
    # el intent existe en él y confidence ≥ threshold.
    assert result.transition == "CONFIRMAR"
    # extracted permanece None salvo cuando engine resuelve (Spec 005 US2).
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
        IntentClassifierAdapter(bundle_dir="/missing-bundle", onnx_dir="/missing-onnx")


# T025 — FR-013: __init__ propaga RuntimeError si ONNX/tokenizer falla
def test_init_propagates_runtime_error_when_onnx_fails(patched_classifier):
    """FR-013: si IntentClassifier raise RuntimeError, el adapter propaga."""
    patched_classifier.side_effect = RuntimeError("onnx session failed")
    from intent_classifier_adapter import IntentClassifierAdapter
    with pytest.raises(RuntimeError):
        IntentClassifierAdapter(bundle_dir="/broken-bundle", onnx_dir="/broken-onnx")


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


# ---------------------------------------------------------------------------
# Phase 6 — User Story 4: Method Signature Exactness (FR-001, FR-012)
# ---------------------------------------------------------------------------

# T040 — Method exists on adapter instance
def test_us4_classify_intent_method_exists(adapter):
    """FR-001: classify_intent debe existir como método callable en la instancia."""
    assert hasattr(adapter, "classify_intent")
    assert callable(adapter.classify_intent)


# T041 — Exact parameter count (Spec 005 + compat GB: 13 = self + 12 named)
def test_us4_parameter_count_is_exactly_thirteen():
    """FR-001 + FR-007: classify_intent tiene exactamente 16 parámetros
    (self + 12 de Spec 005 + 3 opt-in del léxico dinámico, L1 paso 3)."""
    import inspect

    from intent_classifier_adapter import IntentClassifierAdapter

    sig = inspect.signature(IntentClassifierAdapter.classify_intent)
    assert len(sig.parameters) == 16


# T042 — Parameter names match contract exactly (Spec 005 + compat GB)
def test_us4_parameter_names_match_contract():
    """FR-001 + FR-007: nombres de parámetros idénticos al contrato v1.4.0.

    Los 9 originales (Specs 001-004) se preservan en el mismo orden; los 3
    opt-in de Spec 005, el kwarg `globals` de GB y los 3 del léxico dinámico
    (L1 paso 3) van al final.
    """
    import inspect

    from intent_classifier_adapter import IntentClassifierAdapter

    sig = inspect.signature(IntentClassifierAdapter.classify_intent)
    names = list(sig.parameters.keys())
    assert names == [
        "self",
        "transcript",
        "current_state",
        "transitions",
        "state_objective",
        "agent_last_message",
        "system_prompt_modifier",
        "extract_fields",
        "intent_descriptions",
        "session_id",
        "session_variables",
        "campaign_id",
        "globals",
        "lexicon",
        "lexicon_schema_version",
        "lexicon_sha256",
    ]


# T043 — Parameter defaults match contract (Spec 005 + compat GB)
def test_us4_parameter_defaults_match_contract():
    """FR-001 + FR-007: transcript, current_state, transitions son REQUIRED;
    el resto tiene default. Spec 005 añade 3 defaults nuevos.
    """
    import inspect

    from intent_classifier_adapter import IntentClassifierAdapter

    sig = inspect.signature(IntentClassifierAdapter.classify_intent)
    P = inspect.Parameter

    # Required: sin default.
    assert sig.parameters["transcript"].default is P.empty
    assert sig.parameters["current_state"].default is P.empty
    assert sig.parameters["transitions"].default is P.empty

    # Optional originales (Specs 001-004).
    assert sig.parameters["state_objective"].default == ""
    assert sig.parameters["agent_last_message"].default == ""
    assert sig.parameters["system_prompt_modifier"].default == ""
    assert sig.parameters["extract_fields"].default is None
    assert sig.parameters["intent_descriptions"].default is None

    # Spec 005 (v1.4.0): defaults seguros para que un caller que no inyecta
    # engine reciba comportamiento idéntico a v1.3.0 (FR-013 falla en gate).
    assert sig.parameters["session_id"].default == ""
    assert sig.parameters["session_variables"].default is None
    assert sig.parameters["campaign_id"].default == ""
    assert sig.parameters["globals"].default is None

    # L1 paso 3: léxico dinámico opt-in — defaults que preservan el camino
    # actual exacto (None → BASE_LEXICON; sha vacío → se computa si aplica).
    assert sig.parameters["lexicon"].default is None
    assert sig.parameters["lexicon_schema_version"].default == 1
    assert sig.parameters["lexicon_sha256"].default == ""


# T044 — Method is async (coroutine function)
def test_us4_classify_intent_is_async():
    """FR-012: classify_intent debe ser async para integrar con event loop GB."""
    import inspect

    from intent_classifier_adapter import IntentClassifierAdapter

    assert inspect.iscoroutinefunction(IntentClassifierAdapter.classify_intent)


# T045 — Returned object is actually a RouterResult instance (runtime check)
async def test_us4_returns_router_result_instance(adapter):
    """FR-002: el valor real retornado por classify_intent es RouterResult
    (no sólo la anotación; verificación de comportamiento, no de tipos)."""
    from intent_classifier_adapter import RouterResult

    result = await adapter.classify_intent(
        transcript="cliente paga",
        current_state="X",
        transitions={},
    )
    assert isinstance(result, RouterResult)


# T046 — Parameter combinations: positional, keyword, mixed
async def test_us4_parameter_combinations_no_type_error(adapter):
    """FR-001: el método acepta combinaciones válidas de positional/keyword
    sin TypeError. Replica posibles formas de invocación de GB."""
    # Solo required, todo posicional.
    r1 = await adapter.classify_intent("a", "S", {})
    # Solo required, todo keyword.
    r2 = await adapter.classify_intent(transcript="b", current_state="S", transitions={})
    # Mezcla: required posicional + opcional keyword.
    r3 = await adapter.classify_intent(
        "c", "S", {}, state_objective="obj", extract_fields=[{"name": "x"}]
    )
    # Todos los opcionales explícitos.
    r4 = await adapter.classify_intent(
        transcript="d",
        current_state="S",
        transitions={},
        state_objective="o",
        agent_last_message="hola",
        system_prompt_modifier="mod",
        extract_fields=None,
        intent_descriptions={"intent_a": "desc"},
    )
    # Todas las llamadas exitosas, RouterResult válido.
    for r in (r1, r2, r3, r4):
        from intent_classifier_adapter import RouterResult
        assert isinstance(r, RouterResult)


# ---------------------------------------------------------------------------
# Phase 7 — Validation & Cross-Cutting Concerns
# ---------------------------------------------------------------------------

# T054 — FR-014: classify_intent() does NOT check model availability at runtime
def test_fr014_no_runtime_model_validation_in_classify_intent():
    """FR-014 + Constitution Principio II (Plano 3): classify_intent() NO
    debe contener checks de disponibilidad del modelo durante el turno
    (validación es exclusiva de __init__).

    Este test inspecciona el source de classify_intent y falla si alguien
    añade defensiveness contra `self.classifier is None`, hasattr-checks,
    re-loads, etc. Bloquea regresión silenciosa de Principio IV/X.
    """
    import inspect

    from intent_classifier_adapter import IntentClassifierAdapter

    src = inspect.getsource(IntentClassifierAdapter.classify_intent)

    forbidden_patterns = [
        "self.classifier is None",
        "self.classifier == None",
        "self.classifier != None",
        "self.classifier is not None",
        "hasattr(self, 'classifier')",
        "hasattr(self, \"classifier\")",
        "getattr(self, 'classifier'",
        "getattr(self, \"classifier\"",
    ]
    for pattern in forbidden_patterns:
        assert pattern not in src, (
            f"FR-014 violado: classify_intent() contiene runtime check "
            f"prohibido: '{pattern}'"
        )


# T055 — Edge case: non-ASCII transcript (Unicode passes through)
async def test_us1_non_ascii_transcript_passed_through(adapter, patched_classifier):
    """Edge case: transcript con caracteres Unicode (acentos, em dash) se
    pasa al classifier sin modificación; el adapter no normaliza ni filtra."""
    transcript = "aceptaré pagar mañana — está bien, ¿cuánto?"

    result = await adapter.classify_intent(
        transcript=transcript,
        current_state="X",
        transitions={},
    )

    # Verificar que classifier.predict fue llamado con el transcript exacto.
    instance = patched_classifier.return_value
    instance.predict.assert_called_once_with(transcript)
    assert isinstance(result.intent, str)


# T056 — Edge case: very long transcript (no crash, latency captured)
async def test_us1_very_long_transcript_no_crash(adapter):
    """Edge case: transcript de muchos KB no debe causar crash en el adapter
    (el classifier mockeado siempre retorna el mismo resultado)."""
    long_text = "cliente paga la deuda de mil pesos " * 500  # ~17 KB

    result = await adapter.classify_intent(
        transcript=long_text,
        current_state="X",
        transitions={},
    )

    from intent_classifier_adapter import RouterResult
    assert isinstance(result, RouterResult)
    assert result.latency_ms >= 0.0


# T057 — Edge case: low confidence returned unchanged (GB applies threshold)
async def test_us1_low_confidence_returned_unfiltered(patched_classifier, valid_bundle_dir, patched_embed_batch):
    """Edge case + FR-006: confidence < 0.7 se retorna tal cual.
    El adapter NO aplica threshold (per Acuerdos: GB es responsable)."""
    from intent_classifier_adapter import IntentClassifierAdapter
    from intent_router.schemas import ClassificationResult

    instance = patched_classifier.return_value
    instance.predict.return_value = ClassificationResult(
        intent="negociacion",
        confidence=0.45,
        margin=0.05,
        abstained=False,
        top2_intent="rechaza",
        top2_confidence=0.40,
    )

    adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))
    result = await adapter.classify_intent("texto ambiguo", "X", {})

    assert result.confidence == 0.45
    assert result.intent == "negociacion"


# T058 — Edge case: confidence boundaries 0.0 and 1.0 (closed interval)
@pytest.mark.parametrize("boundary_value", [0.0, 1.0])
async def test_us1_confidence_at_softmax_boundaries(patched_classifier, boundary_value, valid_bundle_dir, patched_embed_batch):
    """Edge case + FR-006: confidence en frontera del intervalo cerrado
    [0.0, 1.0] se retorna sin truncado ni clamping."""
    from intent_classifier_adapter import IntentClassifierAdapter
    from intent_router.schemas import ClassificationResult

    instance = patched_classifier.return_value
    instance.predict.return_value = ClassificationResult(
        intent="x",
        confidence=boundary_value,
        margin=0.0,
        abstained=False,
        top2_intent="y",
        top2_confidence=0.0,
    )

    adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))
    result = await adapter.classify_intent("texto", "X", {})

    assert result.confidence == boundary_value


# ---------------------------------------------------------------------------
# Phase 8 — US1/US3 v1.1.0: constructor con bundle_dir + onnx_dir separados
# Spec: specs/002-adapter-split-paths/spec.md
# Contrato: specs/001-intent-classifier-adapter/contracts/classifier-contract.md v1.1.0
# ---------------------------------------------------------------------------

# T004 — US1 #1: instanciación con bundle_dir y onnx_dir distintos
def test_init_with_separate_paths(patched_classifier, valid_bundle_dir, patched_embed_batch):
    """US1 #1 / SC-001: bundle_dir y onnx_dir apuntando a directorios distintos
    (caso típico de producción) deben construir el adapter correctamente.
    Verifica que el constructor de IntentClassifier recibió onnx_dir como
    model_dir y que .load() recibió bundle_dir.
    """
    from intent_classifier_adapter import IntentClassifierAdapter

    adapter = IntentClassifierAdapter(
        bundle_dir=str(valid_bundle_dir),
        onnx_dir="/opt/models/bge-m3-onnx",
    )

    assert bool(adapter) is True
    patched_classifier.assert_called_once()
    assert patched_classifier.call_args.kwargs["model_dir"] == "/opt/models/bge-m3-onnx"
    instance = patched_classifier.return_value
    instance.load.assert_called_once_with(str(valid_bundle_dir))


# T005 — US1 #2: omitir onnx_dir → usa MODEL_DIR como default
def test_init_with_only_bundle_dir_uses_model_dir_default(patched_classifier, valid_bundle_dir, patched_embed_batch):
    """US1 #2: si sólo se pasa bundle_dir, onnx_dir toma el default MODEL_DIR
    (configurable por Ops vía intent_router.config). Verifica que el constructor
    de IntentClassifier recibe MODEL_DIR como model_dir.
    """
    from intent_classifier_adapter import IntentClassifierAdapter
    from intent_router.config import MODEL_DIR

    adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))

    assert bool(adapter) is True
    assert patched_classifier.call_args.kwargs["model_dir"] == MODEL_DIR


# T006 — US1 #3 / US3: bundle_dir no configurado → MissingBundleConfigurationError
def test_init_requires_bundle_dir(monkeypatch):
    """US1 #3 / US3 / SC-004: sin bundle_dir explícito ni CORTEX_BUNDLE_DIR,
    levanta MissingBundleConfigurationError ANTES de tocar el filesystem (no se
    invoca el constructor de IntentClassifier; por eso este test no usa
    patched_classifier).
    """
    monkeypatch.delenv("CORTEX_BUNDLE_DIR", raising=False)

    from intent_classifier_adapter import IntentClassifierAdapter, MissingBundleConfigurationError

    with pytest.raises(MissingBundleConfigurationError) as exc_info:
        IntentClassifierAdapter()

    msg = str(exc_info.value)
    assert "CORTEX_BUNDLE_DIR" in msg
    assert "bundle_dir" in msg


# T009 — US3 #1: ONNX inválido → constructor raisea ANTES de .load()
def test_init_propagates_when_onnx_dir_invalid(patched_classifier):
    """US3 #1 / SC-006: si onnx_dir está mal, el constructor de IntentClassifier
    raisea (porque IntentClassifier(model_dir=onnx_dir, ...) llama load_onnx
    internamente). El método .load() del classifier NO debe haberse invocado.

    Discrimina el origen del error por el punto del bootstrap donde rompe,
    sin envolver excepciones (Constitution Principio X).
    """
    patched_classifier.side_effect = FileNotFoundError("model.onnx not found")
    from intent_classifier_adapter import IntentClassifierAdapter

    with pytest.raises(FileNotFoundError):
        IntentClassifierAdapter(
            bundle_dir="/whatever",
            onnx_dir="/missing-onnx",
        )

    # Verificación clave: instance.load NO se invocó porque el constructor falló.
    instance = patched_classifier.return_value
    instance.load.assert_not_called()


# T010 — US3 #2: bundle inválido → .load() raisea (constructor sí se llamó)
def test_init_propagates_when_bundle_dir_invalid(patched_classifier):
    """US3 #2 / SC-006: si bundle_dir está mal, el constructor de IntentClassifier
    construye correctamente (porque onnx_dir es válido) pero .load(bundle_dir)
    raisea. Verifica que el constructor sí se invocó con el onnx_dir correcto
    antes de que .load() rompiera con el bundle.
    """
    instance = patched_classifier.return_value
    instance.load.side_effect = FileNotFoundError("tfidf.joblib not found")
    from intent_classifier_adapter import IntentClassifierAdapter

    with pytest.raises(FileNotFoundError):
        IntentClassifierAdapter(
            bundle_dir="/missing-bundle",
            onnx_dir="/whatever",
        )

    # Verificación clave: el constructor sí se invocó con onnx_dir como
    # model_dir antes de que .load(bundle_dir) raiseara.
    patched_classifier.assert_called_once()
    assert patched_classifier.call_args.kwargs["model_dir"] == "/whatever"
    instance.load.assert_called_once_with("/missing-bundle")


# ---------------------------------------------------------------------------
# Spec 003 — Bootstrap validation (US1-US4)
# ---------------------------------------------------------------------------

# T004 [US1] — versión de bundle no soportada rechazada en bootstrap
def test_unsupported_bundle_version(patched_classifier, tmp_path):
    """US1: bundle con version=99 (int) levanta UnsupportedBundleVersionError
    antes del log model_load_success."""
    from structlog.testing import capture_logs

    from intent_classifier_adapter import IntentClassifierAdapter, UnsupportedBundleVersionError

    (tmp_path / "metadata.json").write_text(
        json.dumps({"version": 99, "classes": [f"intent_{i}" for i in range(7)], "threshold": 0.4, "margin": 0.2}),
        encoding="utf-8",
    )

    with capture_logs() as cap_logs:
        with pytest.raises(UnsupportedBundleVersionError) as exc_info:
            IntentClassifierAdapter(bundle_dir=str(tmp_path), onnx_dir="/fake/onnx")

    msg = str(exc_info.value)
    assert "99" in msg
    assert "[1]" in msg
    assert "model_load_success" not in [e["event"] for e in cap_logs]


# T006 [US2] — inconsistencia entre metadata.classes y clf.classes_ detectada
def test_bundle_integrity_error(patched_classifier, tmp_path):
    """US2: metadata.classes=['a','b','extra'] vs clf.classes_=['a','b']
    levanta BundleIntegrityError con conteos y diff antes de model_load_success."""
    from structlog.testing import capture_logs

    from intent_classifier_adapter import BundleIntegrityError, IntentClassifierAdapter

    (tmp_path / "metadata.json").write_text(
        json.dumps({"version": 1, "classes": ["a", "b", "extra"], "threshold": 0.4, "margin": 0.2}),
        encoding="utf-8",
    )
    instance = patched_classifier.return_value
    instance.clf.classes_ = ["a", "b"]

    with capture_logs() as cap_logs:
        with pytest.raises(BundleIntegrityError) as exc_info:
            IntentClassifierAdapter(bundle_dir=str(tmp_path), onnx_dir="/fake/onnx")

    msg = str(exc_info.value)
    assert "3" in msg   # metadata count
    assert "2" in msg   # clf count
    assert "extra" in msg  # diff
    assert "model_load_success" not in [e["event"] for e in cap_logs]


# T008 [US3] — dimensión de embeddings ONNX incompatible con LogReg
def test_embedder_dimension_mismatch(patched_classifier, valid_bundle_dir):
    """US3: embed_batch retorna (1,512) pero LogReg espera 1000 (1100-100)
    → EmbedderDimensionMismatchError con dims y path antes de model_load_success."""
    from structlog.testing import capture_logs

    from intent_classifier_adapter import EmbedderDimensionMismatchError, IntentClassifierAdapter

    instance = patched_classifier.return_value
    instance.clf.n_features_in_ = 1100
    instance.tfidf.transform.return_value = MagicMock(shape=(1, 100))  # expected = 1000

    with patch("intent_classifier_adapter.embed_batch") as mock_eb:
        mock_eb.return_value = np.zeros((1, 512), dtype=np.float32)  # observed = 512

        with capture_logs() as cap_logs:
            with pytest.raises(EmbedderDimensionMismatchError) as exc_info:
                IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir), onnx_dir="/fake/onnx")

    msg = str(exc_info.value)
    assert "512" in msg   # observed
    assert "1000" in msg  # expected
    assert str(valid_bundle_dir) in msg
    assert "model_load_success" not in [e["event"] for e in cap_logs]


# T010 [US4] — happy path: todas las validaciones pasan, model_load_success emitido
def test_bootstrap_happy_path(patched_classifier, valid_bundle_dir, patched_embed_batch):
    """US4: bundle íntegro y ONNX compatible → __init__ completa sin excepción,
    model_load_success emitido exactamente una vez."""
    from structlog.testing import capture_logs

    from intent_classifier_adapter import IntentClassifierAdapter

    with capture_logs() as cap_logs:
        adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir), onnx_dir="/fake/onnx")

    assert bool(adapter) is True
    success_events = [e for e in cap_logs if e["event"] == "model_load_success"]
    assert len(success_events) == 1


# ---------------------------------------------------------------------------
# Phase 2-4 — Spec 004: configuración por variables de entorno (US1, US2, US3)
# ---------------------------------------------------------------------------

# T004 [US1] — CORTEX_BUNDLE_DIR usada cuando no hay bundle_dir explícito
def test_bundle_dir_from_env(monkeypatch, patched_classifier, valid_bundle_dir, patched_embed_batch):
    """US1 / SC-002: CORTEX_BUNDLE_DIR definida → adapter arranca sin param explícito
    y bundle_dir resuelto al valor de la variable de entorno."""
    monkeypatch.setenv("CORTEX_BUNDLE_DIR", str(valid_bundle_dir))

    from intent_classifier_adapter import IntentClassifierAdapter

    adapter = IntentClassifierAdapter()

    assert str(adapter.bundle_dir) == str(valid_bundle_dir)


# T005 [US1] — CORTEX_ONNX_DIR reflejada en onnx_dir vía MODEL_DIR patched
def test_onnx_dir_from_env(monkeypatch, patched_classifier, valid_bundle_dir, patched_embed_batch):
    """US1 / SC-002: MODEL_DIR patcheado simula efecto de CORTEX_ONNX_DIR definida.
    onnx_dir del adapter toma el valor de MODEL_DIR (que en producción se resuelve
    desde CORTEX_ONNX_DIR en config.py al importar).
    """
    monkeypatch.setattr("intent_classifier_adapter.MODEL_DIR", Path("/test/onnx"))

    from intent_classifier_adapter import IntentClassifierAdapter

    adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))

    assert str(adapter.onnx_dir) == "/test/onnx"


# T006 [US2] — parámetro explícito gana sobre CORTEX_BUNDLE_DIR
def test_explicit_bundle_dir_wins_over_env(monkeypatch, patched_classifier, valid_bundle_dir, patched_embed_batch):
    """US2 / SC-002: con CORTEX_BUNDLE_DIR=/from/env, bundle_dir explícito gana."""
    monkeypatch.setenv("CORTEX_BUNDLE_DIR", "/from/env")

    from intent_classifier_adapter import IntentClassifierAdapter

    adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))

    assert str(adapter.bundle_dir) == str(valid_bundle_dir)
    assert str(adapter.bundle_dir) != "/from/env"


# T008 [US3] — CORTEX_BUNDLE_DIR vacío equivale a no definida
def test_empty_env_raises_missing_error(monkeypatch):
    """US3 / FR-004 / SC-002: CORTEX_BUNDLE_DIR='' trata como no configurada
    → MissingBundleConfigurationError (string vacío se ignora)."""
    monkeypatch.setenv("CORTEX_BUNDLE_DIR", "")

    from intent_classifier_adapter import IntentClassifierAdapter, MissingBundleConfigurationError

    with pytest.raises(MissingBundleConfigurationError):
        IntentClassifierAdapter()


# ---------------------------------------------------------------------------
# Spec 005 — Adapter híbrido con orquestación opt-in (v1.4.0)
# US1: sin engine inyectado / US2: con engine inyectado / US3: RAG reservado
# ---------------------------------------------------------------------------

from unittest.mock import AsyncMock


@pytest.fixture
def mock_decision_engine() -> AsyncMock:
    """AsyncMock para `DecisionEngineAdapter.resolve()`.

    Cada test configura `mock_decision_engine.resolve.return_value` antes de
    ejercitar el adapter. El AsyncMock garantiza que el `await` en
    `classify_intent` resuelva con el `AdapterResult` configurado.
    """
    return AsyncMock()


@pytest.fixture
def adapter_with_engine(
    patched_classifier, valid_bundle_dir, patched_embed_batch, mock_decision_engine
):
    """Adapter instanciado con `decision_engine` inyectado (US2).

    Reuso de las fixtures Spec 001-004 (patched_classifier, valid_bundle_dir,
    patched_embed_batch) para no requerir filesystem ni modelo real.
    """
    from intent_classifier_adapter import IntentClassifierAdapter
    return IntentClassifierAdapter(
        bundle_dir=str(valid_bundle_dir),
        onnx_dir="/fake/onnx",
        decision_engine=mock_decision_engine,
    )


# --- US1 (Spec 005): adapter sin engine inyectado ----------------------------

# T009 [US1]
async def test_engine_not_invoked_when_not_injected(adapter, patched_classifier):
    """FR-013 / Acceptance US1 #1: sin `decision_engine` inyectado, ningún
    engine es invocado, sin importar el `campaign_id` que pase el caller.
    Adicionalmente verifica FR-027: no se emite log INFO `engine_fallback`
    cuando no hay engine (no hay nada que reportar).
    """
    from structlog.testing import capture_logs

    with capture_logs() as cap_logs:
        result = await adapter.classify_intent(
            transcript="cliente paga todo mañana",
            current_state="ESCUCHA_CLIENTE",
            transitions={"promesa_pago": "CONFIRMAR"},
            campaign_id="bam_mora30",  # presente, pero engine=None bloquea el gate
        )

    # El classifier sí se invoca (camino normal sin engine).
    instance = patched_classifier.return_value
    instance.predict.assert_called_once_with("cliente paga todo mañana")

    # FR-018: transition resuelta vía transitions.get(intent).
    assert result.transition == "CONFIRMAR"
    assert result.extracted is None

    # FR-027 (negativa): sin engine no se emite log de fallback.
    assert not any(
        log_entry.get("event") == "engine_fallback" for log_entry in cap_logs
    ), "FR-027 violado: engine_fallback emitido sin engine inyectado"


# T011 [US1]
async def test_fallback_to_transitions_when_no_engine_injected(adapter):
    """FR-018 / Acceptance US1 #1: con engine=None y confidence ≥ threshold,
    `result.transition = transitions.get(intent)` (no se invoca engine)."""
    transitions = {"promesa_pago": "CONFIRMAR", "rechaza": "NEGOCIACION"}
    result = await adapter.classify_intent(
        transcript="cliente paga todo",
        current_state="ESCUCHA_CLIENTE",
        transitions=transitions,
    )
    assert result.transition == "CONFIRMAR"  # mock retorna intent="promesa_pago"
    assert result.extracted is None


# --- US2 (Spec 005): adapter con engine inyectado ----------------------------

# T014 [US2]
async def test_engine_invoked_when_injected_and_classification_confident(
    adapter_with_engine, mock_decision_engine
):
    """FR-013 + FR-014 + FR-015 / Acceptance US2 #1: con engine inyectado,
    confidence ≥ threshold y campaign_id no vacío, el engine se invoca con
    los args correctos y el resultado se empaqueta en RouterResult.

    FR-027 (negativa): no se emite log INFO `engine_fallback` cuando engine
    resuelve exitosamente.
    """
    from decision_engine.adapter import AdapterResult
    from structlog.testing import capture_logs

    mock_decision_engine.resolve.return_value = AdapterResult(
        resolved=True,
        decision={
            "next_state": "S2",
            "strategy_prompt": "Confirma monto y fecha",
            "variables": {"k": "v"},
        },
    )

    with capture_logs() as cap_logs:
        result = await adapter_with_engine.classify_intent(
            transcript="acepto pagar 500 mañana",
            current_state="ESCUCHA_CLIENTE",
            transitions={"promesa_pago": "@decision_engine"},
            campaign_id="bam_mora30",
            session_id="sess_abc",
            session_variables={"dias_mora": 30},
        )

    # FR-014: args del engine.
    mock_decision_engine.resolve.assert_awaited_once()
    call = mock_decision_engine.resolve.await_args
    assert call.kwargs["campaign_id"] == "bam_mora30"
    assert call.kwargs["state"] == "ESCUCHA_CLIENTE"
    assert call.kwargs["intent"] == "promesa_pago"
    assert call.kwargs["intent_confidence"] == pytest.approx(0.92)
    assert call.kwargs["session_variables"] == {"dias_mora": 30}
    assert call.kwargs["session_id"] == "sess_abc"

    # FR-015 / FR-019: empaquetado.
    assert result.transition == "S2"
    assert result.extracted == {"strategy_prompt": "Confirma monto y fecha", "k": "v"}
    assert result.intent == "promesa_pago"

    # FR-027 (negativa): engine resolvió → no log de fallback.
    assert not any(
        log_entry.get("event") == "engine_fallback" for log_entry in cap_logs
    ), "FR-027 violado: engine_fallback emitido cuando engine resolvió"


# T014b [US2]
async def test_globals_kwarg_is_absorbed_without_typeerror(
    adapter_with_engine, mock_decision_engine
):
    """GB puede pasar `globals=...`; el adapter debe absorberlo sin TypeError."""
    from decision_engine.adapter import AdapterResult

    mock_decision_engine.resolve.return_value = AdapterResult(
        resolved=True,
        decision={
            "next_state": "S2",
            "strategy_prompt": "Confirma monto y fecha",
            "variables": {"k": "v"},
        },
    )

    result = await adapter_with_engine.classify_intent(
        transcript="acepto pagar 500 mañana",
        current_state="ESCUCHA_CLIENTE",
        transitions={"promesa_pago": "@decision_engine"},
        campaign_id="bam_mora30",
        session_id="sess_abc",
        session_variables={"dias_mora": 30},
        globals=[("g_help", "always"), ("g_pricing", "when_amount > 1000")],
    )

    assert result.transition == "S2"
    mock_decision_engine.resolve.assert_awaited_once()
    assert "globals" not in mock_decision_engine.resolve.await_args.kwargs


# T015 [US2]
async def test_engine_not_invoked_when_classification_below_threshold(
    patched_classifier, valid_bundle_dir, patched_embed_batch, mock_decision_engine
):
    """FR-012 + FR-013 / Acceptance US2 #2: con confidence < threshold el
    engine NO se invoca; result.transition es None y extracted es None.

    FR-027 (negativa): el threshold filtra antes de invocar engine →
    ningún log `engine_fallback`.
    """
    from intent_classifier_adapter import IntentClassifierAdapter
    from intent_router.schemas import ClassificationResult
    from structlog.testing import capture_logs

    instance = patched_classifier.return_value
    instance.predict.return_value = ClassificationResult(
        intent="negociacion",
        confidence=0.30,  # < threshold default 0.40
        margin=0.05,
        abstained=False,
        top2_intent="rechaza",
        top2_confidence=0.25,
    )

    adapter = IntentClassifierAdapter(
        bundle_dir=str(valid_bundle_dir),
        onnx_dir="/fake/onnx",
        decision_engine=mock_decision_engine,
    )

    with capture_logs() as cap_logs:
        result = await adapter.classify_intent(
            transcript="texto ambiguo",
            current_state="ESCUCHA_CLIENTE",
            transitions={"negociacion": "RENEG"},
            campaign_id="bam_mora30",
        )

    mock_decision_engine.resolve.assert_not_awaited()
    assert result.transition is None
    assert result.extracted is None
    assert result.intent == "negociacion"
    assert result.confidence == pytest.approx(0.30)

    assert not any(
        log_entry.get("event") == "engine_fallback" for log_entry in cap_logs
    ), "FR-027 violado: engine_fallback emitido tras filtro de threshold"


# T016 [US2]
async def test_pack_with_decision_when_engine_resolves(adapter_with_engine, mock_decision_engine):
    """FR-019 + FR-024: cuando engine resuelve, `_pack_with_decision` retorna
    `extracted` con `strategy_prompt` + spread de `variables`."""
    from decision_engine.adapter import AdapterResult

    mock_decision_engine.resolve.return_value = AdapterResult(
        resolved=True,
        decision={
            "next_state": "PROMESA_CONFIRMADA",
            "strategy_prompt": "Confirma el monto y la fecha",
            "variables": {"monto_acordado": 500, "fecha_pago": "2026-05-10"},
        },
    )
    result = await adapter_with_engine.classify_intent(
        transcript="acepto",
        current_state="X",
        transitions={"promesa_pago": "@decision_engine"},
        campaign_id="bam_mora30",
    )

    assert result.transition == "PROMESA_CONFIRMADA"
    assert result.extracted is not None
    assert result.extracted["strategy_prompt"] == "Confirma el monto y la fecha"
    assert result.extracted["monto_acordado"] == 500
    assert result.extracted["fecha_pago"] == "2026-05-10"


# T017 [US2]
async def test_fallback_to_transitions_when_engine_returns_resolved_false(
    adapter_with_engine, mock_decision_engine
):
    """FR-016 / Acceptance US2 #3: con engine inyectado pero resolved=False,
    se cae al camino normal (transitions.get) Y se emite log INFO
    `engine_fallback` con campos enumerados."""
    from decision_engine.adapter import AdapterResult
    from structlog.testing import capture_logs

    mock_decision_engine.resolve.return_value = AdapterResult(
        resolved=False,
        decision=None,
        fallback_reason="unmapped_router_intent",
    )
    transitions = {"promesa_pago": "FALLBACK_STATE"}

    with capture_logs() as cap_logs:
        result = await adapter_with_engine.classify_intent(
            transcript="acepto",
            current_state="ESCUCHA_CLIENTE",
            transitions=transitions,
            campaign_id="bam_mora30",
        )

    # Caída al camino normal.
    assert result.transition == "FALLBACK_STATE"
    assert result.extracted is None

    # FR-016: log INFO emitido con campos enumerados.
    fallback_logs = [le for le in cap_logs if le.get("event") == "engine_fallback"]
    assert len(fallback_logs) == 1, f"Esperado 1 log engine_fallback, got {len(fallback_logs)}"
    log_entry = fallback_logs[0]
    assert log_entry["campaign_id"] == "bam_mora30"
    assert log_entry["state"] == "ESCUCHA_CLIENTE"
    assert log_entry["intent"] == "promesa_pago"
    assert log_entry["reason"] == "unmapped_router_intent"
    assert log_entry["confidence"] == pytest.approx(0.92)


# T018 [US2]
async def test_session_variables_not_mutated_by_adapter(
    adapter_with_engine, mock_decision_engine
):
    """FR-020 / Acceptance US2 #5: el adapter NO muta el dict
    `session_variables` recibido (ni añade, modifica ni elimina keys)."""
    from decision_engine.adapter import AdapterResult

    mock_decision_engine.resolve.return_value = AdapterResult(
        resolved=True,
        decision={"next_state": "S2", "strategy_prompt": "p", "variables": {}},
    )

    session_variables = {"x": 1, "y": "hello"}
    original_id = id(session_variables)
    snapshot = dict(session_variables)

    await adapter_with_engine.classify_intent(
        transcript="acepto",
        current_state="X",
        transitions={"promesa_pago": "@decision_engine"},
        campaign_id="bam_mora30",
        session_variables=session_variables,
    )

    assert id(session_variables) == original_id
    assert session_variables == snapshot


# T019 [US2]
async def test_extracted_dict_contains_strategy_prompt_and_de_metadata(
    adapter_with_engine, mock_decision_engine
):
    """FR-019 + FR-024: cuando `variables` incluye keys con prefijo `de_*` y
    keys de dominio (e.g., `monto`), todas se propagan tal cual al `extracted`
    junto con `strategy_prompt` (top-level). El adapter no renombra ni añade
    prefijos.
    """
    from decision_engine.adapter import AdapterResult

    mock_decision_engine.resolve.return_value = AdapterResult(
        resolved=True,
        decision={
            "next_state": "S2",
            "strategy_prompt": "P",
            "variables": {
                "de_action": "speak",
                "de_path": "rule_42",
                "monto": 500,
            },
        },
    )

    result = await adapter_with_engine.classify_intent(
        transcript="acepto",
        current_state="X",
        transitions={"promesa_pago": "@decision_engine"},
        campaign_id="bam_mora30",
    )

    assert result.extracted == {
        "strategy_prompt": "P",
        "de_action": "speak",
        "de_path": "rule_42",
        "monto": 500,
    }


# --- US3 (Spec 005): RAG reservado en la firma -------------------------------

# T022 [US3]
def test_rag_param_accepted_and_stored(patched_classifier, valid_bundle_dir, patched_embed_batch):
    """FR-001 + FR-017 / Acceptance US3 #1: el constructor acepta `rag` opt-in
    y lo persiste como `self._rag`. La firma lista `rag` como sexto param."""
    import inspect

    from intent_classifier_adapter import IntentClassifierAdapter

    rag_mock = MagicMock(name="RAGRetrieverStub")
    adapter = IntentClassifierAdapter(
        bundle_dir=str(valid_bundle_dir),
        onnx_dir="/fake/onnx",
        rag=rag_mock,
    )
    assert adapter._rag is rag_mock

    sig = inspect.signature(IntentClassifierAdapter.__init__)
    names = list(sig.parameters.keys())
    # ['self', 'bundle_dir', 'onnx_dir', 'threshold', 'margin', 'decision_engine', 'rag']
    assert names[6] == "rag", f"Expected 'rag' como 6º param nombrado, got {names}"


# T023 [US3]
async def test_rag_not_invoked_in_classify_intent(
    patched_classifier, valid_bundle_dir, patched_embed_batch
):
    """FR-017 / Acceptance US3 #2: con `rag` inyectado pero `decision_engine=None`,
    el RAG no se invoca durante `classify_intent` (queda reservado para futuro)."""
    from intent_classifier_adapter import IntentClassifierAdapter

    rag_mock = MagicMock(name="RAGRetrieverStub")
    adapter = IntentClassifierAdapter(
        bundle_dir=str(valid_bundle_dir),
        onnx_dir="/fake/onnx",
        rag=rag_mock,
    )

    await adapter.classify_intent(
        transcript="cliente paga todo",
        current_state="X",
        transitions={"promesa_pago": "CONFIRMAR"},
    )

    # El mock no debe haber recibido ninguna llamada a sus métodos.
    assert rag_mock.method_calls == [], (
        f"FR-017 violado: RAG fue invocado: {rag_mock.method_calls}"
    )

# ---------------------------------------------------------------------------
# Backend lite (v1.5.0) — backend global por proceso, con extracción
# ---------------------------------------------------------------------------

@pytest.fixture
def lite_adapter(monkeypatch):
    """Adapter en modo lite: sin bundle ONNX, sin env vars, sin mocks."""
    from intent_classifier_adapter import IntentClassifierAdapter

    # Prueba que lite NO requiere CORTEX_BUNDLE_DIR ni artefactos de modelo.
    monkeypatch.delenv("CORTEX_BUNDLE_DIR", raising=False)
    return IntentClassifierAdapter(intent_backend="lite")


# Schemas reales de taller_v3 (lo que GB pasa en extract_fields, ws:2694)
ESCALA_FIELD = [{
    "name": "t1_calificacion_tiempo_espera_recepcion",
    "description": "Calificación del tiempo de espera",
    "type": "enum",
    "choices": ["Muy bueno", "Bueno", "Regular", "Malo", "Muy malo"],
}]
SINO_FIELD = [{
    "name": "t5_informacion_trabajos_realizados",
    "description": "¿Le informaron los trabajos?",
    "type": "enum",
    "choices": ["Si", "No"],
}]
CONFORMIDAD_FIELD = [{
    "name": "t9_conformidad_costo_servicio_factura",
    "description": "Conformidad con el costo",
    "type": "enum",
    "choices": ["Si", "No"],
}]
P10_FIELD = [{
    "name": "t10_inconformidad_precio_repuesto_mano_obra",
    "description": "Motivo de inconformidad",
    "type": "enum",
    "choices": ["Precio del repuesto", "Mano de obra", "Ambos"],
}]
COMENTARIO_FIELD = [{
    "name": "queja_comentario_sugerencia",
    "description": "Comentario final",
    "type": "string",
}]


def test_lite_init_sin_bundle_ni_env(lite_adapter):
    """Modo lite arranca sin CORTEX_BUNDLE_DIR ni modelo en disco."""
    assert lite_adapter.classifier is None
    assert lite_adapter.bundle_dir is None
    assert bool(lite_adapter) is True  # FR-010: sigue truthy


def test_backend_desconocido_falla_en_bootstrap():
    from intent_classifier_adapter import IntentClassifierAdapter
    with pytest.raises(ValueError):
        IntentClassifierAdapter(intent_backend="gotenks")


async def test_lite_identidad_sin_extraccion(lite_adapter):
    """Estado sin extract_fields (SALUDO): transición directa, extracted=None."""
    result = await lite_adapter.classify_intent(
        transcript="sí así es",
        current_state="SALUDO",
        transitions={
            "confirma_identidad": "MOTIVO_LLAMADA",
            "no_es_persona": "CIERRE_NO_ES_PERSONA",
            "respuesta_ambigua": "ACLARACION_SALUDO",
        },
    )
    assert result.transition == "MOTIVO_LLAMADA"
    assert result.confidence >= 0.7
    assert result.extracted is None


async def test_lite_escala_extrae_choice_exacto(lite_adapter):
    """Escala: transición + extracted con el choice EXACTO del YAML."""
    result = await lite_adapter.classify_intent(
        transcript="eh muy bueno",
        current_state="PREGUNTA_1",
        transitions={
            "respuesta_positiva": "P2_TRAS_P1_POSITIVO",
            "respuesta_negativa": "P2_TRAS_P1_NEGATIVO",
        },
        extract_fields=ESCALA_FIELD,
    )
    assert result.transition == "P2_TRAS_P1_POSITIVO"
    assert result.extracted == {"t1_calificacion_tiempo_espera_recepcion": "Muy bueno"}
    assert result.confidence >= 0.7


async def test_lite_sino_mapea_polaridad(lite_adapter):
    """Sí/No: 'sí me informaron' → 'Si' con el casing del YAML."""
    result = await lite_adapter.classify_intent(
        transcript="sí me informaron",
        current_state="P5_TRAS_P4_SI",
        transitions={"respuesta_si": "P6_SI", "respuesta_no": "P6_NO"},
        extract_fields=SINO_FIELD,
    )
    assert result.transition == "P6_SI"
    assert result.extracted == {"t5_informacion_trabajos_realizados": "Si"}


async def test_lite_conformidad_extrae_no(lite_adapter):
    """Conformidad: queja de precio → no_conforme → 'No'."""
    result = await lite_adapter.classify_intent(
        transcript="me pareció algo elevado",
        current_state="P9_TRAS_P8_POSITIVO",
        transitions={"conforme": "COMENTARIOS", "no_conforme": "PREGUNTA_10"},
        extract_fields=CONFORMIDAD_FIELD,
    )
    assert result.transition == "PREGUNTA_10"
    assert result.extracted == {"t9_conformidad_costo_servicio_factura": "No"}


async def test_lite_p10_rescate_por_choices(lite_adapter):
    """P10: sin léxico propio, matchea transcript contra choices (salida única)."""
    result = await lite_adapter.classify_intent(
        transcript="por ambos",
        current_state="PREGUNTA_10",
        transitions={"respuesta_obtenida": "COMENTARIOS_FINALES_TRAS_P10"},
        extract_fields=P10_FIELD,
    )
    assert result.transition == "COMENTARIOS_FINALES_TRAS_P10"
    assert result.extracted == {
        "t10_inconformidad_precio_repuesto_mano_obra": "Ambos"
    }


async def test_lite_comentario_preserva_transcript_original(lite_adapter):
    """Comentario: extracted = transcript ORIGINAL (acentos y puntuación)."""
    texto = "Me atendieron muy mal en recepción, ¡una hora esperando!"
    result = await lite_adapter.classify_intent(
        transcript=texto,
        current_state="COMENTARIOS_FINALES",
        transitions={"respuesta_obtenida": "CIERRE", "no_tiene_comentarios": "CIERRE"},
        extract_fields=COMENTARIO_FIELD,
    )
    assert result.transition == "CIERRE"
    assert result.extracted == {"queja_comentario_sugerencia": texto}


async def test_lite_sin_comentarios_transiciona_sin_dato(lite_adapter):
    """'no ninguna' → transición sin extracted (campo legítimamente vacío)."""
    result = await lite_adapter.classify_intent(
        transcript="no ninguna",
        current_state="COMENTARIOS_FINALES",
        transitions={"respuesta_obtenida": "CIERRE", "no_tiene_comentarios": "CIERRE"},
        extract_fields=COMENTARIO_FIELD,
    )
    assert result.transition == "CIERRE"
    assert result.extracted is None


async def test_lite_colapso_escala_se_abstiene(lite_adapter):
    """'sí' en pregunta de escala (colapso) → abstención → GB cae a LLM."""
    result = await lite_adapter.classify_intent(
        transcript="sí",
        current_state="PREGUNTA_1",
        transitions={
            "respuesta_positiva": "P2_POS",
            "respuesta_negativa": "P2_NEG",
        },
        extract_fields=ESCALA_FIELD,
    )
    assert result.transition is None
    assert result.confidence < 0.7
    assert result.extracted is None


async def test_lite_estado_no_reconocible_se_abstiene(lite_adapter):
    """Estado con transiciones sin firma conocida → abstención (LLM)."""
    result = await lite_adapter.classify_intent(
        transcript="quiero pagar mi deuda",
        current_state="ESTADO_VENTAS",
        transitions={"promesa_pago": "CONFIRMAR", "objecion": "MANEJO"},
    )
    assert result.transition is None
    assert result.confidence == 0.0


async def test_lite_transcript_vacio(lite_adapter):
    """FR-009 precede al camino lite."""
    result = await lite_adapter.classify_intent(
        transcript="",
        current_state="SALUDO",
        transitions={"confirma_identidad": "MOTIVO"},
    )
    assert result.intent is None
    assert result.confidence == 0.0


async def test_lite_no_muta_transitions(lite_adapter):
    """FR-021 aplica también al camino lite."""
    transitions = {"acepta": "PREGUNTA_1", "rechaza": "CIERRE_NO_DISPONIBLE"}
    snapshot = dict(transitions)
    await lite_adapter.classify_intent(
        transcript="sí claro",
        current_state="MOTIVO_LLAMADA",
        transitions=transitions,
    )
    assert transitions == snapshot


def test_default_es_heavy(adapter):
    """Sin intent_backend, el adapter queda en heavy (byte-idéntico)."""
    assert adapter._intent_backend == "heavy"
    assert adapter._lite is None
    assert adapter.classifier is not None


# ---------------------------------------------------------------------------
# Léxico dinámico por campaña (L1 paso 3) — kwargs opt-in
# ---------------------------------------------------------------------------

async def test_heavy_ignora_kwargs_de_lexicon(adapter, mock_classifier_result):
    """Modo heavy absorbe los kwargs del léxico sin TypeError ni cambio de
    comportamiento (diseño §7: cada router ignora lo que no usa)."""
    result = await adapter.classify_intent(
        transcript="cliente paga todo mañana",
        current_state="ESCUCHA_CLIENTE",
        transitions={"promesa_pago": "CONFIRMAR"},
        lexicon={"intents": {"objecion": {"phrases": ["muy caro"]}}},
        lexicon_schema_version=1,
        lexicon_sha256="sha-cualquiera",
    )
    assert result.intent == mock_classifier_result.intent
    assert result.transition == "CONFIRMAR"
    # Heavy nunca instancia el registry (solo el modo lite lo usa).
    assert adapter._lexicon_registry is None
