# PROMPT: IntentClassifierAdapter — Integración Cortex ↔ GoldenBridge

> **Versión 2.0** (2026-05-06) — Alineado con `docs/CORTEX_ACUERDOS.md` (sec. 3 + sec. 11).
>
> **Cambios respecto a v1:**
> - El adapter es un drop-in **simple**: solo clasifica y retorna `RouterResult`.
> - Eliminados `legacy_router`, `decision_adapter` y `shadow_mode` como parámetros internos del adapter.
> - El `DecisionEngineAdapter` se invoca **fuera** del adapter, en `websocket_server.py` (per Acuerdos sec. 3 línea 70: *"El IntentClassifierAdapter NO vive en classify_intent() para el Decision Engine"*).
> - "Shadow mode / hybrid" es operacional (configuración / main.py / deployment), no parte del adapter.
> - Esta v2 sigue el código de ejemplo de Acuerdos sec. 11 líneas 325-329 (Fase 1) y 337-340 (Fase 2).
>
> **Ámbito de este documento:** Fase 1 (solo Intent Router clasificador). Decision Engine es Fase 2; ver sec. 9.

## INSTRUCCIONES
Implementa un `IntentClassifierAdapter` que reemplaza al `IntentRouter` LLM actual de GoldenBridge para Fase 1. Es un drop-in replacement: misma firma `classify_intent()`, mismo `RouterResult`. GoldenBridge no sabe que algo cambió.

**Alcance:** solo clasificación. El adapter envuelve el `IntentClassifier` (sklearn + BGE-M3) y devuelve `RouterResult`. NO incluye Decision Engine ni fallback al LLM legacy.

No generes todo de golpe. Preguntame módulo por módulo.

---

## 1. QUIÉN SOY
Emerson Ríos. Senior developer, +15 años banca guatemalteca. C#/.NET fuerte, Python reciente.
- Pregunta ≠ implementación
- No expliques dominio bancario
- Sé directo con trade-offs
- Analogías .NET cuando ayuden

---

## 2. QUÉ EXISTE HOY (NO tocar)

### Intent Router (`src/intent_router/`)
Clasificador standalone. `IntentClassifier.predict(text)` retorna `ClassificationResult(intent, confidence, margin, abstained, top2_intent, top2_confidence)`. Opera 100% en memoria.

> **Nota:** el modelo entrenado actual tiene 7 intents (`ya_pague`, `promesa_pago`, `no_puedo_pagar`, `solicita_descuento`, `quiere_hablar_supervisor`, `saludo`, `unknown`). Per Acuerdos sec. 15 está pendiente reentrenar con 30 intents consolidados (`docs/PROMPT_DATASET_30_INTENTS.md`). Ese reentreno NO bloquea esta feature: el adapter es agnóstico al número de intents.

### IntentRouter LLM (en GoldenBridge)
Clase actual de GB que llama a un LLM (Gotenks/GPT) para clasificar intents. **Sigue existiendo** durante Fase 1 — el `IntentClassifierAdapter` lo reemplaza por configuración en `main.py`. La clase legacy puede quedar en el código o eliminarse según política del integrador GB; no es responsabilidad del adapter.

### DecisionEngineAdapter (`src/decision_engine/adapter.py`)
Adapter del Decision Engine, completo y testeado. Su método `resolve(campaign_id, state, intent, intent_confidence, session_variables, session_id)` retorna `AdapterResult(resolved, decision, fallback_reason, resolve_ms, hard_failure)`.

**NO se invoca dentro del `IntentClassifierAdapter`.** Per Acuerdos sec. 3 (líneas 70 y 115), las dos integraciones con GB son **hooks separados**:
- **Integración 1** = `classify_intent()` (este adapter; solo clasifica)
- **Integración 2** = `decision_adapter.resolve()` (en `websocket_server.py` cuando el YAML declara `@decision_engine`; ver sec. 9)

### Contrato de GoldenBridge (NO modificable)

**RouterResult:**
```python
@dataclass
class RouterResult:
    intent: Optional[str] = None
    transition: Optional[str] = None
    confidence: float = 0.0
    extracted: Optional[Dict[str, Any]] = None
    latency_ms: float = 0.0
```

