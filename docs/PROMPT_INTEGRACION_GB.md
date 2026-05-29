# PROMPT: IntentClassifierAdapter "fat" — Integración Cortex ↔ GoldenBridge

> **Versión 3.0** (2026-05-07) — Reemplaza completamente las versiones v1 y v2.
>
> **Cambio respecto a v2:** se abandona el modelo "thin adapter + dos hooks separados en GB". El nuevo diseño es un **adapter "fat"** que orquesta internamente clasificador + Decision Engine (+ RAG futuro) por inyección de dependencias. GoldenBridge se toca **solo una vez**: instanciación en `main.py` + 3 args nuevos en el call site existente de `classify_intent()`. **No hay branch `if target_state == "@decision_engine"` en GB.**
>
> **Fuente de verdad:** `docs/CORTEX_ACUERDOS.md` §3 y §11. Si este prompt contradice CORTEX_ACUERDOS, prevalecen los Acuerdos.

## INSTRUCCIONES
Refactorizar `IntentClassifierAdapter` (actualmente thin, v1.3.0 en `src/intent_classifier_adapter.py`) a un adapter "fat" que:

1. Reciba `classifier`, `decision_engine` opcional y `rag` opcional en el constructor (por **inyección de dependencias**, no por carga interna de bundles).
2. Oriente su comportamiento según qué dependencias tenga inyectadas — **sin parsear strings de transitions en runtime**.
3. Mantenga el contrato `RouterResult` (5 campos) inmutable.
4. Acepte 3 params nuevos opcionales en `classify_intent()`: `session_id`, `session_variables`, `campaign_id`.

No generes todo de golpe. Preguntame módulo por módulo.

---

## 1. QUIÉN SOY
Emerson Ríos. Senior developer, +15 años banca guatemalteca. C#/.NET fuerte, Python reciente.
- Pregunta ≠ implementación
- No expliques dominio bancario
- Sé directo con trade-offs
- Analogías .NET cuando ayuden

---

## 2. QUÉ EXISTE HOY (NO tocar salvo cuando se indique)

### Intent Router (`src/intent_router/`)
Clasificador standalone. `IntentClassifier.predict(text)` retorna `ClassificationResult(intent, confidence, margin, abstained, top2_intent, top2_confidence)`. Opera 100% en memoria.

### IntentRouter LLM legacy (en GoldenBridge)
Clase actual de GB que llama a un LLM para clasificar intents. Coexiste durante la transición. **Debe modificarse para absorber 3 params nuevos opcionales** (`session_id`, `session_variables`, `campaign_id`) con defaults — así GB puede pasar siempre los 3 args sin romper la ruta legacy.

### DecisionEngineAdapter (`src/decision_engine/adapter.py`)
Completo y testeado. `resolve(campaign_id, state, intent, intent_confidence, session_variables, session_id)` retorna `AdapterResult(resolved, decision, fallback_reason, resolve_ms, hard_failure)`. **Ahora se invoca desde el `IntentClassifierAdapter`**, no desde GB.

### Contrato de GoldenBridge

**RouterResult — NO modificable, 5 campos:**
```python
@dataclass
class RouterResult:
    intent: Optional[str] = None
    transition: Optional[str] = None
    confidence: float = 0.0
    extracted: Optional[Dict[str, Any]] = None
    latency_ms: float = 0.0
```

**classify_intent — firma extendida con 3 params nuevos opcionales:**
```python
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
    # NUEVOS — opcionales, default vacío
    session_id: str = "",
    session_variables: Optional[Dict[str, Any]] = None,
    campaign_id: str = "",
) -> RouterResult
```

**Reglas de consumo en `websocket_server.py`:**
- Si `confidence < intent_threshold` (default 0.7) → GB descarta y sigue flujo LLM normal.
- Si transcript vacío → adapter retorna `RouterResult()` vacío.
- `extracted` se copia a `session.variables` → disponible como `{{var}}` en YAML.
- Adapter truthy: `if self.intent_router:`.
- `extract_fields` presente → adapter retorna `extracted=None` (señal para LLM extractor).
- Cuando el adapter resolvió vía Decision Engine, `transition` ya es el **estado destino real** (no `"@decision_engine"`).

---

## 3. LO QUE DEBE IMPLEMENTARSE

### IntentClassifierAdapter — versión "fat"

**Ubicación:** `src/intent_classifier_adapter.py` (raíz de `src/`).

**Responsabilidad:** orquestar internamente clasificador + Decision Engine (+ RAG) según qué dependencias estén inyectadas. GB solo conoce el contrato `RouterResult`.

