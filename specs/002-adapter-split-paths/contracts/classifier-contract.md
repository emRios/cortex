# Contrato: IntentClassifierAdapter

**Versión**: 1.1.0
**Fecha**: 2026-05-07
**Estabilidad**: Inmutable hacia GoldenBridge (per Constitution Principle I); el constructor (interno de Cortex) admite evolución MINOR.

> **Estado de este archivo**: contenido planeado para reemplazar `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` durante `/speckit-implement`. Mantenerlo aquí permite revisarlo y aprobarlo en aislamiento antes de tocar el contrato canónico.

---

## Propósito

Define el contrato técnico entre IntentClassifierAdapter y GoldenBridge. Este contrato es drop-in compatible con el `IntentRouter` legacy en su superficie de runtime (`classify_intent` + `RouterResult`).

A partir de v1.1.0 el adapter expone dos rutas explícitas en el constructor para soportar despliegues donde el bundle ML versionado en repo y el modelo ONNX gestionado por Ops viven en directorios distintos.

---

## Interfaz Pública

### Clase: `IntentClassifierAdapter`

#### Constructor

```python
def __init__(
    self,
    bundle_dir: str | Path,
    onnx_dir: str | Path = MODEL_DIR,
    threshold: float = DEFAULT_THRESHOLD,
    margin: float = DEFAULT_MARGIN,
) -> None
```

**Responsabilidades**:
1. Cargar el modelo ONNX BGE-M3 y su tokenizer desde `onnx_dir` (vía `IntentClassifier(model_dir=onnx_dir, ...)` que internamente invoca `load_onnx(onnx_dir)`).
2. Cargar el bundle ML (`tfidf.joblib`, `logreg.joblib`, `metadata.json`) desde `bundle_dir` (vía `self.classifier.load(bundle_dir)`).
3. Guardar `threshold` + `margin` para abstención (comportamiento legacy, sin cambios).

**Parámetros**:

| Nombre | Tipo | Default | Semántica |
|---|---|---|---|
| `bundle_dir` | `str \| Path` | **(obligatorio)** | Directorio que contiene `tfidf.joblib`, `logreg.joblib`, `metadata.json`. Vive con el código del repo (típicamente `models/intent_router_v1/`). No tiene default sensato porque la versión del bundle es decisión del despliegue. |
| `onnx_dir` | `str \| Path` | `intent_router.config.MODEL_DIR` (`/opt/models/bge-m3-onnx`) | Directorio que contiene `model.onnx` + `tokenizer.json` y los ficheros del tokenizer BGE-M3. Lo gestiona Ops; en producción no se mueve. |
| `threshold` | `float` | `intent_router.config.DEFAULT_THRESHOLD` | Umbral de abstención (sin cambios respecto a v1.0.0). |
| `margin` | `float` | `intent_router.config.DEFAULT_MARGIN` | Margen para abstención (sin cambios respecto a v1.0.0). |

**Excepciones**:

- `TypeError`: Si se omite `bundle_dir` (Python lo levanta automáticamente porque es obligatorio sin default).
- `FileNotFoundError`: Si los ficheros esperados no existen. La posición en el bootstrap identifica el origen:
  - Levantada por `IntentClassifier(model_dir=onnx_dir, ...)` → ONNX/tokenizer faltan en `onnx_dir`.
  - Levantada por `self.classifier.load(bundle_dir)` → bundle (tfidf/logreg/metadata) falta en `bundle_dir`.
- `RuntimeError`: Si la sesión ONNX no puede iniciar o el tokenizer no carga (ej. incompatibilidad, entorno incorrecto).

**Garantías**:

- Después de `__init__` exitoso, adapter es truthy (`bool(adapter) == True`).
- Modelo ONNX y bundle ML están cargados en memoria, listos para predicción.
- Las excepciones propagan tal cual (no se catchean ni se envuelven), per Constitution Principio X.

#### Método: `classify_intent`