**classify_intent — firma exacta:**
```python
async def classify_intent(
    self,
    transcript: str,
    current_state: str,
    transitions: Dict[str, str],          # {intent_name: target_state}
    state_objective: str = "",
    agent_last_message: str = "",
    system_prompt_modifier: str = "",
    extract_fields: Optional[List[Dict[str, Any]]] = None,
    intent_descriptions: Optional[Dict[str, str]] = None,
) -> RouterResult
```

**Reglas de consumo en `websocket_server.py`:**
- Si `confidence < intent_threshold` (default 0.7 por campaña) → GB descarta el intent y sigue flujo normal (típicamente delegando al LLM como fallback)
- Si transcript vacío o < 5 palabras con intent=None → GB aborta turno
- `extracted` se copia a `session.variables` → disponible como `{{var}}` en YAML
- Si `transition` existe → GB transiciona
- El adapter debe ser truthy: `if self.intent_router:` cambia el flujo de GB
- `extract_fields` presente → el clasificador no extrae; GB sabe que necesita LLM extractor (el adapter retorna `extracted=None` como señal)

**Instanciación actual en `main.py`:**
```python
intent_router_instance = IntentRouter(
    api_key=gotenks_api_key,
    model=router_model,
    base_url=gotenks_url,
    temperature=router_config.get("temperature", 0.0),
    max_tokens=router_config.get("max_tokens", 150),
)
```

---

## 3. LO QUE DEBE IMPLEMENTARSE

### IntentClassifierAdapter — versión simple (Acuerdos sec. 11 Fase 1)

**Ubicación:** `src/intent_classifier_adapter.py` (raíz de `src/`, no dentro de un submódulo — es el punto de contacto con GB).

**Responsabilidad:** envolver el `IntentClassifier` y exponer `classify_intent()` con el contrato de GoldenBridge. **Solo clasifica. No orquesta otros componentes.**

### Constructor

```python
class IntentClassifierAdapter:
    def __init__(
        self,
        bundle_dir: str | Path | None = None,  # tfidf+logreg+metadata. Opcional: puede venir de CORTEX_BUNDLE_DIR.
        onnx_dir: str | Path | None = None,    # BGE-M3 ONNX + tokenizer. Opcional: puede venir de CORTEX_ONNX_DIR.
        threshold: float = DEFAULT_THRESHOLD,  # threshold INTERNO de abstención del classifier
        margin: float = DEFAULT_MARGIN,         # margin INTERNO de abstención del classifier
    ):
        # Resolución de rutas (precedencia: param > variable de entorno > fallback/error):
        #   bundle_dir: param > CORTEX_BUNDLE_DIR > MissingBundleConfigurationError
        #   onnx_dir:   param > MODEL_DIR (que incorpora CORTEX_ONNX_DIR) > /opt/models/bge-m3-onnx
        # Validaciones de integridad: versión bundle, coherencia clases, dimensión embedding.
        # Raises FileNotFoundError si faltan archivos (constructor → ONNX, .load → bundle)
        # Raises RuntimeError si ONNX session no inicia
        # Raises MissingBundleConfigurationError si bundle_dir no está configurado por ningún medio
```

**Aclaraciones importantes:**
- `threshold` y `margin` son parámetros **internos del classifier** para abstención. **NO son** el threshold de GoldenBridge (default 0.7), que GB aplica DESPUÉS sobre `RouterResult.confidence`.
- El adapter debe ser truthy: `def __bool__(self): return True`.
- Si `__init__()` retorna exitosamente, el classifier está **garantizado cargado por construcción**. Ese estado es invariante para `classify_intent()` (ver FR-014).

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
) -> RouterResult:
    # 1. Validación mínima — única regla en spec (FR-003)
    if not transcript or not transcript.strip():
        return RouterResult()

    # 2. Medir tiempo total (incluye embedding + TF-IDF + inference)
    start = time.monotonic()

    # 3. Predecir con el classifier
    classification = self.classifier.predict(transcript)

    # 4. Mapear a RouterResult
    elapsed_ms = (time.monotonic() - start) * 1000
    return RouterResult(
        intent=classification.intent,
        transition=None,                # reservado, siempre None en Fase 1
        confidence=classification.confidence,
        extracted=None,                 # adapter no extrae; LLM responsable
        latency_ms=elapsed_ms,
    )