### Constructor

```python
class IntentClassifierAdapter:
    def __init__(
        self,
        classifier: IntentClassifier,
        decision_engine: Optional[DecisionEngineAdapter] = None,
        rag: Optional[RAGRetriever] = None,
    ):
        self._classifier = classifier
        self._decision_engine = decision_engine
        self._rag = rag
```

- **Clasificador es obligatorio.** Decision Engine y RAG son opt-in por inyección.
- El adapter decide qué tecnología usar según las dependencias inyectadas; **no parsea strings de transitions en runtime**.
- Adapter truthy: `def __bool__(self): return True`.

### classify_intent — lógica interna

```python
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
) -> RouterResult:
    if not transcript:
        return RouterResult()

    start = time.monotonic()

    # 1. Clasifica siempre
    classification = self._classifier.predict(transcript)

    # 2. Si hay Decision Engine inyectado y campaign_id, intenta resolver
    if self._decision_engine and campaign_id:
        decision = await self._decision_engine.resolve(
            campaign_id=campaign_id,
            state=current_state,
            intent=classification.intent,
            intent_confidence=classification.confidence,
            session_variables=session_variables or {},
            session_id=session_id,
        )
        if decision.resolved:
            return self._pack_with_decision(classification, decision, start)

    # 3. Si hay RAG inyectado (futuro)
    if self._rag:
        ...  # extender en Fase 3

    # 4. Clasificación pura: transition fija desde el YAML
    return RouterResult(
        intent=classification.intent,
        transition=transitions.get(classification.intent) if classification.intent else None,
        confidence=classification.confidence,
        extracted=None,
        latency_ms=(time.monotonic() - start) * 1000.0,
    )
```

### Empaquetado cuando engine resolvió

```python
def _pack_with_decision(self, classification, decision, start) -> RouterResult:
    return RouterResult(
        intent=classification.intent,
        transition=decision.decision["next_state"],
        confidence=classification.confidence,
        extracted={
            "strategy_prompt": decision.decision.get("strategy_prompt", ""),
            **decision.decision.get("variables", {}),
        },
        latency_ms=(time.monotonic() - start) * 1000.0,
    )
```

GB recibe `transition` con el estado destino real y `extracted` con `strategy_prompt` + variables. Todo viaja por el contrato existente. El estado destino del YAML consume `{{strategy_prompt}}` directamente en su `system_prompt_modifier`.

### Lo que el adapter SÍ hace — y dónde vive cada cosa

| Funcionalidad | ¿Vive en el adapter? | Notas |
|---|---|---|
| Clasificación de intent | ✅ Sí | Siempre. |
| Invocación del Decision Engine | ✅ Sí | Solo si `decision_engine` está inyectado y hay `campaign_id`. |
| Empaquetado de `strategy_prompt` y `variables` en `extracted` | ✅ Sí | Cuando el engine resuelve. |
| RAG (futuro) | ✅ Sí | Solo si `rag` está inyectado. |
| Fallback al LLM por `confidence < 0.7` | ❌ No | GB aplica el threshold después. |
| Branch `if target_state == "@decision_engine"` | ❌ No existe | El adapter actúa por inyección de dependencias, no por parseo de strings. |
| Extracción de campos (`extract_fields`) | ❌ No | LLM extractor en GB. Adapter retorna `extracted=None`. |
| Mapping `(state, router_intent) → engine_intent` | ❌ No (vive en `DecisionEngineAdapter`) | El IntentClassifierAdapter no necesita conocer mappings; el engine ya los carga del snapshot. |

---

## 4. CAMBIOS EN GOLDENBRIDGE — solo dos sitios

### `main.py` — instanciación

```python
from intent_classifier_adapter import IntentClassifierAdapter

# Fase 1 (solo clasificador):
intent_router_instance = IntentClassifierAdapter(classifier=classifier)

# Fase 2 (clasificador + decision engine):
intent_router_instance = IntentClassifierAdapter(
    classifier=classifier,
    decision_engine=decision_engine_adapter,
)

# Fase 3 (clasificador + decision engine + rag):
intent_router_instance = IntentClassifierAdapter(
    classifier=classifier,
    decision_engine=decision_engine_adapter,
    rag=rag_retriever,
)
```

### `websocket_server.py` línea ~2545 — agregar 3 args

```python
result = await self.intent_router.classify_intent(
    transcript=transcript,
    current_state=sm.get_current_state_name(),
    transitions=transitions,
    state_objective=state_objective,
    agent_last_message=agent_last_message,
    system_prompt_modifier=system_prompt_modifier,
    extract_fields=extract_fields,
    intent_descriptions=intent_descriptions,
    # NUEVOS — siempre se pasan; el adapter decide si los usa
    session_id=session.session_id,
    session_variables=session.variables,
    campaign_id=session.campaign_id,
)
```

