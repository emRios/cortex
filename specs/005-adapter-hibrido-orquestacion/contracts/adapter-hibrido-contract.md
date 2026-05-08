# Contrato: IntentClassifierAdapter

**Versión**: 1.4.0
**Fecha**: 2026-05-07
**Estabilidad**: Inmutable hacia GoldenBridge en superficie runtime (per Constitution Principle I); el constructor (interno de Cortex) admite evolución MINOR.

> **Contrato canónico v1.4.0** (planificado 2026-05-07). Reemplaza a `specs/004-env-config-paths/contracts/classifier-contract.md` (v1.3.0). El contrato de runtime con GoldenBridge (`classify_intent()` + `RouterResult`) es **byte-idéntico desde el lado de un caller que NO inyecta `decision_engine`**.

---

## Propósito

Define el contrato técnico entre `IntentClassifierAdapter` y sus callers (GoldenBridge legacy + tests + futuros integradores). v1.4.0 introduce **diseño híbrido**: el adapter mantiene la carga interna del classifier (Specs 001–004) y suma capacidad de orquestación opt-in con `DecisionEngineAdapter` y `RAGRetriever` inyectados al constructor.

---

## Changelog

### v1.4.0 (2026-05-07)

**Cambio**: diseño híbrido — orquestación opt-in con Decision Engine y RAG. Spec asociada: `specs/005-adapter-hibrido-orquestacion/`.

1. **Constructor**: 2 parámetros nuevos opt-in al final de la firma:
   - `decision_engine: "DecisionEngineAdapter | None" = None`
   - `rag: "RAGRetriever | None" = None`
   - Atributos privados nuevos: `self._decision_engine`, `self._rag`, `self._threshold`.
2. **`classify_intent()`**: 3 parámetros nuevos al final, todos opcionales:
   - `session_id: str = ""`
   - `session_variables: Optional[Dict[str, Any]] = None`
   - `campaign_id: str = ""`
   - Total: 12 params (era 9).
3. **Lógica interna nueva** (cuando `decision_engine` está inyectado y la clasificación pasa el threshold check):
   - Invocación opcional al engine via `await self._decision_engine.resolve(...)`.
   - `RouterResult.transition` puede provenir del engine (`decision["next_state"]`) en lugar de `transitions.get(intent)`.
   - `RouterResult.extracted` puede contener `strategy_prompt` + variables del engine.
4. **Helper privado nuevo**: `_pack_with_decision(classification, decision, latency_ms) -> RouterResult`.
5. **Logging**: log INFO con evento `engine_fallback` cuando `decision.resolved=False`.

**Sin cambios** (byte-idéntico a v1.3.0 desde la perspectiva del caller GB legacy):

- `RouterResult` permanece `@dataclass(frozen=True)` con exactamente 5 campos.
- Las 3 validaciones de integridad de v1.2.0 (versión bundle, coherencia clases, dimensión embedding) siguen en `__init__`.
- La resolución de `bundle_dir` / `onnx_dir` por env vars de v1.3.0 sigue intacta.
- Excepciones tipadas (`AdapterBootstrapError`, `UnsupportedBundleVersionError`, `BundleIntegrityError`, `EmbedderDimensionMismatchError`, `MissingBundleConfigurationError`) sin cambios.
- `__bool__` retorna `True` (FR-005).
- Cero queries DB durante `classify_intent()` (Constitution Principio II).

### v1.3.0 (2026-05-07)

Resolución de rutas por variables de entorno. Spec: `specs/004-env-config-paths/`.

### v1.2.0 (2026-05-07)

Tres validaciones de integridad en bootstrap. Spec: `specs/003-adapter-bootstrap-validation/`.

### v1.1.0 (2026-05-07)

Split `classifier_dir` → `bundle_dir` + `onnx_dir`. Spec: `specs/002-adapter-split-paths/`.

### v1.0.0 (2026-05-06)

Fase 1. Constructor con un único parámetro `classifier_dir`. Spec: `specs/001-intent-classifier-adapter/`.

---

## Variables de Entorno

(Sin cambios respecto a v1.3.0.)

| Variable | Rol | Obligatoria | Fallback |
|----------|-----|-------------|---------|
| `CORTEX_BUNDLE_DIR` | Ruta al directorio del bundle ML (tfidf+logreg+metadata). | Sí, si `bundle_dir` no se pasa explícito. | `MissingBundleConfigurationError` |
| `CORTEX_ONNX_DIR` | Ruta al directorio del modelo ONNX + tokenizer. | No. | `/opt/models/bge-m3-onnx` |