> **Sin cambios respecto a v1.0.0** — esta sección es byte-idéntica al contrato anterior.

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
) -> RouterResult
```

**Responsabilidades**:
1. Validar: si transcript está vacío, retornar `RouterResult()` (todos campos None/0).
2. Predecir: usar `self.classifier.predict(transcript)`.
3. Medir: latencia total (start a return).
4. Retornar: `RouterResult` con campos poblados.

**Semántica de Parámetros**:
- `transcript` (str): Texto del cliente a clasificar. **Obligatorio**. Si vacío → `RouterResult()`.
- `current_state` (str): Estado actual del FSM en GB. **Informativo**; adapter NO lo usa.
- `transitions` (Dict[str, str]): Estados posibles desde current_state. **Informativo**; adapter NO lo usa ni lo muta.
- `state_objective` (str): Objetivo del estado. **Ignorado por adapter**.
- `agent_last_message` (str): Último mensaje del agente. **Ignorado por adapter**.
- `system_prompt_modifier` (str): Modificador de prompt. **Ignorado por adapter**.
- `extract_fields` (Optional[List[...]]): Campos a extraer. **Señal para GB**: si presente, adapter retorna `extracted=None`.
- `intent_descriptions` (Optional[Dict[str, str]]): Descripciones de intents. **Ignorado por adapter**.

**Excepciones**:
- Por contrato: Si `__init__()` retorna exitosamente, `self.classifier` está garantizado cargado. Estado `classifier=None` en `classify_intent()` es **imposible por construcción**. No puede ocurrir.
- Si modelo falla **excepcionalmente en runtime** (crash mid-call, OOM, etc.), excepción propaga a GB (no catchear).
- No hay rate limiting, timeout, o graceful degradation en esta versión (Fase 1).

**Garantías**:
- Siempre retorna `RouterResult` válido (nunca None).
- `latency_ms ≥ 0` (tiempo medido).
- `confidence ∈ [0.0, 1.0]` (rango softmax, intervalo cerrado).
- `transition` siempre `None` (reservado para future).
- `extracted` siempre `None` (adapter no extrae).

---

## Estructura: RouterResult

> **Sin cambios respecto a v1.0.0** — byte-idéntica.

```python
@dataclass(frozen=True)
class RouterResult:
    intent: Optional[str] = None
    transition: Optional[str] = None
    confidence: float = 0.0
    extracted: Optional[Dict[str, Any]] = None
    latency_ms: float = 0.0
```

**Inmutable**: `frozen=True`; no puede modificarse después de creación.

**Campos**:

| Campo | Tipo | Valor | Semántica |
|---|---|---|---|
| `intent` | Optional[str] | Label del intent predicho, ej "promesa_pago" | Predicción del clasificador; None si transcript vacío |
| `transition` | Optional[str] | Siempre None | Reservado para future integration; nunca usado en Fase 1 |
| `confidence` | float | ∈ [0.0, 1.0] | Softmax probability (rango cerrado); 0.0 si transcript vacío |
| `extracted` | Optional[Dict[str, Any]] | Siempre None | Adapter no extrae; LLM es responsable |
| `latency_ms` | float | ≥ 0.0 | Tiempo total `classify_intent()` en milisegundos; 0.0 si transcript vacío |

---

## Comportamiento

### Empty Transcript Handling

```python
if transcript in ("", None):
    return RouterResult()  # Todos campos en default (None/0.0)
```

**Garantía**: Empty transcript SIEMPRE retorna empty `RouterResult` sin exception.

### Normal Classification

```python
if transcript:
    result = self.classifier.predict(transcript)  # ClassificationResult
    return RouterResult(
        intent=result.intent,
        transition=None,
        confidence=result.confidence,
        extracted=None,
        latency_ms=measured_time_ms,
    )
