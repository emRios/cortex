# Feature Specification: Adapter híbrido con orquestación opt-in

**Feature Branch**: `005-adapter-hibrido-orquestacion`
**Created**: 2026-05-07
**Status**: Draft
**Input**: Refactor del IntentClassifierAdapter v1.3.0 a diseño "híbrido" — mantiene la carga interna del classifier (specs 001–004) y suma capacidad de orquestación opt-in con `DecisionEngineAdapter` y `RAGRetriever` inyectados al constructor. Cuando el engine está inyectado y el classifier produce confianza suficiente, el adapter invoca internamente al engine, empaqueta la decisión en `RouterResult` y la entrega a GoldenBridge por el contrato existente. Sin engine inyectado, comportamiento idéntico al actual (Fase 1).

## Contexto

Esta feature formaliza la decisión arquitectónica del adapter "fat" (`docs/CORTEX_ACUERDOS.md` §3, versión 2026-05-07). En el diseño "fat" GoldenBridge se integra con Cortex a través de **un único hook** (`classify_intent()`); el adapter orquesta internamente clasificador + Decision Engine (+ RAG futuro) por inyección de dependencias.

Esta spec **extiende** —no reemplaza— las specs 001 (adapter thin), 002 (split paths), 003 (bootstrap validation) y 004 (env config paths). La API actual del constructor se preserva exactamente; los 2 params nuevos (`decision_engine`, `rag`) son opt-in con default `None`. Sin inyección, el comportamiento es idéntico a v1.3.0.

**Alcance acotado.** Esta spec cubre solo el código del adapter en cortex (Trabajos 1 y 2 del prompt origen `prompts/PROMPT_APLICAR_HIBRIDO.md`):

- Trabajo 1: refactor de `src/intent_classifier_adapter.py`.
- Trabajo 2: tests en `tests/test_intent_classifier_adapter.py`.

**Fuera de alcance:**

- Cambios en GoldenBridge (legacy `intent_router.py`, `websocket_server.py` línea 2545) → ADR / actualización a `docs/GB_CONTRACT.md`.
- Reconciliación de docs canónicos (CORTEX_ACUERDOS, PROMPT_INTEGRACION_GB, RUNTIME_TURN_PATH_BOUNDARY, CORTEX_SPEC, PLAN_INTEGRACION_GB_COLD_START) → spec 006-doc-reconciliation-fat-adapter.
- Instanciación de `DecisionEngineAdapter` en `main.py` de GoldenBridge → iteración futura (requiere reglas D1 cargadas).

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Adapter sin Decision Engine (Priority: P1)

GoldenBridge instancia el adapter sin inyectar Decision Engine ni RAG. El adapter clasifica el transcript y retorna `RouterResult` con `transition` resuelta desde el diccionario `transitions` del YAML. Comportamiento idéntico al actual v1.3.0.

**Why this priority**: garantiza retrocompatibilidad total con Fase 1 y con specs 001/004 ya cerradas. Sin esta historia, cualquier refactor podría romper despliegues existentes.

**Independent Test**: instanciar `IntentClassifierAdapter(bundle_dir=..., onnx_dir=...)` (sin `decision_engine` ni `rag`) y verificar que `classify_intent()` retorna el mismo `RouterResult` que produce v1.3.0 ante los mismos inputs.

**Acceptance Scenarios**:

1. **Given** un adapter construido con solo `bundle_dir`/`onnx_dir`/`threshold`/`margin`, **When** se invoca `classify_intent()` con un transcript válido, **Then** retorna `RouterResult` con `intent` y `confidence` poblados, `transition = transitions.get(intent)`, `extracted = None`, y `latency_ms > 0`.
2. **Given** un adapter sin engine inyectado, **When** el transcript está vacío, **Then** retorna `RouterResult()` vacío sin invocar al classifier.
3. **Given** un adapter sin engine inyectado, **When** la clasificación tiene `confidence < threshold`, **Then** retorna `RouterResult` con `intent` y `confidence` (baja), `transition = None`, `extracted = None`. (GB descartará con su lógica actual.)
4. **Given** todos los tests existentes en `tests/test_intent_classifier_adapter.py`, **When** se ejecuta `pytest -v` tras el refactor, **Then** todos pasan sin modificación adicional, excepto `test_us1_classify_intent_signature_matches_contract` (actualizado para 12 params).

---