**Precedencia de resolución**:
1. Parámetro explícito en `__init__` (gana siempre)
2. Variable de entorno
3. Default / error

---

## Constructor

```python
class IntentClassifierAdapter:
    def __init__(
        self,
        bundle_dir: str | Path | None = None,
        onnx_dir: str | Path | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        margin: float = DEFAULT_MARGIN,
        decision_engine: "DecisionEngineAdapter | None" = None,
        rag: "RAGRetriever | None" = None,
    ) -> None:
        ...
```

**Parámetros**:

| Param | Tipo | Default | Notas |
|-------|------|---------|-------|
| `bundle_dir` | `str \| Path \| None` | `None` (resuelve env) | Ver Spec 004. |
| `onnx_dir` | `str \| Path \| None` | `None` (resuelve `MODEL_DIR`) | Ver Spec 004. |
| `threshold` | `float` | `DEFAULT_THRESHOLD = 0.40` | Mínimo de confidence para invocar engine (FR-012). |
| `margin` | `float` | `DEFAULT_MARGIN = 0.20` | Pasado al classifier; sin cambios funcionales. |
| `decision_engine` | `DecisionEngineAdapter \| None` | `None` | Si `None`, comportamiento idéntico a v1.3.0 (sin engine). |
| `rag` | `RAGRetriever \| None` | `None` | Reservado para iteración futura; **no invocado** en v1.4.0. |

**Atributos persistidos**:

```python
self.bundle_dir          # público, sin cambios
self.onnx_dir            # público, sin cambios
self.classifier          # público, sin cambios — IntentClassifier instance
self._decision_engine    # privado, nuevo
self._rag                # privado, nuevo
self._threshold          # privado, nuevo
```

**Excepciones tipadas** (jerarquía bajo `AdapterBootstrapError`):

| Excepción | Causa |
|-----------|-------|
| `MissingBundleConfigurationError` | `bundle_dir` no configurado por ningún medio. |
| `UnsupportedBundleVersionError` | `metadata.version` no está en `SUPPORTED_BUNDLE_VERSIONS`. |
| `BundleIntegrityError` | `metadata.classes` ≠ `clf.classes_`. |
| `EmbedderDimensionMismatchError` | Dimensión embedding ONNX incompatible con LogReg. |

Sin cambios respecto a v1.3.0 (FR-006).

---

## Método `classify_intent()`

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
    ...
```

**Total de parámetros**: 12 (self + 11 nombrados). Era 9 (self + 8) en v1.3.0.

**Parámetros nuevos** (v1.4.0):

| Param | Tipo | Default | Notas |
|-------|------|---------|-------|
| `session_id` | `str` | `""` | Pasado al engine para pinneo de snapshot por sesión. Default seguro: engine no pinea. |
| `session_variables` | `Optional[Dict[str, Any]]` | `None` | Pasado al engine como `session_variables or {}`. **Read-only** desde la perspectiva del adapter (FR-020). |
| `campaign_id` | `str` | `""` | Gate: si vacío, engine **no** se invoca (FR-013). |

**Comportamiento por escenario**:

| Condición | Resultado |
|-----------|-----------|
| `transcript` vacío / whitespace-only / `None` | `RouterResult()` vacío. Classifier no invocado. (FR-009 / preservado de Spec 001) |
| `confidence < threshold` | `RouterResult(intent, transition=None, confidence, extracted=None, latency_ms)`. Engine no invocado. (FR-012) |
| Engine no inyectado **o** `campaign_id == ""` **o** `intent is None` | `RouterResult(intent, transition=transitions.get(intent), confidence, extracted=None, latency_ms)`. Engine no invocado. (FR-018) |
| Engine resuelve (`decision.resolved=True`) | `_pack_with_decision(classification, decision, latency_ms)` → `RouterResult(intent, transition=decision["next_state"], confidence, extracted={"strategy_prompt": ..., **variables}, latency_ms)`. (FR-015) |
| Engine no resuelve (`decision.resolved=False`) | Log INFO `engine_fallback` con `fallback_reason`. → `RouterResult(intent, transition=transitions.get(intent), confidence, extracted=None, latency_ms)`. (FR-016) |

**Garantías**:

- `RouterResult` siempre 5 campos, frozen.
- `latency_ms` siempre poblado con tiempo real medido por `time.monotonic()`.
- `session_variables` y `transitions` no se mutan (FR-020, FR-021).
- Cero queries DB durante la ejecución (FR-023).

**Excepciones**: cualquier excepción no manejada del classifier o del engine **propaga al caller** (Constitution Principio X). El adapter no las cattchea.

---

## Helper privado `_pack_with_decision`

```python
def _pack_with_decision(
    self,
    classification: ClassificationResult,
    decision: AdapterResult,
    latency_ms: float,
) -> RouterResult:
    extracted = {
        "strategy_prompt": decision.decision.get("strategy_prompt", ""),
        **decision.decision.get("variables", {}),
    }
    return RouterResult(
        intent=classification.intent,
        transition=decision.decision["next_state"],
        confidence=classification.confidence,
        extracted=extracted,
        latency_ms=latency_ms,
    )
