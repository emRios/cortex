# Quickstart: Adapter híbrido con orquestación opt-in

**Feature**: `005-adapter-hibrido-orquestacion`
**Audiencia**: ingenieros que mantienen el adapter o integran nuevos callers.

---

## TL;DR

`IntentClassifierAdapter` v1.4.0 mantiene exactamente el comportamiento de v1.3.0 cuando se construye sin `decision_engine`. Cuando recibe un `DecisionEngineAdapter` inyectado y un `campaign_id` no vacío, orquesta internamente classifier + engine y retorna un `RouterResult` enriquecido con la decisión.

---

## Caso 1 — Sin engine (Fase 1, drop-in con GB legacy)

```python
from intent_classifier_adapter import IntentClassifierAdapter

adapter = IntentClassifierAdapter(
    bundle_dir="/data/cortex/bundles/v1",
    onnx_dir="/opt/models/bge-m3-onnx",
)

result = await adapter.classify_intent(
    transcript="cliente paga todo mañana",
    current_state="ESCUCHA_CLIENTE",
    transitions={"promesa_pago": "CONFIRMAR"},
)

# result.intent = "promesa_pago"
# result.transition = "CONFIRMAR"  (de transitions.get(intent))
# result.extracted = None
```

Comportamiento idéntico a v1.3.0. GB legacy puede seguir invocándolo sin cambios.

---

## Caso 2 — Con engine inyectado (Fase 2)

```python
from intent_classifier_adapter import IntentClassifierAdapter
from decision_engine.adapter import DecisionEngineAdapter

engine = DecisionEngineAdapter.from_db(db_conn)

adapter = IntentClassifierAdapter(
    bundle_dir="/data/cortex/bundles/v1",
    onnx_dir="/opt/models/bge-m3-onnx",
    decision_engine=engine,
)

result = await adapter.classify_intent(
    transcript="acepto pagar 500 mañana",
    current_state="ESCUCHA_CLIENTE",
    transitions={"acepta_pagar": "@decision_engine"},
    campaign_id="bam_mora30",
    session_id="sess_abc123",
    session_variables={"dias_mora": 30, "outstanding_balance": 500},
)

# Si engine resuelve:
#   result.transition = "PROMESA_CONFIRMADA"  (decision["next_state"])
#   result.extracted = {"strategy_prompt": "...", "monto_acordado": 500, ...}
#
# Si engine NO resuelve (e.g., unmapped_router_intent):
#   se loguea INFO engine_fallback
#   result.transition = "@decision_engine"   (de transitions.get(intent))
#   result.extracted = None
```

---

## Caso 3 — Confianza por debajo del threshold

```python
adapter = IntentClassifierAdapter(
    bundle_dir="/data/cortex/bundles/v1",
    decision_engine=engine,
    threshold=0.40,  # default
)

# transcript ambiguo, classifier retorna confidence=0.25
result = await adapter.classify_intent(
    transcript="mmm no sé",
    current_state="ESCUCHA_CLIENTE",
    transitions={},
    campaign_id="bam_mora30",
)

# result.intent = "negociacion"  (o lo que sea)
# result.confidence = 0.25
# result.transition = None       (engine NO se invoca)
# result.extracted = None
```

GB descarta el turno con su lógica actual al ver `transition=None` y/o `confidence` baja.

---

## Caso 4 — Construcción con env vars (Spec 004 preservado)

```python
import os
os.environ["CORTEX_BUNDLE_DIR"] = "/data/cortex/bundles/v1"
os.environ["CORTEX_ONNX_DIR"] = "/opt/models/bge-m3-onnx"

from intent_classifier_adapter import IntentClassifierAdapter

adapter = IntentClassifierAdapter()  # bundle_dir y onnx_dir desde env
```

Sin cambios respecto a v1.3.0.

---

## Testing con `AsyncMock`

```python
from unittest.mock import AsyncMock
from decision_engine.adapter import AdapterResult
from intent_classifier_adapter import IntentClassifierAdapter

@pytest.fixture
def mock_decision_engine():
    return AsyncMock()

@pytest.fixture
def adapter_with_engine(patched_classifier, valid_bundle_dir, patched_embed_batch, mock_decision_engine):
    return IntentClassifierAdapter(
        bundle_dir=str(valid_bundle_dir),
        onnx_dir="/fake/onnx",
        decision_engine=mock_decision_engine,
    )

async def test_engine_resolves_happy_path(adapter_with_engine, mock_decision_engine):
    mock_decision_engine.resolve.return_value = AdapterResult(
        resolved=True,
        decision={
            "next_state": "PROMESA_CONFIRMADA",
            "strategy_prompt": "Confirma el monto y la fecha",
            "variables": {"monto_acordado": 500},
            # ... resto de keys del contrato del engine
        },
    )

    result = await adapter_with_engine.classify_intent(
        transcript="acepto pagar 500 mañana",
        current_state="ESCUCHA_CLIENTE",
        transitions={"acepta_pagar": "@decision_engine"},
        campaign_id="bam_mora30",
    )

    assert result.transition == "PROMESA_CONFIRMADA"
    assert result.extracted == {
        "strategy_prompt": "Confirma el monto y la fecha",
        "monto_acordado": 500,
    }

    mock_decision_engine.resolve.assert_awaited_once()
```

---

## Verificación de éxito (SC-001 a SC-007)

```bash
# Todos los tests deben pasar (SC-003)
pytest tests/test_intent_classifier_adapter.py -v

# Inspección estática: cero queries DB en classify_intent (SC-004)
grep -nE "(SELECT|INSERT|UPDATE|DELETE|conn\.|cursor\.)" src/intent_classifier_adapter.py
# resultado esperado: vacío

# Verificar firma del constructor (SC-005)
python -c "
import inspect
from intent_classifier_adapter import IntentClassifierAdapter
sig = inspect.signature(IntentClassifierAdapter.__init__)
assert list(sig.parameters.keys()) == [
    'self', 'bundle_dir', 'onnx_dir', 'threshold', 'margin', 'decision_engine', 'rag'
]
print('OK')
"

# Verificar firma de classify_intent (12 params)
python -c "
import inspect
from intent_classifier_adapter import IntentClassifierAdapter
sig = inspect.signature(IntentClassifierAdapter.classify_intent)
assert len(sig.parameters) == 12
print('OK')
"
```

---

## Rollback

Si v1.4.0 se debe revertir, basta con:

1. Revertir `src/intent_classifier_adapter.py` a la versión previa al merge.
2. Revertir `tests/test_intent_classifier_adapter.py` (los 8 tests nuevos + las actualizaciones de los 2 tests de signature).
3. Cualquier caller que ya esté pasando los 3 params nuevos seguirá funcionando porque al revertir, esos params no existen — pero tampoco causa error: si los pasa como **keyword**, falla con `TypeError`. Por eso esta spec recomienda **NO** modificar GB hasta que v1.4.0 esté estable.

`RouterResult` no cambia, así que los consumidores downstream del resultado no requieren cambio.

---

## Referencias

- Spec: [`spec.md`](./spec.md)
- Plan: [`plan.md`](./plan.md)
- Contrato: [`contracts/adapter-hibrido-contract.md`](./contracts/adapter-hibrido-contract.md)
- Data model: [`data-model.md`](./data-model.md)
- Research: [`research.md`](./research.md)
- Acuerdos canónicos: [`docs/CORTEX_ACUERDOS.md`](../../docs/CORTEX_ACUERDOS.md) §3
- Boundary del engine: [`docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md`](../../docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md)
- Constitution: [`.specify/memory/constitution.md`](../../.specify/memory/constitution.md)