```

**Eso es todo el adapter.** Sin shadow_mode interno, sin `decision_adapter`, sin `legacy_router`, sin manejo de fallback al LLM. Una sola responsabilidad: clasificar.

### Lo que el adapter NO hace, y dónde vive cada cosa

| Funcionalidad | ¿Vive en el adapter? | Vive realmente en |
|---|---|---|
| Decision Engine (`resolve`, mapping, policies, snapshots) | ❌ No | `websocket_server.py` cuando detecta `@decision_engine` (Integración 2; ver sec. 9). Llama a `decision_adapter.resolve()` directamente. |
| Fallback al LLM cuando classifier abstiene o confianza baja | ❌ No | GoldenBridge. El adapter retorna `RouterResult` con `confidence=score_real` (incluso bajo o `intent=None` si abstained). GB aplica su threshold (default 0.7) y desencadena flujo LLM si corresponde. |
| Shadow mode / hybrid (clasificador + LLM en paralelo para análisis) | ❌ No | **Operacional, no implementación.** Se logra a nivel de configuración / main.py / deployment (ver sec. 5). |
| Extracción de campos (`extract_fields`) | ❌ No | LLM extractor en GoldenBridge. El adapter retorna `extracted=None` cuando `extract_fields` está presente (FR-008): es la señal para GB. |
| Mapping `(state, router_intent) → engine_intent` | ❌ No | `DecisionEngineAdapter` (Fase 2). El IntentClassifierAdapter no necesita conocer mappings. |
| Validación de runtime (`ready_for_traffic`, modelos) | ❌ No (en turno) | En `__init__` del adapter (FR-013) y en activación de campañas (`cortex_runtime`). En el turno, **cero validación** (FR-014). |

---

## 4. CAMBIOS EN GOLDENBRIDGE

### `main.py` (~10 líneas)

```python
# ANTES:
intent_router_instance = IntentRouter(
    api_key=gotenks_api_key,
    model=router_model,
    base_url=gotenks_url,
    temperature=router_config.get("temperature", 0.0),
    max_tokens=router_config.get("max_tokens", 150),
)

# DESPUÉS (Fase 1) — opción A: rutas desde variables de entorno (recomendado para producción):
from intent_classifier_adapter import IntentClassifierAdapter

# Con CORTEX_BUNDLE_DIR y opcionalmente CORTEX_ONNX_DIR definidas en el entorno:
intent_router_instance = IntentClassifierAdapter()

# DESPUÉS (Fase 1) — opción B: rutas explícitas en código (tests, scripts puntuales):
intent_router_instance = IntentClassifierAdapter(
    bundle_dir=config["intent_classifier"]["bundle_path"],
    # onnx_dir omitido → usa CORTEX_ONNX_DIR del entorno o /opt/models/bge-m3-onnx como fallback.
)
```

Eso es todo. Una línea de `import` + reemplazo de la instanciación.

La clase `IntentRouter` legacy puede:
- Mantenerse en el código como fallback configurable (decisión del integrador GB).
- Eliminarse cuando se confirme estabilidad del classifier.

**Esa decisión NO es del adapter.** Para shadow mode, ver sec. 5.

### `config/default.yaml` (~3 líneas)

```yaml
# Opción A (recomendada): rutas por variables de entorno, sin hardcode en config.yaml.
# Definir CORTEX_BUNDLE_DIR y opcionalmente CORTEX_ONNX_DIR en el entorno de despliegue.
intent_classifier:
  enabled: true
