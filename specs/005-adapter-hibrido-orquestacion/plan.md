# Implementation Plan: Adapter híbrido con orquestación opt-in

**Branch**: `005-adapter-hibrido-orquestacion` | **Date**: 2026-05-07 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `specs/005-adapter-hibrido-orquestacion/spec.md`

---

## Summary

Refactorizar `IntentClassifierAdapter` v1.3.0 a diseño "híbrido" preservando byte-idéntico el contrato runtime ya integrado con GoldenBridge (Specs 001/002/003/004) y sumando capacidad de orquestación **opt-in** con `DecisionEngineAdapter` y `RAGRetriever` inyectados al constructor. La carga interna del classifier se mantiene; los dos parámetros nuevos son opcionales con default `None` (sin inyección, comportamiento idéntico a v1.3.0).

`classify_intent()` extiende su firma a 12 parámetros (los 9 actuales + `session_id`, `session_variables`, `campaign_id`). El método ejecuta:
1. Predicción del classifier.
2. Threshold check (`confidence >= self._threshold`) — si falla, retorna `RouterResult` sin invocar engine.
3. Si engine inyectado **y** `campaign_id` no vacío **y** `intent is not None` → invoca `decision_engine.resolve(...)`.
4. Si engine resuelve → `_pack_with_decision()` (transition desde `decision["next_state"]`, `extracted` con `strategy_prompt` + variables del engine).
5. Si engine no resuelve → log INFO `engine_fallback` y caída a `transitions.get(intent)`.
6. Si engine no inyectado / sin `campaign_id` / intent abstuvo → camino normal con `transitions.get(intent)`.

`RouterResult` permanece frozen con 5 campos. RAG queda reservado en la firma sin invocación. La spec coordina cambios futuros en GB / docs canónicos como Out of Scope (spec 006-doc-reconciliation-fat-adapter).

---

## Technical Context

**Language/Version**: Python 3.11+
**Primary Dependencies**: `structlog` (preexistente), `time` (stdlib), `unittest.mock.AsyncMock` (tests). Sin dependencias nuevas.
**Storage**: N/A — el adapter no persiste estado; engine respeta su propio boundary (sin queries DB en turno).
**Testing**: `pytest` con `AsyncMock` para `decision_engine.resolve()`. Reuso de fixtures existentes (`patched_classifier`, `valid_bundle_dir`, `patched_embed_batch`, `adapter`).
**Target Platform**: Linux server (Docker, Kubernetes, systemd).
**Project Type**: Librería interna — adapter de bootstrap + orquestación opt-in.
**Performance Goals**:
- Sin engine inyectado: latencia byte-idéntica a v1.3.0 (overhead < 1% medido sobre 1000 invocaciones — SC-006).
- Con engine: latencia adicional acotada por timeout interno del propio `DecisionEngineAdapter` (2s default) — fuera del scope de optimización en esta spec.
**Constraints**:
- Plano 3 sin queries DB (Constitution Principio II). El engine y el adapter respetan este boundary.
- `RouterResult` frozen, 5 campos, sin extensión (Constitution Principio I).
- Validaciones de integridad permanecen en `__init__` (Constitution Principio IV).
- Excepciones del classifier o del engine propagan al caller; el adapter no las cattchea (Constitution Principio X).
**Scale/Scope**: 2 archivos modificados (`src/intent_classifier_adapter.py` + `tests/test_intent_classifier_adapter.py`). 1 contrato nuevo (v1.4.0). 0 archivos fuente nuevos.

