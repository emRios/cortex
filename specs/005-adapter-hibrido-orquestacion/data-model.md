# Data Model: Adapter híbrido con orquestación opt-in

**Feature**: `005-adapter-hibrido-orquestacion`
**Fecha**: 2026-05-07

---

## Resumen

Esta spec **no introduce entidades nuevas**. Todos los tipos consumidos y producidos ya existen y mantienen sus contratos previos. Este documento enumera los tipos involucrados, sus campos y su flujo dentro de `classify_intent()` para servir de referencia durante implementación y revisión.

---

## 1. Entidad principal: `IntentClassifierAdapter` (clase, no dataclass)

**Archivo**: `src/intent_classifier_adapter.py`
**Versión**: v1.4.0 (bump desde v1.3.0)

### Atributos públicos preservados (Specs 001–004)

| Atributo | Tipo | Origen | Mutación |
|----------|------|--------|----------|
| `bundle_dir` | `str \| Path` | Param o `CORTEX_BUNDLE_DIR` | Inmutable post-`__init__` |
| `onnx_dir` | `str \| Path` | Param o `MODEL_DIR` (que lee `CORTEX_ONNX_DIR`) | Inmutable post-`__init__` |
| `classifier` | `IntentClassifier` | Construido en `__init__` | Inmutable post-`__init__` |

### Atributos privados nuevos (FR-004)

| Atributo | Tipo | Origen | Mutación |
|----------|------|--------|----------|
| `_decision_engine` | `DecisionEngineAdapter \| None` | Param `decision_engine` (default `None`) | Inmutable post-`__init__` |
| `_rag` | `RAGRetriever \| None` | Param `rag` (default `None`) | Inmutable post-`__init__` |
| `_threshold` | `float` | Param `threshold` (default `DEFAULT_THRESHOLD = 0.40`) | Inmutable post-`__init__` |

**Nota**: `_threshold` se persiste por separado en lugar de leerlo de `self.classifier.threshold` para evitar acoplamiento a la API interna del classifier en runtime.

---

## 2. Output principal: `RouterResult` (sin cambios)

**Archivo**: `src/intent_classifier_adapter.py`
**Decoradores**: `@dataclass(frozen=True)`
**Versión del contrato**: 1.0.0 (Spec 001) — **inmutable** per Constitution Principio I.

| Campo | Tipo | Default | Descripción |
|-------|------|---------|-------------|
| `intent` | `Optional[str]` | `None` | Label predicho por el classifier. `None` si transcript vacío. |
| `transition` | `Optional[str]` | `None` | **Antes** (v1.0.0–v1.3.0): siempre `None`. **Ahora** (v1.4.0): `decision["next_state"]` si engine resolvió, sino `transitions.get(intent)` o `None`. Sigue siendo `Optional[str]`; el contrato de tipo no cambia. |
| `confidence` | `float` | `0.0` | Probabilidad softmax ∈ [0.0, 1.0]. |
| `extracted` | `Optional[Dict[str, Any]]` | `None` | **Antes**: siempre `None`. **Ahora**: dict con `strategy_prompt` + variables del engine cuando engine resuelve; `None` en cualquier otro caso. |
| `latency_ms` | `float` | `0.0` | Tiempo total medido con `time.monotonic()` cubriendo classifier + engine opcional + empaquetado. |

**Validación**: `RouterResult` no valida sus inputs (es un contenedor de datos). El llamador es responsable de respetar los rangos.

---

## 3. Input consumido: `ClassificationResult` (sin cambios)

**Archivo**: `src/intent_router/schemas.py`
**Decoradores**: `@dataclass(frozen=True)`
**Origen**: `self.classifier.predict(transcript)`.

| Campo | Tipo | Uso en el adapter |
|-------|------|-------------------|
| `intent` | `str` | Mapeado a `RouterResult.intent`. Si `None`-able en algún edge case, gate de FR-013 lo filtra. |
| `confidence` | `float` | Mapeado a `RouterResult.confidence`. Threshold check (FR-012). |
| `margin` | `float` | **Ignorado** por el adapter; el classifier ya lo aplicó internamente para la abstención. |
| `abstained` | `bool` | **Ignorado** directamente; la lógica de abstención se manifiesta en `intent` y `confidence`. |
| `top2_intent` | `str` | **Ignorado**. |
| `top2_confidence` | `float` | **Ignorado**. |

---

## 4. Input consumido: `AdapterResult` (sin cambios)

**Archivo**: `src/decision_engine/adapter.py`
**Decoradores**: `@dataclass`
**Origen**: `await self._decision_engine.resolve(...)`.

| Campo | Tipo | Uso en el adapter |
|-------|------|-------------------|
| `resolved` | `bool` | Branch principal: `True` → `_pack_with_decision`; `False` → log INFO + caída a `transitions.get(intent)`. |
| `decision` | `dict[str, Any] \| None` | Si `resolved=True`, lectura de `["next_state"]`, `["strategy_prompt"]`, `["variables"]`. |
| `fallback_reason` | `str \| None` | Si `resolved=False`, se loguea como campo `reason` del evento `engine_fallback`. |
| `resolve_ms` | `float` | **Ignorado** por el adapter; se observa la latencia total con `time.monotonic()` propio del adapter. |
| `hard_failure` | `bool` | **Ignorado** por el adapter en esta spec. La distinción hard/soft del engine no afecta la decisión del adapter (todos los `resolved=False` caen al camino normal). |

### Forma esperada de `decision` cuando `resolved=True`

Por contrato del engine (`_format_decision()` en `adapter.py:486`), `decision` es un dict con los siguientes campos:

