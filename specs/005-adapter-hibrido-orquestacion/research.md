# Research: Adapter híbrido con orquestación opt-in

**Feature**: `005-adapter-hibrido-orquestacion`
**Fecha**: 2026-05-07
**Estado**: Sin incógnitas pendientes — todas las decisiones están codificadas en la spec o resueltas durante planning.

---

## Propósito

Documentar las decisiones de diseño tomadas y los trade-offs evaluados durante el planning de Spec 005. La spec ya incluye 5 decisiones explícitas (Decisión #1 a #5 referenciadas en FR-012, FR-016, FR-020, FR-025, FR-024) y 8 assumptions (A1–A8). Aquí registramos:

1. Verificación inline de assumptions A1, A2, A3 (sustanciadas con código actual).
2. Decisiones adicionales de implementación que **no** estaban codificadas en la spec.

---

## 1. Verificación de Assumptions

### A1 — `DecisionEngineAdapter` estable

**Decisión**: el adapter consume `resolve()` y `AdapterResult` tal como están definidos en `src/decision_engine/adapter.py` hoy.

**Verificación**: leído `src/decision_engine/adapter.py`. Confirmado:

- Firma `resolve()`: `(self, campaign_id, state, intent, intent_confidence, session_variables, session_id="")` — **idéntica** a FR-014.
- `AdapterResult` campos: `resolved: bool`, `decision: dict | None`, `fallback_reason: str | None`, `resolve_ms: float`, `hard_failure: bool` — consistente con FR-015 (lectura de `decision["next_state"]`, `decision["strategy_prompt"]`, `decision["variables"]`) y FR-016 (lectura de `fallback_reason`).
- Boundary: el engine maneja timeout (2s default) y excepciones internamente; nunca lanza al caller. `resolved=False` siempre incluye `fallback_reason`.

**Alternativas consideradas**: ninguna — el contrato del engine es producto de spec previa (45 tests pass per Acuerdos §12).

### A2 — `RAGRetriever` no existe aún

**Decisión**: reservar parámetro `rag` en el constructor con tipo string-forward `"RAGRetriever | None"`. No invocarlo en esta spec.

**Verificación**: revisada `ls src/rag/` — directorio existe pero la clase `RAGRetriever` no está definida (consistente con Acuerdos §12 — "Stub vacío").

**Implementación**: usar `TYPE_CHECKING` block para imports:

```python
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from decision_engine.adapter import DecisionEngineAdapter
    # RAGRetriever no existe; el tipo es string forward reference
```

Y la anotación literal en la firma:

```python
def __init__(
    self,
    ...
    decision_engine: "DecisionEngineAdapter | None" = None,
    rag: "RAGRetriever | None" = None,
):
```

**Alternativas consideradas**: usar `Any` para `rag` — rechazado: pierde la intención de tipo y dificulta el typing futuro. La string-forward reference es estándar de Python para tipos no resueltos en tiempo de import.

### A3 — `DEFAULT_THRESHOLD = 0.40`

**Decisión**: la nota de Decisión #1 en spec.md cita 0.4 como valor de referencia. Verificar antes de implementar.

**Verificación**: leído `src/intent_router/config.py:25`:

```python
DEFAULT_THRESHOLD: float = 0.40
DEFAULT_MARGIN: float = 0.20
```

**Resultado**: A3 confirmada. Sin necesidad de actualizar la spec.

---

## 2. Decisiones de implementación adicionales

### Decisión I-1: preservar `self.classifier` público (no renombrar a `self._classifier`)

**Contexto**: el prompt origen `prompts/PROMPT_APLICAR_HIBRIDO.md` muestra ejemplos de código que usan `self._classifier` (con underscore privado). La spec hereda esta nomenclatura en algunos pasajes textuales.

**Problema**: el código actual de `src/intent_classifier_adapter.py` v1.3.0 expone `self.classifier` **público**. Tests existentes (e.g., `test_us4_classify_intent_method_exists`, `test_us1_basic_classification_populates_intent_and_confidence`) y la mock fixture `patched_classifier` dependen del nombre público (vía `instance.predict.return_value`, donde `instance` se obtiene del classifier mock asignado a `self.classifier` por el constructor patched).

**Decisión**: **mantener `self.classifier` público**. NO renombrar.

**Justificación**:
- Constitution Principio I extendido en espíritu: tests de Specs 001–004 son contrato implícito; renombrar romperia ≈10 tests sin justificación funcional.
- La spec no requiere renombrado — FR-004 dice "guardar `decision_engine`, `rag` y `threshold` en atributos privados" pero **no** dice rename del classifier.
- Para los **nuevos** atributos sí se usa underscore (consistente con FR-004): `self._decision_engine`, `self._rag`, `self._threshold`.

**Alternativas consideradas**:
- Renombrar a `self._classifier` y actualizar todos los tests existentes — rechazado: cambio innecesario fuera del scope, viola Principio "Surgical Changes" (CLAUDE.md §3).
- Exponer ambos (`self.classifier` Y `self._classifier`) — rechazado: redundancia.

### Decisión I-2: `session_variables=None` → pasar `{}` al engine; no mutar el `None` del caller

**Contexto**: FR-020 prohíbe mutar `session_variables` recibido. FR-014 indica pasar `session_variables=session_variables or {}` al engine. El `or {}` produce un dict NUEVO local, no muta el `None` del caller.

**Decisión**: implementar literalmente con `session_variables or {}` en el call site del engine. La expresión devuelve `session_variables` si es truthy (dict no vacío) o `{}` (dict nuevo) si es `None` o `{}`.

**Sutileza**: si el caller pasa `{}` (vacío), el `or {}` retorna otro `{}` nuevo — semánticamente equivalente, pero crea allocation extra. Para hot path conviene optimizar a:

```python
sess_vars = session_variables if session_variables is not None else {}
```

**Recomendación final**: usar `session_variables if session_variables is not None else {}` por claridad y eficiencia. Documentar en comentario que el adapter no muta el dict del caller.

### Decisión I-3: Edge case "intent abstuvo con confianza alta"

**Contexto**: edge case en spec — "Si por algún motivo `confidence >= threshold` con `intent = None`, el engine **no** se invoca; el adapter retorna `RouterResult(intent=None, transition=None, ...)`."

**Decisión**: gate de FR-013 incluye explícitamente `classification.intent is not None`. Si el threshold check pasa pero intent es None (caso teórico no esperable del classifier actual), se evita invocar engine y se retorna `RouterResult` con `transition=None`.

**Justificación**: invocar engine con `intent=None` violaría su contrato (ver `src/decision_engine/adapter.py` línea 233: `intent: str` — sin `None`). Mejor cortocircuitar en el gate.

### Decisión I-4: orden de evaluación del gate de engine

**Contexto**: FR-013 lista 4 condiciones para invocar engine. Python las evalúa de izquierda a derecha con short-circuit.

**Decisión**: ordenar por costo creciente:

```python
should_invoke_engine = (
    self._decision_engine is not None     # O(1) — ref check
    and bool(campaign_id)                  # O(1) — string truthy
    and classification.intent is not None  # O(1) — None check
)
```

Nota: `classification.confidence >= self._threshold` ya fue verificado por FR-012 (early return arriba). No se repite en el gate.

### Decisión I-5: log INFO solo cuando `resolved=False`

**Contexto**: FR-027 enumera los casos donde NO se loguea. El único log INFO del path runtime es `engine_fallback`.

**Decisión**: una única invocación a `log.info(...)` dentro del bloque `if decision.resolved is False`. No añadir telemetría adicional (latencia detallada por etapa, count de invocaciones, etc.) — fuera de scope (Out of Scope §5).

---

## 3. Trade-offs evaluados

### T-1: ¿adapter "fat" vs adapter "thin" con orquestador externo?

Ya resuelto en Acuerdos §3 (versión 2026-05-07). Adapter "fat" gana porque:
- GoldenBridge integra con UN único hook (`classify_intent`).
- Encapsulación: GB no necesita conocer la existencia del Decision Engine ni del RAG.
- Cambios futuros (RAG, ML adicional) se aplican dentro del adapter sin tocar GB.

**Costo**: el adapter crece en complejidad (de ~290 LOC a ~400 LOC estimadas).

### T-2: ¿async unificado vs mezcla async/sync?

`classify_intent()` ya es async (Spec 001). `decision_engine.resolve()` también es async. La extensión es natural: añadir un `await` dentro del async existente, sin cambios de modelo de concurrencia.

**Costo**: el path sin engine inyectado es ahora marginalmente más async (no había `await` antes; ahora tampoco lo hay en esa rama, así que costo cero).

### T-3: ¿inyección por constructor vs setter posterior?

Inyección por constructor:
- ✅ Fail-fast: si la inyección es mala, el adapter no construye.
- ✅ Inmutabilidad: `self._decision_engine` no cambia tras construcción.
- ✅ Tests deterministas: mock se inyecta una vez al construir.

Setter posterior (e.g., `adapter.set_engine(engine)`):
- ❌ Estado mutable mid-life.
- ❌ Race conditions teóricas si GB lo cambia en runtime.
- ❌ Dificulta razonar sobre el comportamiento.

**Decisión**: inyección por constructor (ya codificada en spec FR-001).

---

## 4. Out of Scope explícito (recordatorio)

Estas decisiones **NO** se toman aquí; quedan para spec 006 o iteraciones futuras:

1. Cambios en `intent_router.py` legacy de GoldenBridge (línea 2545 de `websocket_server.py`).
2. Reconciliación de docs canónicos (CORTEX_ACUERDOS, PROMPT_INTEGRACION_GB, RUNTIME_TURN_PATH_BOUNDARY, CORTEX_SPEC, PLAN_INTEGRACION_GB_COLD_START) → spec 006.
3. Instanciación de `DecisionEngineAdapter` en `main.py` de GB → requiere reglas D1 cargadas; iteración futura.
4. Implementación de `RAGRetriever` → solo se reserva el slot.
5. Telemetría agregada (Prometheus, OpenTelemetry, latency-by-stage).

---

## 5. Conclusión

Cero `NEEDS CLARIFICATION` pendientes. Las decisiones implícitas (I-1 a I-5) están documentadas y serán implementadas tal cual durante Phase 2 (`/speckit-tasks` + `/speckit-implement`). El plan está listo para generación de tareas.