```

### `websocket_server.py` (0 líneas)

**Sin cambios para Fase 1.** El adapter expone `classify_intent()` con la misma firma que el `IntentRouter` legacy.

**En Fase 2** (Decision Engine), `websocket_server.py` SÍ se modificará agregando el branch `if target_state == "@decision_engine"` que llama a `decision_adapter.resolve()`. Eso NO es parte de este prompt; ver sec. 9.

---

## 5. SHADOW MODE Y MODOS DE OPERACIÓN — operacional, NO interno al adapter

Acuerdos sec. 11 línea 331 menciona: *"el clasificador opera en shadow mode o hybrid"* durante Fase 1. **Eso es una característica operacional de despliegue**, no de implementación dentro del adapter.

### Cómo se logra shadow mode (3 enfoques fuera del scope del adapter)

1. **Por configuración (recomendado, simple):** GB lee `config.yaml`. Según un flag (`use_classifier: true|false`), instancia `IntentClassifierAdapter` o el `IntentRouter` LLM legacy. No hay paralelismo; se decide al boot. Útil para canary.

2. **Por orquestación en `main.py` (shadow real con paralelo):** GB instancia ambos. Un wrapper externo (no el adapter) los llama en paralelo, usa el LLM como autoritativo y loguea el classifier para análisis comparativo. **Ese wrapper NO es el `IntentClassifierAdapter`** — es un componente aparte que vive en GB o en código de despliegue.

3. **Por deployment (canary externo):** algunos clientes/llamadas usan el adapter (canary); otros usan el LLM. Se compara métricas en producción.

### Por qué el adapter NO implementa shadow mode internamente

- Acuerdos sec. 11 muestra el adapter de Fase 1 sin shadow mode interno (líneas 325-329).
- Mantener el adapter simple respeta la regla "una sola responsabilidad".
- Shadow mode interno requeriría que el adapter dependa del `IntentRouter` LLM legacy. Esa dependencia es invasiva y acopla dos vidas que deberían poder evolucionar por separado.
- Si en el futuro se decide que el shadow mode debe vivir en el adapter, será una nueva spec/feature, no parte de Fase 1.

---

## 6. TESTS

### Unit tests (sin ONNX real, sin DB, sin GoldenBridge)

```python
# tests/test_intent_classifier_adapter.py

# Fixture: mock_classifier — instancia con MagicMock(IntentClassifier)
#                            que retorna ClassificationResult configurable

# === Contrato ===
def test_signature_matches_acuerdos_sec3()
def test_router_result_immutable_5_fields()
def test_router_result_field_types()
def test_adapter_is_truthy()
def test_classify_intent_is_async()

# === Comportamiento funcional ===
def test_empty_transcript_returns_empty_result()         # FR-003
def test_whitespace_only_transcript_returns_empty()      # FR-003
def test_basic_classification_populates_router_result()  # FR-005, FR-006, FR-007
def test_latency_ms_measured()                           # FR-004
def test_confidence_in_closed_range_0_to_1()             # FR-006
def test_extract_fields_returns_extracted_none()         # FR-008
def test_transitions_dict_not_mutated()                  # FR-009
def test_adapter_does_not_apply_gb_threshold()           # GB aplica 0.7, no el adapter

# === Excepciones de carga del modelo ===
def test_init_raises_file_not_found_when_model_files_missing()  # FR-013
def test_init_raises_runtime_error_when_onnx_session_fails()    # FR-013
def test_classify_intent_does_not_validate_model_at_runtime()   # FR-014