```

### Exception Propagation

Por contrato: Si `__init__()` retorna exitosamente, `self.classifier` está garantizado cargado.

Estado `self.classifier = None` en `classify_intent()` es **imposible por construcción**.

Si modelo falla **excepcionalmente en runtime** (ej: crash mid-call, OOM, corrupción de memoria):

```python
# self.classifier.predict() → RuntimeError (o excepción del OS)
# NO catchear. Excepción propaga a GB.
# GB decide: reintentar, usar fallback LLM, o error recovery.
```

---

## Responsabilidades: Adapter vs GoldenBridge

### Responsabilidad del Adapter

- ✅ Cargar ONNX desde `onnx_dir` y bundle desde `bundle_dir` en `__init__`; validar disponibilidad.
- ✅ Medir latencia de `classify_intent()`.
- ✅ Retornar `RouterResult` con signature exacta.
- ✅ Validar: transcript vacío → `RouterResult()`.
- ✅ No modificar `transitions` dict (read-only).
- ✅ Ser truthy (`bool(adapter)`).

### Responsabilidad de GoldenBridge

- ✅ Instanciar `IntentClassifierAdapter` pasando `bundle_dir` (obligatorio) y opcionalmente `onnx_dir`.
- ✅ Garantizar que `transcript`, `current_state`, `transitions` son válidos (tipos correctos).
- ✅ Aplicar confidence threshold (default 0.7 per Acuerdos).
- ✅ Decidir qué hacer con `RouterResult` (next state, fallback, etc.).
- ✅ Check `if self.intent_router:` antes de llamar.
- ✅ Usar `extracted` (None en Fase 1) como signal: si presente pero `extracted=None`, usar LLM extractor.

---

## Compatibilidad

**Drop-in Replacement (runtime)**: el contrato runtime con GoldenBridge (`classify_intent` + `RouterResult`) es byte-idéntico a v1.0.0. GB no necesita cambios en su código de turno.

**Cambio en bootstrap**: callers que instanciaban `IntentClassifierAdapter(classifier_dir=X)` deben migrar a:

```python
# Antes (v1.0.0):
adapter = IntentClassifierAdapter(classifier_dir="models/intent_router_v1")
# El mismo path se usaba para ONNX y bundle (problemático en producción).

# Después (v1.1.0):
adapter = IntentClassifierAdapter(
    bundle_dir="models/intent_router_v1",        # versionado con código
    onnx_dir="/opt/models/bge-m3-onnx",          # gestionado por Ops; opcional si == MODEL_DIR
)
# O, en producción donde onnx_dir == MODEL_DIR:
adapter = IntentClassifierAdapter(bundle_dir="models/intent_router_v1")
```

**Sin compat shim**: no se acepta `classifier_dir=` como alias. Pasar el parámetro antiguo levanta `TypeError`. Razón: blast radius ≤2 sitios reales (test suite + un futuro `main.py` de GB); el shim sería deuda sin valor.

**Incompatibilidades documentadas** (callers internos de Cortex):
- Cualquier código que instanciaba `IntentClassifierAdapter(classifier_dir=...)` debe migrar.
- El test suite (`tests/test_intent_classifier_adapter.py`) y los snippets de docs operativas (`docs/PROMPT_INTEGRACION_GB.md`, `docs/PLAN_INTEGRACION_GB_COLD_START.md`) se actualizan en este mismo cambio.

---

## Versionado

- **1.0.0** (2026-05-06): Fase 1, contrato inmutable con GB, compatible drop-in con `IntentRouter` legacy. Constructor con un único parámetro `classifier_dir`.
- **1.1.0** (2026-05-07): split `classifier_dir` → `bundle_dir` + `onnx_dir`. Razón: separar el bundle ML versionado en repo del modelo ONNX gestionado por Ops, que en producción viven en directorios distintos. Bump MINOR porque el contrato runtime con GB (`classify_intent` + `RouterResult`) es **invariante respecto a v1.0.0**; sólo cambia el bootstrap interno de Cortex. Sin compat shim para `classifier_dir`. Spec asociada: `specs/002-adapter-split-paths/`.

Cambios MAJOR (incompatibles para GB en runtime) requieren actualización del número de versión y comunicación a GoldenBridge.

---

## Referencias

- Spec original (v1.0.0): `specs/001-intent-classifier-adapter/spec.md`
- Spec del bump v1.1.0: `specs/002-adapter-split-paths/spec.md`
- Acuerdos: `docs/CORTEX_ACUERDOS.md` Sección 3
- Constitución: `.specify/memory/constitution.md` Principios I (Immutable Contracts), IV (Validation in Activation), X (No Silent Fallback)