---

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principio | Verificación | Estado |
|-----------|-------------|--------|
| **I — Contratos GB inmutables** | `RouterResult` permanece `@dataclass(frozen=True)` con exactamente 5 campos (FR-022). `classify_intent()` solo añade 3 parámetros opcionales con defaults seguros (`""`, `None`, `""`); el contrato existente sigue siendo invocable sin modificación (FR-007, A4, A7). El adapter no cambia GB ni `intent_router.py` legacy (Out of Scope §1). | ✅ PASS |
| **II — Tres planos de ejecución** | Plano 2 (`__init__`): preserva carga + 3 validaciones de integridad de Spec 003 (FR-002). Plano 3 (`classify_intent`): cero queries DB. La invocación opcional al engine respeta su propio boundary (`DECISION_ENGINE_INTEGRATION_BOUNDARY.md` — engine no consulta DB en turno; usa snapshot in-memory). FR-023 lo codifica. | ✅ PASS |
| **III — Snapshot inmutable** | El adapter no maneja snapshots; ese trabajo vive en el engine. Cada invocación del adapter usa refs inmutables (`self._classifier`, `self._decision_engine`, `self._threshold`) y variables locales. No introduce estado mutable por turno (FR-020, edge case "múltiples invocaciones concurrentes"). | ✅ PASS |
| **IV — Validación en activación, no en turno** | Las 3 validaciones de Spec 003 (versión bundle, coherencia clases, dimensión embedding) se preservan en `__init__` (FR-002). El runtime no añade validaciones nuevas. | ✅ PASS |
| **V — Separación de dominios DB** | N/A directo — el adapter no toca DB. Indirectamente se respeta porque el engine inyectado respeta esa separación. | ✅ PASS |
| **VI — Políticas derivadas, no hardcoded** | El adapter delega toda inferencia de `resolution_mode` al engine. No hardcoded modes. | ✅ PASS |
| **VII — YAML como única fuente de mapping intent** | El adapter no consulta mappings; pasa `intent` puro al engine, que resuelve `engine_intent` desde `RuntimeSnapshot.mapping_by_state`. | ✅ PASS |
| **IX — Aislamiento de fallos GB** | Si el engine falla con excepción inesperada (rompiendo su boundary documentado), la excepción propaga al caller (Principio X, edge case "Engine lanza excepción inesperada"). El adapter no enmascara. | ✅ PASS |
| **X — Sin fallback silencioso** | Cuando `decision.resolved=False`, el adapter registra log INFO `engine_fallback` con `fallback_reason` explícito (FR-016). No hay fallback silencioso: el engine retorna razón, el adapter la loguea. La caída a `transitions.get(intent)` es comportamiento heredado documentado por contrato (no fallback implícito). | ✅ PASS |
| **XI — Política con efecto observable** | El adapter solo orquesta; el engine garantiza que cada `resolution_mode` afecta el flujo (Principio XI vive en el engine, no en el adapter). | ✅ PASS |

**Conclusión**: Sin violaciones. No requiere sección de Complexity Tracking.

**Re-evaluación post-Phase 1**: Mismo resultado — ningún artefacto de diseño introduce violación de principios. Ver §"Constitution Check post-design".

---

## Project Structure

### Documentation (this feature)

```text
specs/005-adapter-hibrido-orquestacion/
├── plan.md                          # Este archivo (output de /speckit-plan)
├── research.md                      # Phase 0 output
├── data-model.md                    # Phase 1 output
├── quickstart.md                    # Phase 1 output
├── contracts/
│   └── adapter-hibrido-contract.md  # v1.4.0 (bump desde v1.3.0)
├── checklists/
│   └── requirements.md              # Pre-existente (output de /speckit-specify)
└── tasks.md                         # Phase 2 output (/speckit-tasks — no creado por /speckit-plan)
```

### Source Code (archivos afectados)

```text
src/
└── intent_classifier_adapter.py     # Refactor: constructor +2 params, classify_intent +3 params, helper _pack_with_decision

tests/
└── test_intent_classifier_adapter.py  # Mantener tests existentes; actualizar test_us1_classify_intent_signature_matches_contract para 12 params; añadir 8 tests nuevos (SC-002)
```

### Componentes consumidos (sin cambios)

```text
src/decision_engine/adapter.py      # DecisionEngineAdapter, AdapterResult — consumidos como tipos y API
src/intent_router/classifier.py     # IntentClassifier — sin cambios
src/intent_router/schemas.py        # ClassificationResult — sin cambios
src/intent_router/config.py         # DEFAULT_THRESHOLD=0.40 (verificado), DEFAULT_MARGIN, MODEL_DIR
src/intent_router/embedder.py       # embed_batch — sin cambios
```

**Structure Decision**: Single-project (Cortex como librería interna). Refactor in-place del archivo `src/intent_classifier_adapter.py`; sin nuevos módulos ni reorganización de carpetas. La extensión es aditiva sobre la base de Specs 001–004.

---

## Phase 0: Research

