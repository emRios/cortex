# Guía Rápida: IntentClassifierAdapter

**Versión**: 1.0.0  
**Audiencia**: Integradores GB, desarrolladores Cortex  
**Duración estimada**: 5 minutos para integración básica  

---

## Instalación

Todas las dependencias ya están en `requirements.txt`:

```bash
pip install -r requirements.txt
```

No se necesita instalación adicional de librerías.

---

## Uso Básico

### 1. Importar

```python
from src.intent_classifier_adapter import IntentClassifierAdapter
```

### 2. Instanciar (Bootstrap)

```python
# En el main.py de GoldenBridge (o equivalente)
adapter = IntentClassifierAdapter(
    classifier_dir="models/intent_router_v1"  # Path al modelo preentrenado
)
# Si modelo no existe → FileNotFoundError (fail-fast en bootstrap)
```

### 3. Llamar durante turno

```python
# En websocket_server.py o equivalente (turno conversacional)
result = await adapter.classify_intent(
    transcript="cliente dijo esto",
    current_state="ESCUCHA_CLIENTE",
    transitions={"promesa_pago": "CONFIRMAR", "rechaza": "NEGOCIACION"},
    # Resto de parámetros opcionales (adapter los ignora)
)

# result es RouterResult inmutable
print(f"Intent: {result.intent}, Confidence: {result.confidence}, Latency: {result.latency_ms}ms")

# Lógica GB
if result.confidence >= 0.7:  # GB aplica su propio threshold
    # Usar intent
    next_state = transitions.get(result.intent)
else:
    # Baja confianza: LLM fallback
    next_state = "LLM_DECISION"
```

---

## Cambios en GoldenBridge

### Antes (Legacy IntentRouter)

```python
# main.py
from intent_router import IntentRouter

class GoldenBridgeServer:
    def __init__(self):
        self.intent_router = IntentRouter(model_dir="models/intent_router_v1")
```

### Después (Fase 1: IntentClassifierAdapter)

```python
# main.py — CAMBIOS MÍNIMOS (~2 líneas)
from src.intent_classifier_adapter import IntentClassifierAdapter  # ← Cambio 1

class GoldenBridgeServer:
    def __init__(self):
        self.intent_router = IntentClassifierAdapter(  # ← Cambio 2
            classifier_dir="models/intent_router_v1"
        )
        # Todo lo demás igual. El rest del código no necesita cambios.
```

**Diferencia**: 1 línea import + 1 línea nombre de clase = 2 líneas de código (dentro del ~10 líneas estimadas por Acuerdos).

---

## Testing

### Fixture (pytest)

```python
import pytest
from src.intent_classifier_adapter import IntentClassifierAdapter

@pytest.fixture
def adapter():
    """Retorna adapter con modelo preentrenado para testing."""
    return IntentClassifierAdapter(classifier_dir="models/intent_router_v1")
```

### Test Básico

```python
@pytest.mark.asyncio
async def test_classify_simple(adapter):
    result = await adapter.classify_intent(
        transcript="cliente paga todo",
        current_state="ESCUCHA_CLIENTE",
        transitions={},
    )
    assert result.intent is not None
    assert 0.0 <= result.confidence <= 1.0  # Softmax range [0.0, 1.0]
    assert result.latency_ms >= 0.0
    assert result.extracted is None
    assert result.transition is None
```

### Test Empty Transcript

```python
@pytest.mark.asyncio
async def test_empty_transcript(adapter):
    result = await adapter.classify_intent(
        transcript="",
        current_state="ESCUCHA_CLIENTE",
        transitions={},
    )
    assert result == RouterResult()  # Todos campos default
```

---

## Observabilidad

### Logging en Bootstrap

El adapter usa structlog para logs de inicialización:

```python
# Dentro de IntentClassifierAdapter.__init__():
log.info("model_load_started", classifier_dir=classifier_dir)
# ...
log.info("model_load_success", intent_count=len(clf.classes_))
```