```

**Contrato**:

- Lectura directa de `decision.decision["next_state"]` — si la key no existe, propaga `KeyError` al caller (Constitution Principio X). El engine garantiza por contrato (`_format_decision`) que esta key existe cuando `resolved=True`.
- `strategy_prompt` se lee con `.get(..., "")` — default `""` si el engine omite el campo.
- `variables` se lee con `.get(..., {})` — default dict vacío si el engine omite el campo.
- Spread `**variables` en `extracted`. **Posible colisión con `strategy_prompt`**: si el engine pone `strategy_prompt` dentro de `variables`, el spread sobrescribiría el `strategy_prompt` top-level. Esta colisión no debería ocurrir por contrato del engine; si ocurre, el comportamiento es "última asignación gana" (Python dict standard).

---

## Logging

| Evento | Nivel | Cuándo se emite | Campos |
|--------|-------|-----------------|--------|
| `model_load_started` | INFO | `__init__`, antes de cargar classifier | `bundle_dir`, `onnx_dir` |
| `model_load_success` | INFO | `__init__`, tras todas las validaciones | `bundle_dir`, `onnx_dir`, `intent_count` |
| `engine_fallback` | INFO | `classify_intent`, cuando `decision.resolved=False` | `campaign_id`, `state`, `intent`, `reason`, `confidence` |

**Logger**: `structlog.get_logger(__name__)` (instancia única reutilizada).

**Eventos NO emitidos durante turno** (FR-027):

- Engine no inyectado.
- Engine resuelve exitosamente (camino normal).
- Threshold check filtra antes de invocar engine.

---

## Constraints heredados

Los siguientes constraints se mantienen idénticos a v1.3.0 y deben verificarse en cada cambio:

1. **Constitution Principio I**: `RouterResult` frozen, 5 campos, sin cambios.
2. **Constitution Principio II**: cero queries DB en `classify_intent()` ni en `_pack_with_decision()`.
3. **Constitution Principio IV**: validaciones de integridad solo en `__init__`.
4. **Constitution Principio X**: sin silent fallback. Excepciones del classifier/engine propagan; el log INFO `engine_fallback` es explícito y no es fallback (es transparencia operativa).

---

## Compatibilidad con callers existentes

| Caller | Actualización requerida |
|--------|------------------------|
| GoldenBridge legacy (sin engine, llamada con 9 params) | **Ninguna**. Defaults seguros (`""`, `None`, `""`) hacen que el path sea idéntico a v1.3.0 (A4, A7). |
| Tests existentes (Specs 001–004) | Solo `test_us1_classify_intent_signature_matches_contract` y `test_us4_parameter_count_is_exactly_nine` requieren actualización del conteo de parámetros (9 → 12). Los demás ≈48 tests pasan sin cambios (SC-001). |
| Futura integración GB con engine | Pasar 3 args nuevos en call site (línea 2545 de `websocket_server.py`). **Fuera de alcance de esta spec** (Out of Scope §1). |

---

## Versionado

- **MAJOR**: contrato runtime hacia GB roto (cambio en `RouterResult`, eliminación de params requeridos, etc.). Requiere coordinación con GB.
- **MINOR**: nuevos params opcionales en constructor o `classify_intent`, nuevas excepciones tipadas, nueva lógica interna que no rompe defaults.
- **PATCH**: bug fixes, mejoras de logging, sin cambios de superficie.

v1.4.0 es **MINOR** porque añade params opcionales y lógica interna sin romper defaults heredados.