### User Story 2 — Adapter con Decision Engine inyectado (Priority: P1)

GoldenBridge instancia el adapter con un `DecisionEngineAdapter` inyectado. Cuando la clasificación es confiable y el engine resuelve, el adapter retorna `RouterResult` con `transition` apuntando al estado destino real y `extracted` con `strategy_prompt` + variables del engine. Cuando el engine no resuelve, el adapter cae a la transición fija del YAML y registra `fallback_reason` en logs INFO.

**Why this priority**: es el caso de uso central de Fase 2. Sin esta historia el adapter "fat" no aporta valor sobre v1.3.0.

**Independent Test**: instanciar `IntentClassifierAdapter(..., decision_engine=mock_engine)` con un mock `AsyncMock` y verificar la rama del flujo según el resultado del engine.

**Acceptance Scenarios**:

1. **Given** un adapter con `decision_engine` inyectado y `campaign_id` no vacío, **When** la clasificación tiene `confidence >= threshold` y `engine.resolve()` retorna `resolved=True` con `decision = {"next_state": "S2", "strategy_prompt": "...", "variables": {"k": "v"}}`, **Then** el adapter retorna `RouterResult` con `transition = "S2"` y `extracted = {"strategy_prompt": "...", "k": "v"}`.
2. **Given** un adapter con engine inyectado, **When** la clasificación tiene `confidence < threshold`, **Then** el engine **NO** se invoca; el adapter retorna `RouterResult` con `transition=None`, `extracted=None`.
3. **Given** un adapter con engine inyectado, **When** `confidence >= threshold` pero `engine.resolve()` retorna `resolved=False` con `fallback_reason="unmapped_router_intent"`, **Then** el adapter cae a `transition = transitions.get(intent)`, `extracted = None`, **y** registra un log INFO con evento `engine_fallback` que incluye `campaign_id`, `state`, `intent`, `reason`, `confidence`.
4. **Given** un adapter con engine inyectado pero `campaign_id=""`, **When** se invoca `classify_intent()`, **Then** el engine **NO** se invoca; el comportamiento es idéntico a User Story 1.
5. **Given** un adapter con engine inyectado, **When** se invoca `classify_intent()` con `session_variables={"x": 1}`, **Then** el dict pasado **no se muta** (ni el adapter ni el engine añaden, modifican o eliminan keys del dict del caller).

---

### User Story 3 — Preparación para RAG futuro (Priority: P3)

El constructor del adapter acepta un parámetro `rag` opt-in con default `None`. La firma queda lista para inyectar un `RAGRetriever` en una iteración futura sin requerir un nuevo refactor del constructor.

**Why this priority**: P3 porque el contrato debe estar reservado para no fragmentar la API más adelante, pero la lógica RAG no se implementa en esta spec. Es un costo bajo, beneficio futuro.

**Independent Test**: instanciar `IntentClassifierAdapter(..., rag=Mock())` y verificar que el constructor acepta el parámetro y guarda la referencia, sin que ello cambie el comportamiento de `classify_intent()` (RAG no se invoca en esta versión).

**Acceptance Scenarios**:

1. **Given** la firma del constructor, **When** se inspecciona, **Then** acepta `rag: "RAGRetriever | None" = None` como sexto parámetro.
2. **Given** un adapter con `rag` inyectado pero sin `decision_engine`, **When** se invoca `classify_intent()`, **Then** el RAG **NO** se invoca (queda reservado como stub para una iteración posterior); el comportamiento es idéntico a User Story 1.

---

### Edge Cases