**No se agrega ningún branch `@decision_engine`.** No hay `_apply_decision()` separado. Toda la orquestación vive dentro del adapter.

### `IntentRouter` legacy de GB

Modificar la firma de `classify_intent()` para absorber los 3 params nuevos con defaults. El cuerpo del legacy los ignora — solo evita `TypeError` cuando GB siempre los pasa.

---

## 5. MODOS DE OPERACIÓN

Ya no son shadow / hybrid / sole basados en Decision Engine. Son simplemente **qué dependencias se inyectan al adapter**:

1. **Solo clasificador** (Fase 1): `IntentClassifierAdapter(classifier=...)`. GB sigue usando LLM como fallback.
2. **Clasificador + Decision Engine** (Fase 2): adapter resuelve internamente cuando el engine puede; cae a `transitions.get(intent)` cuando no.
3. **Clasificador + Decision Engine + RAG** (Fase 3): RAG complementa al engine para casos sin regla.

> La opción A/B de `session_provider` discutida en versiones previas queda **descartada**. La inyección de contexto de sesión se hace por args explícitos en `classify_intent()`, no por un proveedor inyectado.

Shadow mode sigue siendo **operacional** (config / main.py / deployment), no parte del adapter.

---

## 6. TESTS

### Unit tests
- Constructor con solo `classifier` → comportamiento Fase 1.
- Constructor con `classifier + decision_engine` → cuando engine resuelve, `transition` es next_state real y `extracted` trae `strategy_prompt`; cuando no resuelve, transition viene de `transitions[intent]`.
- Sin `campaign_id` → no se invoca al engine aunque esté inyectado.
- `extract_fields` presente → `extracted=None` (señal para LLM extractor).
- Transcript vacío → `RouterResult()` vacío.
- Adapter truthy.
- `transitions` no se muta.

### Lo que NO se testea aquí
- Carga de bundles/ONNX — el clasificador llega ya construido (responsabilidad del bootstrap externo).
- `_apply_decision` en GB — no existe en este diseño.
- Branch `@decision_engine` en GB — no existe.

---

## 7. RESTRICCIONES

1. **NO modificar** `src/intent_router/` ni `src/decision_engine/adapter.py`.
2. **NO incluir lógica de carga de bundles** dentro del adapter — el clasificador llega construido por inyección.
3. **NO parsear el contenido de `transitions`** en runtime — el adapter actúa por inyección de dependencias.
4. **NO hacer queries a PostgreSQL** dentro de `classify_intent()` (RUNTIME_TURN_PATH_BOUNDARY.md).
5. **NO agregar ningún branch nuevo en `websocket_server.py`** además de los 3 args en el call site existente.
6. **`RouterResult` es el contrato de salida** — no se extiende, no se modifica (Acuerdos §3).
7. **Adapter truthy** (`__bool__` retorna True).

---

## 8. ARCHIVOS DE REFERENCIA

**Fuentes de verdad (orden de precedencia):**
1. `docs/CORTEX_ACUERDOS.md` — §3 (Punto único de integración) y §11 (Fases). Prevalece sobre cualquier otro doc (§18).
2. `.specify/memory/constitution.md` — principios I, II, IV, X aplicables.
3. `docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md` — contrato del DecisionEngineAdapter (su caller ahora es este adapter).
4. `docs/RUNTIME_TURN_PATH_BOUNDARY.md` — invariantes del turno (cero queries DB).

**Código a leer:**
- `src/intent_router/classifier.py` — `IntentClassifier.predict()`, `ClassificationResult`.
- `src/decision_engine/adapter.py` — `DecisionEngineAdapter.resolve()`, `AdapterResult`.
- `src/intent_classifier_adapter.py` — versión thin v1.3.0 actual (a refactorizar).

---

## CHANGELOG

- **v3.0** (2026-05-07) — Reescrito al diseño "fat": orquestación por inyección de dependencias dentro del adapter, GB se toca solo en `main.py` + 3 args en línea 2545. Eliminado el branch `@decision_engine` en `websocket_server.py`. Eliminada la opción A/B de session_provider.
- **v2.0** (2026-05-06) — Adapter thin (solo clasifica); Decision Engine se invocaba desde un hook separado en `websocket_server.py`. **Obsoleto** — superado por v3.
- **v1** — Versión exploratoria. Obsoleta.