| Key | Tipo | Uso en `_pack_with_decision` |
|-----|------|------------------------------|
| `action` | `str` | **Ignorado** por adapter (consumido por GB). |
| `next_state` | `str` | → `RouterResult.transition` (lookup directo; FR-019). |
| `script_override` | `str` | **Ignorado** por adapter. |
| `needs_llm` | `bool` | **Ignorado** por adapter. |
| `strategy_prompt` | `str` | → `RouterResult.extracted["strategy_prompt"]` (FR-024). |
| `filler_text` | `str` | **Ignorado** por adapter. |
| `variables` | `dict[str, Any]` | → spread en `RouterResult.extracted` (FR-019, FR-024). |
| `events` | `list` | **Ignorado** por adapter. |
| `escalation` | _(varios)_ | **Ignorado** por adapter. |
| `path` | `str` | **Ignorado** por adapter. |
| `rule_id` | `str` | **Ignorado** por adapter. |
| `rule_version` | _(varios)_ | **Ignorado** por adapter. |
| `resolve_ms` | `float` | **Ignorado** por adapter. |

**Nota sobre `de_*` keys (FR-024)**: si el engine en futuras versiones añade keys top-level con prefijo `de_` dentro de `decision.decision`, el adapter las propagaría **solo** si están dentro de `variables` (porque el spread es `**decision.decision.get("variables", {})`). Top-level keys de `decision.decision` distintas de `strategy_prompt` y `variables` **NO** se incluyen en `extracted` por el contrato actual de `_pack_with_decision`. Si en el futuro se requiere propagar `de_action`, `de_path`, etc., será un cambio explícito al helper (fuera de alcance de esta spec).

---

## 5. Inputs/outputs auxiliares

### `transitions: Dict[str, str]` (param de `classify_intent`)

- **Lectura solo** (FR-021). El adapter usa `transitions.get(classification.intent)` y nunca asigna ni borra keys.
- Es responsabilidad del caller (GoldenBridge) construirlo desde el YAML de campaña.

### `session_variables: Optional[Dict[str, Any]]` (param de `classify_intent`)

- **Lectura solo** (FR-020). El adapter no añade, modifica ni borra keys.
- Pasado al engine como `session_variables or {}` (un dict NUEVO si era `None`, o el mismo dict del caller si no).
- El engine internamente puede consumir y leer variables (`days_past_due`, `outstanding_balance`, etc.) pero también respeta su propio boundary de no mutación (ver `_build_session_context`: hace `dict(data)` para `extra`, lo que es una copia superficial — el dict del caller no se muta).

### `campaign_id: str` (param de `classify_intent`)

- Solo se inspecciona como `bool(campaign_id)` (FR-013) y se pasa al engine (FR-014).
- Default `""` (string vacío) → `bool("") is False` → engine no se invoca.

### `session_id: str` (param de `classify_intent`)

- Solo se pasa al engine (FR-014). El adapter no lo usa internamente.
- Default `""` → engine internamente no pinea snapshot a sesión.

---

## 6. Flujo de datos (vista de alto nivel)

```text
                         ┌──────────────────┐
                         │ caller (GB legacy │
                         │  o test stack)    │
                         └─────────┬─────────┘
                                   │
        await classify_intent(transcript, current_state, transitions, ...,
                              session_id="", session_variables=None, campaign_id="")
                                   ▼
                  ┌────────────────────────────────────┐
                  │ IntentClassifierAdapter.            │
                  │   classify_intent()                  │
                  │                                       │
                  │ 1. transcript vacío → RouterResult() │
                  │ 2. classifier.predict(transcript)    │
                  │ 3. confidence < threshold →          │
                  │       RouterResult(intent, conf,     │
                  │       transition=None, extracted=None) │
                  │ 4. gate: engine && campaign_id &&    │
                  │      intent not None                  │
                  │ 5a. engine.resolve(...)               │ ──► DecisionEngineAdapter
                  │     decision.resolved=True →          │     (sync via run_in_executor)
                  │       _pack_with_decision()           │ ◄── AdapterResult(resolved, decision)
                  │     decision.resolved=False →         │
                  │       log INFO engine_fallback        │
                  │       caer a transitions.get(intent)  │
                  │ 5b. engine no aplica → camino normal  │
                  │ 6. retornar RouterResult              │
                  └─────────────┬──────────────────────────┘
                                ▼
                          RouterResult (frozen)
```

---

## 7. Invariantes

| # | Invariante | FR/SC asociado |
|---|-----------|----------------|
| 1 | `RouterResult` siempre tiene 5 campos, frozen, en el orden contratado. | FR-022, SC-005, T033 |
| 2 | El adapter no muta `session_variables` ni `transitions` recibidos del caller. | FR-020, FR-021, T035 (existente), test 7 nuevo |
| 3 | `latency_ms ≥ 0.0` siempre. | T012 (existente) |
| 4 | `confidence ∈ [0.0, 1.0]`. | T013 (existente), T058 (existente) |
| 5 | El adapter no realiza queries DB durante `classify_intent()`. | FR-023, Constitution Principio II |
| 6 | Si `__init__` retorna, `self.classifier`, `self._decision_engine`, `self._rag`, `self._threshold` están todos asignados (no `AttributeError` posible). | FR-002, FR-004, FR-006 |

---

## 8. State transitions

El adapter **no tiene estados internos mutables por turno**. Cada invocación de `classify_intent()` produce un `RouterResult` independiente y no acumula contexto entre turnos.

El engine sí maneja estado runtime (snapshot por sesión via `_session_runtime_refs`), pero ese estado es transparente al adapter: el adapter solo invoca `engine.resolve()` y consume `AdapterResult`.