- **Transcript vacío con engine inyectado**: retorna `RouterResult()` vacío sin invocar classifier ni engine (FR-003 actual de spec 001 se preserva).
- **`classification.intent = None`** (clasificador abstuvo): el threshold check seguirá tratando esto según `confidence`. Si `confidence < threshold`, no se invoca engine. Si por algún motivo `confidence >= threshold` con `intent = None`, el engine **no** se invoca (sin intent no hay sentido en consultar reglas); el adapter retorna `RouterResult(intent=None, transition=None, ...)`.
- **`transitions` no contiene `classification.intent`**: `transitions.get(intent)` retorna `None`; el adapter retorna `RouterResult` con `transition=None`. Comportamiento idéntico a v1.3.0 actual.
- **Engine lanza excepción inesperada**: por contrato del `DecisionEngineAdapter` (`DECISION_ENGINE_INTEGRATION_BOUNDARY.md` — "nunca lanzar excepciones al caller"), esto no debería ocurrir. Si ocurre, la excepción propaga al caller (Constitution Principio X: sin silent fallback). El adapter no la cattchea.
- **`session_variables = None`**: el adapter pasa `{}` al engine (engine no soporta `None`). El adapter no muta el `None` recibido del caller.
- **Múltiples invocaciones concurrentes**: el adapter no mantiene estado mutable por turno. Cada invocación de `classify_intent()` opera sobre variables locales y refs inmutables (`self._classifier`, `self._decision_engine`, `self._threshold`).
- **`decision.decision["next_state"]` ausente**: por contrato del engine, cuando `resolved=True` el campo `next_state` debe existir. Si no existe, propaga `KeyError` al caller (no es responsabilidad del adapter inventar un fallback).

## Requirements *(mandatory)*

### Functional Requirements

#### Constructor

- **FR-001**: El constructor MUST aceptar 6 parámetros en este orden: `bundle_dir`, `onnx_dir`, `threshold`, `margin`, `decision_engine`, `rag`. Los 4 primeros mantienen exactamente la semántica de specs 001/003/004. Los 2 nuevos (`decision_engine`, `rag`) son opt-in con default `None`.
- **FR-002**: El constructor MUST preservar todas las validaciones de spec 003 sin cambios: versión de bundle, coherencia entre `metadata.classes` y `clf.classes_`, dimensión de embedding ONNX vs LogReg.
- **FR-003**: El constructor MUST preservar la carga interna del `IntentClassifier` (instanciación + `.load()`) sin delegarla al caller.
- **FR-004**: El constructor MUST guardar `decision_engine`, `rag` y `threshold` en atributos privados (`self._decision_engine`, `self._rag`, `self._threshold`).
- **FR-005**: El adapter MUST seguir siendo truthy (`__bool__` retorna `True`).
- **FR-006**: Las excepciones tipadas existentes (`AdapterBootstrapError`, `UnsupportedBundleVersionError`, `BundleIntegrityError`, `EmbedderDimensionMismatchError`, `MissingBundleConfigurationError`) MUST seguir siendo lanzadas con la misma semántica.

#### Firma de classify_intent

- **FR-007**: `classify_intent()` MUST aceptar 12 parámetros: los 9 originales (per Acuerdos §3 y spec 001) más 3 nuevos opcionales al final: `session_id: str = ""`, `session_variables: Optional[Dict[str, Any]] = None`, `campaign_id: str = ""`.
- **FR-008**: La firma MUST mantenerse async y retornar `RouterResult` (5 campos frozen, sin cambios).

#### Lógica interna de classify_intent

- **FR-009**: Si `transcript` está vacío o es `None` o solo whitespace, el adapter MUST retornar `RouterResult()` vacío sin invocar al classifier ni al engine (preserva FR-003 de spec 001).
- **FR-010**: El adapter MUST medir `latency_ms` cubriendo todo el pipeline (classifier + opcional engine + empaquetado), usando `time.monotonic()`.
- **FR-011**: El adapter MUST invocar `self._classifier.predict(transcript)` para obtener `classification`.
- **FR-012** (Threshold check): Si `classification.confidence < self._threshold`, el adapter MUST retornar `RouterResult(intent=classification.intent, confidence=classification.confidence, transition=None, extracted=None, latency_ms=...)` sin invocar al engine. Decisión codificada #1: el threshold del adapter es independiente del `intent_threshold` de GoldenBridge.
- **FR-013** (Gate de engine): El adapter MUST invocar `self._decision_engine.resolve(...)` solo si **todas** las condiciones siguientes son verdaderas:
  - `self._decision_engine is not None`
  - `campaign_id` no vacío (`bool(campaign_id) is True`)
  - `classification.confidence >= self._threshold` (FR-012 ya filtró)
  - `classification.intent is not None`