# === Edge cases ===
def test_non_ascii_transcript_passes_through()
def test_low_confidence_returned_as_is()    # GB aplica threshold después
def test_unknown_intent_returned_as_is()    # GB decide qué hacer
def test_classifier_abstained_returned_as_is()  # GB ve confidence baja → fallback LLM
```

### Lo que NO se testea aquí (porque no vive en el adapter)

- `test_shadow_mode_*` — shadow mode no está en el adapter (ver sec. 5)
- `test_decision_adapter_*` — Decision Engine es Fase 2 (ver sec. 9)
- `test_legacy_router_fallback_*` — el fallback al LLM lo decide GB, no el adapter
- `test_full_flow_classify_then_resolve_*` — eso es integration test de Fase 2

---

## 7. RESTRICCIONES

1. **NO modificar** `src/intent_router/` — el clasificador no sabe que existe un adapter.
2. **NO modificar** `src/decision_engine/adapter.py` — ya está completo y testeado, **y no se invoca desde el `IntentClassifierAdapter`**.
3. **NO modificar** `websocket_server.py` para Fase 1 — el adapter se adapta a GB, no al revés.
4. **NO incluir lógica de Decision Engine** dentro del adapter (Acuerdos sec. 3 línea 70).
5. **NO incluir LLM legacy fallback** dentro del adapter — GB maneja el threshold y decide qué hacer cuando confidence es baja.
6. **NO hacer queries a PostgreSQL** dentro de `classify_intent()` (Constitución Principio II, Plano 3).
7. **NO incluir shadow_mode dentro del adapter** — es operacional (config/main.py/deployment), ver sec. 5.
8. **NO validar disponibilidad del modelo en `classify_intent()`** (FR-014). La validación va en `__init__` (FR-013).
9. **`RouterResult` es el contrato de salida** — no se extiende, no se modifica (Acuerdos sec. 3).
10. **Adapter truthy** (`__bool__` retorna True; FR-010).
11. **Excepciones en `__init__`:** `FileNotFoundError` o `RuntimeError` si modelo no carga (FR-013). En `classify_intent()`, asumir que classifier está cargado (estado garantizado por construcción).

---

## 8. ARCHIVOS DE REFERENCIA (para Fase 1)

**Fuentes de verdad (en orden de precedencia):**
1. `docs/CORTEX_ACUERDOS.md` — sec. 3 (Integración 1) y sec. 11 (Fase 1). Prevalece sobre cualquier otro doc (sec. 18).
2. `.specify/memory/constitution.md` — principios I, II, IV, X aplicables.
3. `specs/001-intent-classifier-adapter/spec.md` — requirements aprobados.
4. `specs/001-intent-classifier-adapter/plan.md` — plan técnico.
5. `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` — contrato detallado.
6. `specs/001-intent-classifier-adapter/quickstart.md` — guía de integración GB.

**Código a leer:**
- `src/intent_router/classifier.py` — contrato de `IntentClassifier.predict()`, `ClassificationResult`.
- `src/intent_router/schemas.py` — `ClassificationResult` dataclass.

**Para invariantes/contexto:**
- `docs/RUNTIME_TURN_PATH_BOUNDARY.md` — invariantes del turno (cero queries DB).
- `docs/GB_CONTRACT.md` — contrato operativo de GoldenBridge.

**NO leer (para Fase 1):**
- `src/decision_engine/adapter.py` — eso es Fase 2; en Fase 1 el adapter no lo invoca. Si lo lees, vas a sentir tentación de meterlo dentro y eso viola Acuerdos.

---

## 9. DECISION ENGINE INTEGRATION (Fase 2 — fuera de scope de este prompt)

Para referencia: en Fase 2, GoldenBridge agregará en `websocket_server.py` (per Acuerdos sec. 11 Fase 2):

```python
if target_state == "@decision_engine" and hasattr(self, "decision_adapter"):
    result = await self.decision_adapter.resolve(
        campaign_id=session.campaign_id,
        state=sm.get_current_state_name(),
        intent=detected_intent,
        intent_confidence=confidence,
        session_variables=session.variables,
        session_id=session.session_id,
    )
    if result.resolved:
        await _apply_decision(result.decision, websocket, session)
        return
    # fallback: continúa flujo LLM normal sin cambios
```

**Esa lógica vive en GoldenBridge**, no dentro del `IntentClassifierAdapter`. Per Acuerdos sec. 3 línea 115: *"La integración 2 no vive dentro de classify_intent()."*

El `decision_adapter.resolve()` retorna `AdapterResult(resolved, decision, fallback_reason, resolve_ms, hard_failure)`. Los `fallback_reason` posibles (`unmapped_router_intent`, `llm_extractor_required`, `llm_decision_required`, `terminal_state`, `state_disabled`, `runtime_not_ready_for_traffic`, `no_active_runtime`, `timeout`) los maneja GB en su `_apply_decision` o en el flujo LLM de fallback. **Ninguno de esos `fallback_reason` aparece dentro del `IntentClassifierAdapter`.**

Cuando se implemente Fase 2, será una spec/feature aparte (`002-decision-engine-integration` o similar), con su propio `/speckit-specify`.

---

## CHANGELOG

- **v2.0** (2026-05-06) — Alineado con Acuerdos. Eliminados `legacy_router`, `decision_adapter`, `shadow_mode` como parámetros internos. Adapter simplificado a single-responsibility.
- **v1** (anterior) — Versión exploratoria que mezclaba Integración 1 + Integración 2 dentro del adapter. Desalineada con Acuerdos sec. 3 (línea 70). **Obsoleta.**