Sin incógnitas técnicas pendientes. Las 5 decisiones arquitectónicas están codificadas en la spec (Decisión #1 a #5 referenciadas en FR-012, FR-016, FR-020, FR-025, FR-024). Las 8 assumptions A1–A8 están enumeradas y verificables.

**Verificación inline durante planning** (cumplida):

- **A3 — `DEFAULT_THRESHOLD = 0.40`**: confirmado en `src/intent_router/config.py:25`. La nota de Decisión #1 en spec.md es consistente.
- **A1 — `DecisionEngineAdapter` estable**: confirmado leyendo `src/decision_engine/adapter.py` — la firma de `resolve()` matches FR-014 (`campaign_id, state, intent, intent_confidence, session_variables, session_id`). `AdapterResult` tiene los campos `resolved`, `decision`, `fallback_reason`, `resolve_ms`, `hard_failure` (consistente con FR-015/FR-016).
- **A2 — `RAGRetriever` no existe**: confirmado vía `ls src/rag/` (existe el directorio pero no la clase `RAGRetriever`). El TYPE_CHECKING import puede usar `"RAGRetriever | None"` como string forward reference.

Ver [`research.md`](./research.md) para el registro detallado de decisiones y trade-offs evaluados.

**Output Phase 0**: `research.md` completo. Cero `NEEDS CLARIFICATION` pendientes.

---

## Phase 1: Design & Contracts

**Prerequisites**: `research.md` completo (Phase 0).

### 1.1 — Modelo de datos

Sin entidades nuevas. Los tipos involucrados ya existen y no se modifican:

- `RouterResult` (frozen, 5 campos) — sin cambios.
- `AdapterResult` (consumido del engine) — sin cambios.
- `ClassificationResult` (consumido del classifier) — sin cambios.

Detalle de campos consumidos vs producidos en [`data-model.md`](./data-model.md).

### 1.2 — Contrato del adapter v1.4.0

Bump de v1.3.0 → v1.4.0 (MINOR — adición compatible). El contrato runtime con GB sigue siendo byte-idéntico desde el lado del caller que NO inyecta engine.

**Cambios respecto a v1.3.0** (contrato interno de Cortex; superficie GB inalterada):

1. **Constructor**: 2 parámetros nuevos opt-in (`decision_engine`, `rag`), default `None`. Atributos privados nuevos: `_decision_engine`, `_rag`, `_threshold`.
2. **`classify_intent()`**: 3 parámetros nuevos al final (`session_id=""`, `session_variables=None`, `campaign_id=""`). Total: 12 params.
3. **Helper privado**: `_pack_with_decision(classification, decision, latency_ms) -> RouterResult`.
4. **Logging**: log INFO con evento `engine_fallback` cuando `decision.resolved=False`.

Detalle completo en [`contracts/adapter-hibrido-contract.md`](./contracts/adapter-hibrido-contract.md).

### 1.3 — Plan de implementación (referencia para `/speckit-tasks`)

Secuencia de cambios en `src/intent_classifier_adapter.py`:

1. **Imports**: añadir `TYPE_CHECKING` block para `DecisionEngineAdapter` y forward-ref string para `RAGRetriever`.
2. **`__init__`**:
   - Aceptar `decision_engine: "DecisionEngineAdapter | None" = None`, `rag: "RAGRetriever | None" = None` al final de la firma (5° y 6° params).
   - Tras las validaciones de integridad existentes, persistir `self._decision_engine = decision_engine`, `self._rag = rag`, `self._threshold = threshold`.
   - Renombrar `self.classifier` → `self._classifier` **NO** se hace (preserva atributo público existente; tests T009 y T046 dependen de él).
   - **Decisión**: mantener `self.classifier` público para no romper tests existentes. La spec menciona `self._classifier` en el prompt origen como ejemplo, pero el código real usa `self.classifier`. Ver §3 de research.md.
3. **`classify_intent`**:
   - Extender firma con 3 params nuevos al final con defaults seguros.
   - Tras predicción del classifier:
     ```
     if classification.confidence < self._threshold:
         return RouterResult(intent, None, confidence, None, latency_ms)

     should_invoke_engine = (
         self._decision_engine is not None
         and bool(campaign_id)
         and classification.intent is not None
     )
     if should_invoke_engine:
         decision = await self._decision_engine.resolve(
             campaign_id=campaign_id,
             state=current_state,
             intent=classification.intent,
             intent_confidence=classification.confidence,
             session_variables=session_variables or {},
             session_id=session_id,
         )
         if decision.resolved:
             return self._pack_with_decision(classification, decision, latency_ms)
         log.info(
             "engine_fallback",
             campaign_id=campaign_id, state=current_state,
             intent=classification.intent,
             reason=decision.fallback_reason,
             confidence=classification.confidence,
         )

     return RouterResult(
         intent=classification.intent,
         transition=transitions.get(classification.intent) if classification.intent else None,
         confidence=classification.confidence,
         extracted=None,
         latency_ms=latency_ms,
     )
     ```
4. **Helper `_pack_with_decision`**:
   ```python
   def _pack_with_decision(self, classification, decision, latency_ms) -> RouterResult:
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
5. **Latencia**: la medición con `time.monotonic()` cubre todo el pipeline (classifier + engine opcional + empaquetado). El cálculo de `latency_ms` se hace ANTES de retornar en cada rama.

### 1.4 — Plan de tests (8 nuevos, conforme SC-002)

Reuso de fixtures existentes (`patched_classifier`, `valid_bundle_dir`, `patched_embed_batch`, `adapter`). Nueva fixture compartida:

```python
@pytest.fixture
def mock_decision_engine() -> AsyncMock:
    """AsyncMock con resolve() configurable por test."""
    engine = AsyncMock()
    return engine
```

Tests nuevos:

| # | Nombre | Verifica |
|---|--------|----------|
| 1 | `test_engine_invoked_when_injected_and_classification_confident` | FR-013 + Acceptance US2 #1 |
| 2 | `test_engine_not_invoked_when_classification_below_threshold` | FR-012 + Acceptance US2 #2 |
| 3 | `test_engine_not_invoked_when_not_injected` | FR-018 (rama sin engine) |
| 4 | `test_pack_with_decision_when_engine_resolves` | FR-015 + FR-019 + Acceptance US2 #1 |
| 5 | `test_fallback_to_transitions_when_engine_returns_resolved_false` | FR-016 + Acceptance US2 #3 (incluye verificación de log INFO `engine_fallback` con `fallback_reason`) |
| 6 | `test_fallback_to_transitions_when_no_engine_injected` | FR-018 + Acceptance US1 #1 |
| 7 | `test_session_variables_not_mutated_by_adapter` | FR-020 + Acceptance US2 #5 |
| 8 | `test_extracted_dict_contains_strategy_prompt_and_de_metadata` | FR-019 + FR-024 |

Tests existentes a actualizar:

- `test_us1_classify_intent_signature_matches_contract` y `test_us4_parameter_count_is_exactly_nine`: actualizar expectativa de 9 → 12 params, lista de nombres y assertion `len(params) == 12`. Resto de tests existentes (≈48) deben pasar sin cambios.
- `test_us4_parameter_defaults_match_contract`: añadir asserts para los 3 defaults nuevos (`session_id == ""`, `session_variables is None`, `campaign_id == ""`).

### 1.5 — Update agent context

Actualizar marker `<!-- SPECKIT START -->` / `<!-- SPECKIT END -->` en `CLAUDE.md` para apuntar al plan de la nueva spec (`specs/005-adapter-hibrido-orquestacion/plan.md`).

### Constitution Check post-design

Re-evaluación tras Phase 1:

- ✅ Principio I: contrato `RouterResult` no se toca; `classify_intent()` solo extiende con params opcionales.
- ✅ Principio II: turno sigue sin queries DB. La invocación opcional al engine es async pero no DB-bound.
- ✅ Principio IV: validaciones permanecen en `__init__`.
- ✅ Principio X: log INFO explícito al fallback; no hay catching de excepciones.

Sin nuevas violaciones. Plan listo para Phase 2 (`/speckit-tasks`).

---

## Outputs

- `specs/005-adapter-hibrido-orquestacion/plan.md` (este archivo)
- `specs/005-adapter-hibrido-orquestacion/research.md`
- `specs/005-adapter-hibrido-orquestacion/data-model.md`
- `specs/005-adapter-hibrido-orquestacion/contracts/adapter-hibrido-contract.md`
- `specs/005-adapter-hibrido-orquestacion/quickstart.md`
- Marker `<!-- SPECKIT START -->` en `CLAUDE.md` actualizado

## Complexity Tracking

> **No aplica** — Constitution Check sin violaciones, ni en pre-Phase 0 ni post-Phase 1.

| Violation | Why Needed | Simpler Alternative Rejected Because |
|-----------|------------|-------------------------------------|
| _(ninguna)_ | _(N/A)_ | _(N/A)_ |