- **FR-014** (Args al engine): Cuando se invoca, el adapter MUST pasar al engine: `campaign_id=campaign_id`, `state=current_state`, `intent=classification.intent`, `intent_confidence=classification.confidence`, `session_variables=session_variables or {}`, `session_id=session_id`.
- **FR-015** (Engine resuelve): Si `decision.resolved is True`, el adapter MUST retornar el resultado de `self._pack_with_decision(classification, decision, latency_ms)`.
- **FR-016** (Engine no resuelve — fallback): Si `decision.resolved is False`, el adapter MUST:
  1. Registrar un log INFO con evento `"engine_fallback"` y campos `campaign_id`, `state`, `intent`, `reason=decision.fallback_reason`, `confidence=classification.confidence`. Decisión codificada #2.
  2. Caer al camino normal: retornar `RouterResult` con `transition = transitions.get(classification.intent)` (puede ser `None` si el intent no está en el dict), `extracted=None`.
- **FR-017** (Stub RAG): Si `self._rag is not None`, el adapter MAY exponer un bloque comentado/no-op reservado para iteración futura. En esta spec, el RAG **NO** se invoca, sea cual sea el valor de `self._rag`.
- **FR-018** (Camino normal sin engine o sin resolución): Cuando ni FR-015 ni FR-017 aplican (engine no inyectado, sin `campaign_id`, intent abstuvo, confianza baja, o engine retornó `resolved=False`), el adapter MUST retornar `RouterResult(intent=classification.intent, transition=transitions.get(classification.intent) if classification.intent else None, confidence=classification.confidence, extracted=None, latency_ms=...)`.

#### Helper _pack_with_decision

- **FR-019**: El adapter MUST exponer un helper privado `_pack_with_decision(classification, decision, latency_ms) -> RouterResult` que retorna:
  - `intent = classification.intent`
  - `transition = decision.decision["next_state"]` (lookup directo; si la key no existe, propaga `KeyError`)
  - `confidence = classification.confidence`
  - `extracted = {"strategy_prompt": decision.decision.get("strategy_prompt", ""), **decision.decision.get("variables", {})}`
  - `latency_ms = latency_ms`

#### Inmutabilidad y boundaries

- **FR-020** (`session_variables` read-only): El adapter MUST NOT mutar el dict `session_variables` recibido del caller. Si necesita derivar valores intermedios, debe usar variables locales. Decisión codificada #3.
- **FR-021** (`transitions` read-only): El adapter MUST NOT mutar el dict `transitions` recibido del caller (preserva FR-009 de spec 001).
- **FR-022** (`RouterResult` frozen): `RouterResult` MUST seguir siendo `@dataclass(frozen=True)` con exactamente 5 campos (`intent`, `transition`, `confidence`, `extracted`, `latency_ms`). Sin nuevos campos.
- **FR-023** (Cero queries DB en turno): El adapter MUST NOT realizar queries a PostgreSQL ni a ningún almacén persistente durante `classify_intent()` (Constitution Principio II / `RUNTIME_TURN_PATH_BOUNDARY.md`). El engine también respeta esto por su propio boundary.

#### Naming de variables del engine en `extracted`

- **FR-024** (Naming): El adapter MUST construir `extracted` con las siguientes convenciones de naming. Decisión codificada #5:
  - **Sin prefijo (top-level)**: `strategy_prompt` es la única key que el adapter lee directamente desde el top-level de `decision.decision` (usando la key exacta `"strategy_prompt"`). Cualquier otra key top-level distinta de `strategy_prompt` y `variables` **NO** se incluye en `extracted`.
  - **Con prefijo `de_` y variables calculadas — ambas viajan dentro de `decision["variables"]`**: el engine es responsable de poner toda metadata propia (`de_action`, `de_path`, `de_rule_id`, etc.) y todas las variables calculadas dentro de `decision.decision["variables"]`. El adapter las propaga tal cual mediante el spread `**decision.decision.get("variables", {})`. El adapter **NO** renombra, **NO** añade prefijos y **NO** lee top-level keys con prefijo `de_`.
  - **Resultado**: `extracted = {"strategy_prompt": <top-level>, **decision.decision.get("variables", {})}`. Coherente con FR-019 y con el helper `_pack_with_decision()`.
- **FR-025** (Overwrite intencional en GB): El contrato declara que las keys retornadas en `extracted` sobrescriben sin warning las keys homónimas de `session.variables` cuando GB las copia. Decisión codificada #4. **La implementación física del overwrite vive en GB** (fuera de alcance de esta spec); el adapter solo se compromete a **incluir** las keys en el dict retornado, sin advertir sobre colisiones.

#### Logging

