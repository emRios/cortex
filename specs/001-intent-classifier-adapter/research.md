# Research Phase: IntentClassifierAdapter

**Fecha**: 2026-05-06  
**Propósito**: Resolver los 5 unknowns identificados en Phase 0 del plan

---

## Unknown 1: RouterResult vs ClassificationResult

### Pregunta
ClassificationResult (legacy, src/intent_router/schemas.py) tiene 6 campos: intent, confidence, margin, abstained, top2_intent, top2_confidence. RouterResult (spec) requiere 5 campos: intent, transition, confidence, extracted, latency_ms.

¿Adaptar ClassificationResult a RouterResult o crear nuevo?

### Investigación
- **ClassificationResult**: Salida de `IntentClassifier.predict()`; incluye metadata de abstención y top-2 para análisis
- **RouterResult**: Contrato con GoldenBridge (Acuerdos Sección 3, línea 37-46); minimalista, 5 campos immutables
- **Ámbito diferente**: ClassificationResult es del pipe interno; RouterResult es del contrato externo

### Decisión
**Crear RouterResult nuevo** en `intent_classifier_adapter.py`; no reutilizar ClassificationResult.

El adapter convierte internamente: `ClassificationResult` → `RouterResult`

### Rationale
- Separa capas (pipe legacy vs. contrato GB)
- Evita acoplamiento (cambios en ClassificationResult no afectan contrato GB)
- Limpieza de interfaz (GB solo ve 5 campos, no 6)

---

## Unknown 2: IntentClassifier.classes_ Accessibility

### Pregunta
¿El adapter necesita acceso directo a `classifier.classes_` (sklearn LogReg)?

La spec menciona validación en boot pero no explícita qué validar del modelo.

### Investigación
- **Code**: `IntentClassifier.predict()` ya retorna `ClassificationResult` con intent como string (label, no índice)
- **Spec FR-013**: "validate classifier model availability at instantiation"
- **Spec FR-014**: "no runtime validation during classify_intent()"

Validar disponibilidad significa: ¿modelo cargó? ¿archivos existen? ¿tokenizer + session ok?

### Decisión
**No acceder a classes_ directamente**. Usar `classifier.predict(transcript)` → `ClassificationResult`; intent ya es string.

Validación en `__init__`: intentar cargar modelo; si falla, raise `FileNotFoundError`

### Rationale
- `classify_intent()` solo necesita intent label (string), que ClassificationResult ya proporciona
- Validación mínima (per Assumptions): confiar en IntentClassifier constructor
- Sin overhead adicional

---

## Unknown 3: Latency Measurement Granularity

### Pregunta
¿Medir latencia total de `classify_intent()` (entrada-salida) o solo inference?

Spec FR-004: "measure and populate `latency_ms` with actual classification time in milliseconds"

### Investigación
- **IntentClassifier.predict()**: pipeline = embedder + TF-IDF + LogReg + abstención
- **GoldenBridge consumer**: espera latency_ms para observabilidad
- **Constitution Principio II (Plano 3)**: cero DB queries, bajo overhead

Medir solo inference sería incompleto (no ve costo de embeddings).

### Decisión
**Medir tiempo total de `classify_intent()`** desde entrada a salida en milisegundos.

```python
start = time.monotonic()
result = classifier.predict(transcript)  # incluye embedding + TF-IDF + LogReg
elapsed_ms = (time.monotonic() - start) * 1000
return RouterResult(..., latency_ms=elapsed_ms)
```

### Rationale
- Usuario/GB ve tiempo real que tarda adaptar
- Incluye overhead de embeddings (parte del costo)
- Medible, observable, sin dependency (no necesita structlog en turno)

---

## Unknown 4: Logging Pattern

### Pregunta
¿Replicar structlog (ya en requirements.txt) o logging simple?

Spec NO define observabilidad. Constitution Principio II: cero DB queries en turno, pero no prohibe logging. ¿Agregar structlog overhead en turno?

### Investigación
- **requirements.txt**: `structlog >=23.0` ya presente
- **Resto de cortex**: DecisionEngine, cortex_runtime usan logs (per docs)
- **Constitution**: Cero DB queries (no menciona logging)
- **Best practice**: Logging en bootstrap (no en turno hot-path)

### Decisión
**Usar structlog para consistencia**, pero SOLO en `__init__` (bootstrap):
- Log model load success
- Log model validation
- Log any initialization errors

**Silencio en `classify_intent()`** (turno). No agregar overhead.

### Rationale
- Consistencia con cortex (structlog ya usado)
- Observabilidad en bootstrap (importante para debugging)
- Sin overhead en turno (hot-path limpio)

---

## Unknown 5: GoldenBridge main.py Changes

### Pregunta
¿Cuál es exactamente el cambio esperado en GB main.py?

Acuerdos Sección 11: "~10 líneas en main.py" pero sin detalles concretos.

### Investigación
- **Drop-in replacement**: IntentClassifierAdapter reemplaza IntentRouter
- **GB call**: `if self.intent_router: result = await self.intent_router.classify_intent(...)`
- **Change**: `self.intent_router = IntentRouter(...)` → `self.intent_router = IntentClassifierAdapter(...)`

### Decisión
**No es responsabilidad del adapter**. Documentar en quickstart.md:

```python
# ANTES (legacy)
from intent_router import IntentRouter
self.intent_router = IntentRouter(model_dir=MODEL_DIR)

# DESPUÉS (Fase 1)
from intent_classifier_adapter import IntentClassifierAdapter
self.intent_router = IntentClassifierAdapter(classifier_dir=MODEL_DIR)
```

Cambio: 1 línea import + 1 línea instantiation = 2 líneas (dentro del ~10 estimadas).

### Rationale
- Adapter no controla GB; es responsabilidad del integrador
- Documentar patrón en quickstart.md para claridad
- Mantener adapter desacoplado de GB

---

## Summary of Decisions

| Unknown | Decisión | Status |
|---|---|---|
| 1. RouterResult vs ClassificationResult | Crear RouterResult nuevo en adapter | ✅ Resolved |
| 2. classes_ accessibility | No acceder; usar predict() → ClassificationResult | ✅ Resolved |
| 3. Latency granularity | Medir tiempo total (embedding+TF-IDF+inference) | ✅ Resolved |
| 4. Logging pattern | structlog en `__init__`; silencio en turno | ✅ Resolved |
| 5. GB main.py changes | Documentar en quickstart; 2 líneas (import + instantiation) | ✅ Resolved |

**Todos los unknowns resueltos. Proceder a Phase 1 design.**