Para capturar logs en GB:

```python
import structlog
logger = structlog.get_logger()
# Logs aparecen en stderr o tu pipeline de logging configuro
```

### Métricas en Turno

Cada `RouterResult` incluye `latency_ms`. Ejemplo:

```python
result = await adapter.classify_intent(...)
print(f"Classification took {result.latency_ms}ms")

# Latencia disponible vía RouterResult.latency_ms para consumo del llamador.
# No es responsabilidad del adapter; es decisión del consumidor qué hacer con la métrica.
```

---

## Manejo de Errores

### Caso 1: Modelo No Cargado (Bootstrap)

```python
try:
    adapter = IntentClassifierAdapter(classifier_dir="/invalid/path")
except FileNotFoundError as e:
    logger.error("Model not found; GoldenBridge cannot start", error=e)
    sys.exit(1)
```

**Acción**: Fail-fast. GB no arranca sin modelo. Correcto.

### Caso 2: Transcript Vacío (Turno)

```python
result = await adapter.classify_intent(
    transcript="",
    current_state="X",
    transitions={}
)
# result == RouterResult()
# GB: Detecta confidence=0.0 → usa fallback LLM. Correcto.
```

### Caso 3: Modelo Falla Excepcionalmente (Turno Raro)

Sí el modelo crashea durante un call (OOM, etc.), excepción propaga:

```python
try:
    result = await adapter.classify_intent(...)
except RuntimeError as e:
    logger.error("Classifier failed; using LLM fallback", error=e)
    # GB decide: LLM_DECISION o error recovery
```

Esta es una excepción programática rara. Ops debe investigar. Correcto per Constitution X.

---

## Deployment

### Modelos Preentrenados

Requiere modelo en disco:
```
models/
└── intent_router_v1/
    ├── metadata.json
    ├── tfidf.joblib
    ├── logreg.joblib
    ├── model.onnx
    └── tokenizer.json
```

**Ubicación**: En el servidor de producción (`eraxiom@16.58.43.143`), esto ya existe en `~/intent_router/models/intent_router_v1/`.

### Variable de Entorno (Recomendado)

```python
import os
MODEL_DIR = os.getenv("INTENT_CLASSIFIER_DIR", "models/intent_router_v1")
adapter = IntentClassifierAdapter(classifier_dir=MODEL_DIR)
```

Permite cambiar path en deployment sin recompilar.

---

## Cambios Futuros (Post-Fase 1)

### Fase 2: Decision Engine Integration

El adapter de Fase 1 no toca el Decision Engine. Fase 2 agregará `DecisionEngineAdapter` para `@decision_engine` transitions.

### SC-006: Accuracy Baseline

Cuando dataset de 30 intents se genere (Acuerdos P1), se agregará test de accuracy. Esto es post-deployment en Fase 1.

---

## Troubleshooting

| Problema | Causa Probable | Solución |
|---|---|---|
| `FileNotFoundError: model not found` | Ruta incorrecta a modelo | Verificar `models/intent_router_v1/` existe |
| `AttributeError: 'NoneType' has no attribute 'predict'` | Modelo no cargó en `__init__` | Revisar logs de bootstrap; reintentar |
| `onnxruntime.capi.onnxruntime_pybind11_state.NotImplemented` | ONNX incompatible con sistema | Reinstalar onnxruntime; verificar Python 3.10+ |
| Latencia muy alta (>500ms) | Embedding (BGE-M3) es lento en CPU | Considerar GPU (no incluido en Fase 1) |

---

## Recursos

- **Spec completa**: `specs/001-intent-classifier-adapter/spec.md`
- **Contrato técnico**: `specs/001-intent-classifier-adapter/contracts/classifier-contract.md`
- **Plan de implementación**: `specs/001-intent-classifier-adapter/plan.md`
- **Acuerdos arquitectónicos**: `docs/CORTEX_ACUERDOS.md`
- **Constitución**: `.specify/memory/constitution.md`