- **FR-026**: El adapter MUST usar `log = structlog.get_logger(__name__)` ya existente (sin nuevo logger).
- **FR-027**: El adapter MUST registrar log INFO únicamente cuando engine retorna `resolved=False` (FR-016). No registra log cuando:
  - El engine no está inyectado (no hay nada que reportar).
  - El engine resuelve exitosamente (camino normal).
  - El threshold check filtra antes de invocar engine.

### Key Entities

- **`IntentClassifierAdapter`**: clase principal en `src/intent_classifier_adapter.py`. Atributos privados nuevos: `_decision_engine`, `_rag`, `_threshold`. Atributos existentes (`bundle_dir`, `onnx_dir`, `classifier`) preservados.
- **`RouterResult`** (sin cambios): `@dataclass(frozen=True)` con 5 campos. Contrato GB v1.0.0.
- **`AdapterResult`** (consumido del engine, sin cambios): `resolved: bool`, `decision: dict`, `fallback_reason: str | None`, `resolve_ms: float`, `hard_failure: bool`. Definido en `src/decision_engine/adapter.py`.
- **`ClassificationResult`** (consumido del classifier, sin cambios): `intent`, `confidence`, `margin`, `abstained`, `top2_intent`, `top2_confidence`. Definido en `src/intent_router/schemas.py`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001** (Retrocompatibilidad): el 100% de los tests existentes en `tests/test_intent_classifier_adapter.py` pasan tras el refactor, excepto los siguientes 4 tests que se actualizan explícitamente para reflejar la firma extendida y la nueva lógica de US1:
  1. `test_us1_classify_intent_signature_matches_contract` — actualizado para 12 params (era 9).
  2. `test_us4_parameter_count_is_exactly_nine` — renombrado y bumped a `test_us4_parameter_count_is_exactly_twelve` (o equivalente).
  3. `test_us4_parameter_defaults_match_contract` — actualizado con los defaults de los 3 params nuevos (`session_id=""`, `session_variables=None`, `campaign_id=""`).
  4. `test_us1_basic_classification_populates_intent_and_confidence` — actualizado: con el nuevo FR-018, cuando `transitions` contiene la key `intent`, `result.transition` ya **NO** es `None`; pasa a ser `transitions[intent]`. Las assertions de transición deben adaptarse.
- **SC-002** (Coverage de orquestación): los 8 escenarios siguientes están cubiertos por tests nuevos con `AsyncMock` para `decision_engine.resolve()`:
  1. `test_engine_invoked_when_injected_and_classification_confident`
  2. `test_engine_not_invoked_when_classification_below_threshold`
  3. `test_engine_not_invoked_when_not_injected`
  4. `test_pack_with_decision_when_engine_resolves`
  5. `test_fallback_to_transitions_when_engine_returns_resolved_false` (verifica logging INFO con `fallback_reason`)
  6. `test_fallback_to_transitions_when_no_engine_injected`
  7. `test_session_variables_not_mutated_by_adapter`
  8. `test_extracted_dict_contains_strategy_prompt_and_de_metadata`
- **SC-003** (Suite verde): `pytest tests/test_intent_classifier_adapter.py -v` retorna 0 errores y 0 fallos.
- **SC-004** (Boundary preservado): inspección estática confirma que no hay nuevas llamadas a DB / almacenes persistentes dentro de `classify_intent()` ni dentro de `_pack_with_decision()`.
- **SC-005** (API estable): la firma del constructor en specs 001/004 sigue siendo válida — un caller que no pase `decision_engine` ni `rag` recibe el mismo comportamiento que antes del refactor.
- **SC-006** (Latencia clasificador-only): cuando el adapter se construye sin engine, la latencia de `classify_intent()` sobre el mismo input es comparable a la de v1.3.0 (overhead de las dos comprobaciones nuevas — `if self._decision_engine and campaign_id` y threshold — es despreciable, < 1% de variación medida sobre 1000 invocaciones).
- **SC-007** (Documentación viva en código): los docstrings del constructor y de `classify_intent()` reflejan los 6 / 12 parámetros respectivamente, con descripción de los nuevos.

## Assumptions

- **A1**: El `DecisionEngineAdapter` ya está implementado y testeado (45 pass per `CORTEX_ACUERDOS.md` §12). Su contrato `resolve()` es estable y no se modifica en esta spec.
- **A2**: El `RAGRetriever` aún no existe (per `CORTEX_ACUERDOS.md` §12 — "Stub vacío"). En esta spec el parámetro `rag` se reserva en la firma pero no se invoca; el TYPE_CHECKING import puede usar string forward reference o quedar comentado hasta que la clase exista.
- **A3**: La constante `DEFAULT_THRESHOLD` ya existe en `src/intent_router/config.py` con un valor (verificar valor exacto durante implementación; si no es 0.4, ajustar la nota de la decisión #1 en este spec). El default que el caller observa cuando no pasa `threshold` es ese valor existente.
- **A4**: GoldenBridge eventualmente pasará los 3 args nuevos (`session_id`, `session_variables`, `campaign_id`) en su call site (línea 2545 de `websocket_server.py`) y modificará su `IntentRouter` legacy para absorberlos. Esa coordinación está fuera de alcance de esta spec; el adapter solo expone la firma extendida y maneja defaults vacíos sin error.
- **A5**: El adapter es invocado por turno conversacional, no en paralelo dentro de la misma sesión. No requiere locking interno.
- **A6**: La constante `DEFAULT_MARGIN` y la lógica de abstención del classifier no cambian. El adapter no consulta `margin` para decidir invocar engine; el threshold check usa solo `confidence`.
- **A7**: Cuando GB invoca al adapter sin pasar los 3 args nuevos (deployment intermedio antes de actualizar GB), los defaults vacíos (`""`, `None`, `""`) garantizan que el engine no se invocará (FR-013 falla en `bool(campaign_id)`), lo cual mantiene el comportamiento de Fase 1.
- **A8**: La inyección física de `DecisionEngineAdapter` en `main.py` de GB se hará en una iteración posterior; esta spec no instancia ni configura el engine en ningún `main.py`. El test stack usa `unittest.mock.AsyncMock`.

## Dependencies

- `src/decision_engine/adapter.py` — `DecisionEngineAdapter`, `AdapterResult` (consumidos como tipos y como API).
- `src/intent_router/classifier.py` — `IntentClassifier` (sin cambios).
- `src/intent_router/schemas.py` — `ClassificationResult` (sin cambios).
- `src/intent_router/config.py` — `DEFAULT_THRESHOLD`, `DEFAULT_MARGIN`, `MODEL_DIR` (sin cambios).
- `src/intent_router/embedder.py` — `embed_batch` (sin cambios; usado en validación de spec 003).
- `structlog` (sin cambios; ya en uso).

## Constraints (de specs y constitution previas)

- **Constitution Principio I** (Immutable GoldenBridge Contracts): `RouterResult` frozen, 5 campos (FR-022).
- **Constitution Principio II** (Three-plane separation): cero queries DB en Plano 3 (FR-023).
- **Constitution Principio IV** (Bootstrap validation): validaciones de integridad en `__init__`, no en turno (FR-002).
- **Constitution Principio X** (No silent fallback): excepciones del classifier o engine propagan al caller; el adapter no las cattchea.
- **Spec 001** — adapter thin: contrato base de `classify_intent()` y `RouterResult`.
- **Spec 002** — split paths: separación `bundle_dir` / `onnx_dir`.
- **Spec 003** — bootstrap validation: las 3 validaciones de integridad en `__init__`.
- **Spec 004** — env config paths: `CORTEX_BUNDLE_DIR` / `CORTEX_ONNX_DIR` con precedencia parámetro > env > error/fallback.

Esta spec extiende todas las anteriores sin invalidar ninguna.

## Out of Scope (explícito)

1. **Cambios en GoldenBridge**: ni `intent_router.py` legacy ni `websocket_server.py` línea 2545. Se documentan en ADR / actualización a `docs/GB_CONTRACT.md` posterior.
2. **Reconciliación de docs canónicos**: se hará en spec 006-doc-reconciliation-fat-adapter.
3. **Instanciación real de `DecisionEngineAdapter`** en cualquier `main.py`: requiere reglas D1 cargadas (P1 de §13 de Acuerdos) y queda para una iteración futura.
4. **Implementación de RAG**: solo se reserva el slot del constructor.
5. **Métricas/observabilidad agregada**: solo el log INFO de FR-016 forma parte de esta spec. Métricas Prometheus, traces OpenTelemetry, etc., no se introducen aquí.
6. **Cambios al contrato `RouterResult`**: prohibido.
7. **Cambios al contrato `DecisionEngineAdapter.resolve()`**: prohibido.
