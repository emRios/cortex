---

description: "Lista de tareas dependency-ordered para Spec 005 (adapter híbrido con orquestación opt-in)"
---

# Tasks: Adapter híbrido con orquestación opt-in

**Input**: Design documents from `specs/005-adapter-hibrido-orquestacion/`
**Prerequisites**: plan.md, spec.md, research.md, data-model.md, contracts/adapter-hibrido-contract.md, quickstart.md

**Tests**: incluidos. Spec 005 explicita 8 tests nuevos en SC-002 + actualizaciones a 3 tests de signature. Los tests son parte del entregable.

**Organization**: Tasks agrupadas por user story para permitir desarrollo y validación independiente. Las tres user stories tocan los mismos 2 archivos (`src/intent_classifier_adapter.py` y `tests/test_intent_classifier_adapter.py`); por eso el marcador `[P]` se aplica solo a tareas que son **funciones independientes** dentro del mismo archivo (test functions nuevas o tests existentes con cambios disjuntos).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Diferentes archivos o ediciones disjuntas (no tocan las mismas líneas).
- **[Story]**: A qué user story pertenece (US1, US2, US3).
- Cada descripción incluye ruta exacta del archivo afectado.

## Path Conventions

Single-project (Cortex como librería interna):
- Código: `src/intent_classifier_adapter.py`
- Tests: `tests/test_intent_classifier_adapter.py`
- No hay subcarpetas adicionales bajo `src/` ni `tests/` para esta spec.

---

## Drift descubierto durante planning

> ⚠️ **Inconsistencia entre SC-001 y US1 #1 detectada en planning**:
>
> SC-001 afirma que solo `test_us1_classify_intent_signature_matches_contract` requiere actualización. Sin embargo, `test_us1_basic_classification_populates_intent_and_confidence` (línea 134-150 del test file) pasa `transitions={"promesa_pago": "CONFIRMAR"}` con mock `intent="promesa_pago"` y `confidence=0.92`. Con US1 #1 implementado (`transition = transitions.get(intent)`), el test esperaría `result.transition == "CONFIRMAR"`, pero su assertion actual es `assert result.transition is None`. Ese test **también** debe actualizarse.
>
> Tarea T010 cubre este caso. Si se quiere preservar SC-001 literalmente, habría que cambiar la fixture del test para usar `transitions={}` en su lugar — pero eso pierde cobertura del happy path de US1 #1. La interpretación pragmática es: SC-001 era impreciso; el test aplicable se actualiza y se cuenta como parte del cambio legítimo de comportamiento de v1.3.0 → v1.4.0.

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Verificación de baseline antes de modificar código.

- [X] T001 [P] Ejecutar `pytest tests/test_intent_classifier_adapter.py -v` para confirmar baseline verde (≈48 tests pre-existentes pasan). Capturar conteo y tiempo total como referencia para SC-001/SC-006.
- [X] T002 [P] Verificar `DEFAULT_THRESHOLD = 0.40` en `src/intent_router/config.py:25`. Si difiere, actualizar la nota de Decisión #1 en `specs/005-adapter-hibrido-orquestacion/spec.md` antes de continuar (Assumption A3).

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Cambios estructurales en `src/intent_classifier_adapter.py` que habilitan tanto US1 como US2 y reservan el slot de US3. Sin este phase, ninguna user story puede implementarse.

**⚠️ CRITICAL**: T003–T005 modifican el mismo archivo. Ejecutar secuencialmente.

- [X] T003 Añadir bloque `TYPE_CHECKING` con import string-forward de `DecisionEngineAdapter` (y comentario reservando `RAGRetriever`) al inicio de `src/intent_classifier_adapter.py`, justo después de `from __future__ import annotations`. Ver research.md §1 (A2).
- [X] T004 Extender el constructor `IntentClassifierAdapter.__init__` en `src/intent_classifier_adapter.py` con dos parámetros opt-in al final: `decision_engine: "DecisionEngineAdapter | None" = None` y `rag: "RAGRetriever | None" = None`. Persistir tras todas las validaciones existentes: `self._decision_engine = decision_engine`, `self._rag = rag`, `self._threshold = threshold` (FR-001, FR-004). **No** renombrar `self.classifier` (ver research.md §2 Decisión I-1).
- [X] T005 Extender la firma de `classify_intent()` en `src/intent_classifier_adapter.py` añadiendo 3 params al final con defaults seguros: `session_id: str = ""`, `session_variables: Optional[Dict[str, Any]] = None`, `campaign_id: str = ""` (FR-007). El cuerpo del método aún se mantiene equivalente al actual; la lógica nueva entra en US1/US2.

**Checkpoint**: el adapter compila e importa. Tests existentes que NO inspeccionan signature siguen pasando. Los 3 tests de signature fallarán hasta T006/T007/T008.

---

## Phase 3: User Story 1 - Adapter sin Decision Engine (Priority: P1) 🎯 MVP

**Goal**: Garantizar retrocompatibilidad total con Specs 001–004 cuando el adapter se construye sin `decision_engine` ni `rag`. Comportamiento idéntico a v1.3.0 + nueva resolución de `transition` desde `transitions.get(intent)` cuando confidence ≥ threshold.

**Independent Test**: `IntentClassifierAdapter(bundle_dir=..., onnx_dir=...)` (sin engine ni rag) → `classify_intent()` retorna `RouterResult` con campos esperados de US1.

### Tests for User Story 1 ⚠️

> **NOTE**: estos tests deben fallar contra el código de Phase 2 (post-T005, pre-T011). Implementar primero las actualizaciones, ejecutar pytest para confirmar que fallan, luego seguir con la implementación.

- [X] T006 [P] [US1] Actualizar `test_us1_classify_intent_signature_matches_contract` en `tests/test_intent_classifier_adapter.py`: `len(params) == 12`, lista esperada extendida con `session_id`, `session_variables`, `campaign_id` al final (FR-007).
- [X] T007 [P] [US1] Actualizar `test_us4_parameter_count_is_exactly_nine` en `tests/test_intent_classifier_adapter.py`: renombrar mentalmente (o vía comentario) a "twelve" y assert `len(sig.parameters) == 12`. Ajustar nombre de la función a `test_us4_parameter_count_is_exactly_twelve` para evitar drift de naming.
- [X] T008 [P] [US1] Actualizar `test_us4_parameter_defaults_match_contract` en `tests/test_intent_classifier_adapter.py` añadiendo asserts para los 3 defaults nuevos: `session_id == ""`, `session_variables is None`, `campaign_id == ""`.
- [X] T009 [P] [US1] Añadir `test_engine_not_invoked_when_not_injected` en `tests/test_intent_classifier_adapter.py`: construir adapter sin `decision_engine`, invocar `classify_intent` con `campaign_id="x"`, verificar que el classifier sí se invoca pero ningún engine es invocado (assertion implícita: el camino sin engine no requiere mock de engine). **Aserción negativa de log (FR-027 / C1)**: usar `structlog.testing.capture_logs() as cap_logs` y assert `not any(l.get("event") == "engine_fallback" for l in cap_logs)` — no debe emitirse el log INFO porque no hay engine inyectado.
- [X] T010 [P] [US1] Actualizar `test_us1_basic_classification_populates_intent_and_confidence` en `tests/test_intent_classifier_adapter.py`: cambiar la assertion `assert result.transition is None` por `assert result.transition == "CONFIRMAR"` (porque `transitions={"promesa_pago": "CONFIRMAR"}` y mock retorna `intent="promesa_pago"`). **Drift documentado** arriba.
- [X] T011 [P] [US1] Añadir `test_fallback_to_transitions_when_no_engine_injected` en `tests/test_intent_classifier_adapter.py`: con engine=None, verificar que `result.transition = transitions.get(intent)` (FR-018 + Acceptance US1 #1).

### Implementation for User Story 1

- [X] T012 [US1] Implementar el camino "sin engine" en `classify_intent()` de `src/intent_classifier_adapter.py`:
   1. Conservar el guard de transcript vacío (FR-009).
   2. Llamar a `self.classifier.predict(transcript)`, medir `latency_ms` con `time.monotonic()`.
   3. Si `classification.confidence < self._threshold`: return `RouterResult(intent, None, confidence, None, latency_ms)` (FR-012, US1 #3).
   4. Camino normal: return `RouterResult(intent, transitions.get(intent) if intent else None, confidence, None, latency_ms)` (FR-018, US1 #1).
   *Nota: el gate de engine y `_pack_with_decision` se añaden en US2; este task solo deja activo el camino sin engine.*

**Checkpoint**: tras T012, US1 está completa. Ejecutar `pytest tests/test_intent_classifier_adapter.py -v` y verificar:
- ≈48 tests pre-existentes (excepto los 3 de signature actualizados en T006/T007/T008 y `test_us1_basic_classification_populates_intent_and_confidence` actualizado en T010) pasan.
- Los 5 tests nuevos de US1 (T009, T011 + las 3 actualizaciones) pasan.

---

## Phase 4: User Story 2 - Adapter con Decision Engine inyectado (Priority: P1)

**Goal**: Cuando GoldenBridge instancia el adapter con `decision_engine` inyectado y la clasificación es confiable, el adapter invoca al engine internamente y retorna `RouterResult` con `transition` y `extracted` poblados desde la decisión. Cuando engine no resuelve, log INFO y caída a transitions del YAML.

**Independent Test**: instanciar `IntentClassifierAdapter(..., decision_engine=AsyncMock())` y verificar las 5 ramas: invoke happy, threshold gate, engine resuelve, engine fallback con log, no-mute de session_variables.

### Tests for User Story 2 ⚠️

- [X] T013 [P] [US2] Añadir fixture `mock_decision_engine` (AsyncMock) y fixture `adapter_with_engine` al inicio de `tests/test_intent_classifier_adapter.py` (sección de fixtures). El AsyncMock debe permitir configurar `resolve.return_value` por test.
- [X] T014 [P] [US2] Añadir `test_engine_invoked_when_injected_and_classification_confident` en `tests/test_intent_classifier_adapter.py`: configurar `mock_decision_engine.resolve` para retornar `AdapterResult(resolved=True, decision={"next_state": "S2", "strategy_prompt": "...", "variables": {"k": "v"}})`. Verificar que `engine.resolve` fue awaited con args correctos (FR-014) y `result.transition == "S2"`, `result.extracted == {"strategy_prompt": "...", "k": "v"}` (Acceptance US2 #1, FR-013, FR-015). **Aserción negativa de log (FR-027 / C1)**: usar `structlog.testing.capture_logs() as cap_logs` y assert `not any(l.get("event") == "engine_fallback" for l in cap_logs)` — no debe emitirse el log INFO porque el engine resolvió exitosamente.
- [X] T015 [P] [US2] Añadir `test_engine_not_invoked_when_classification_below_threshold` en `tests/test_intent_classifier_adapter.py`: configurar mock del classifier para retornar `confidence=0.30` (<threshold=0.40). Verificar que `mock_decision_engine.resolve` no se invocó y `result.transition is None`, `result.extracted is None` (FR-012, Acceptance US2 #2). **Aserción negativa de log (FR-027 / C1)**: usar `structlog.testing.capture_logs() as cap_logs` y assert `not any(l.get("event") == "engine_fallback" for l in cap_logs)` — no debe emitirse el log INFO porque el threshold filtró antes de invocar engine.
- [X] T016 [P] [US2] Añadir `test_pack_with_decision_when_engine_resolves` en `tests/test_intent_classifier_adapter.py`: invocar `_pack_with_decision` directamente como unit test del helper (o vía path completo) y verificar que `extracted` contiene tanto `strategy_prompt` como las keys de `variables` (FR-019, FR-024).
- [X] T017 [P] [US2] Añadir `test_fallback_to_transitions_when_engine_returns_resolved_false` en `tests/test_intent_classifier_adapter.py`: configurar `engine.resolve` para retornar `AdapterResult(resolved=False, fallback_reason="unmapped_router_intent")`. Verificar que `result.transition == transitions.get(intent)`, `result.extracted is None`, **y** que `structlog.testing.capture_logs` registra un evento `engine_fallback` con campos `campaign_id`, `state`, `intent`, `reason="unmapped_router_intent"`, `confidence` (FR-016, Acceptance US2 #3).
- [X] T018 [P] [US2] Añadir `test_session_variables_not_mutated_by_adapter` en `tests/test_intent_classifier_adapter.py`: pasar `session_variables={"x": 1}`, verificar `id()` y contenido idénticos pre/post invocación (FR-020, Acceptance US2 #5).
- [X] T019 [P] [US2] Añadir `test_extracted_dict_contains_strategy_prompt_and_de_metadata` en `tests/test_intent_classifier_adapter.py`: configurar engine para retornar `decision = {"next_state": "S2", "strategy_prompt": "P", "variables": {"de_action": "speak", "de_path": "rule_42", "monto": 500}}`. Verificar que `extracted == {"strategy_prompt": "P", "de_action": "speak", "de_path": "rule_42", "monto": 500}` (FR-024).

### Implementation for User Story 2

- [X] T020 [US2] Añadir helper privado `_pack_with_decision(self, classification, decision, latency_ms) -> RouterResult` en `src/intent_classifier_adapter.py`. Implementación por contrato (FR-019):
   ```python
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
- [X] T021 [US2] Insertar el gate de engine y la invocación con fallback dentro de `classify_intent()` en `src/intent_classifier_adapter.py`, **entre el threshold check (T012) y el camino normal (T012 paso 4)**. Lógica:
   1. `should_invoke_engine = self._decision_engine is not None and bool(campaign_id) and classification.intent is not None` (FR-013).
   2. Si `should_invoke_engine`: `decision = await self._decision_engine.resolve(campaign_id=campaign_id, state=current_state, intent=classification.intent, intent_confidence=classification.confidence, session_variables=session_variables if session_variables is not None else {}, session_id=session_id)` (FR-014).
   3. Si `decision.resolved is True`: `return self._pack_with_decision(classification, decision, latency_ms)` (FR-015).
   4. Si `decision.resolved is False`: emitir `log.info("engine_fallback", campaign_id=campaign_id, state=current_state, intent=classification.intent, reason=decision.fallback_reason, confidence=classification.confidence)` (FR-016) y caer al camino normal sin retorno.
   5. Camino normal: ya implementado en T012 (return `transitions.get(intent)`).

**Checkpoint**: tras T021, US2 está completa. Ejecutar `pytest tests/test_intent_classifier_adapter.py -v` y verificar que los 6 tests nuevos de US2 (T014–T019) pasan, además de US1 y todos los tests pre-existentes.

---

## Phase 5: User Story 3 - Preparación para RAG futuro (Priority: P3)

**Goal**: Verificar que el constructor acepta `rag` opt-in y que el RAG **no** se invoca en esta versión. La implementación física ya quedó cubierta en T004 (foundational).

**Independent Test**: instanciar `IntentClassifierAdapter(..., rag=Mock())` y verificar que el constructor no falla y que `classify_intent` no toca el mock.

### Tests for User Story 3

- [X] T022 [P] [US3] Añadir `test_rag_param_accepted_and_stored` en `tests/test_intent_classifier_adapter.py`: instanciar adapter con `rag=Mock()`, verificar `adapter._rag is rag_mock`. Y inspeccionar la firma del constructor: `inspect.signature(IntentClassifierAdapter.__init__)` debe listar `rag` como sexto parámetro nombrado (FR-001, Acceptance US3 #1).
- [X] T023 [P] [US3] Añadir `test_rag_not_invoked_in_classify_intent` en `tests/test_intent_classifier_adapter.py`: instanciar adapter con `rag=Mock()` pero `decision_engine=None`. Invocar `classify_intent` y verificar que ninguno de los métodos del mock RAG fue invocado (assertion `rag_mock.assert_not_called()` o equivalente vía `method_calls`) — FR-017, Acceptance US3 #2.

(Sin tareas de implementación: la firma + persistencia ya están cubiertas en T004 foundational.)

**Checkpoint**: tras T023, US3 está completa.

---

## Phase 6: Polish & Cross-Cutting Concerns

**Purpose**: Verificación de Success Criteria, documentación inline y suite final.

- [X] T024 [P] Verificar SC-004 (cero queries DB) con grep estático sobre `src/intent_classifier_adapter.py`. Comando sugerido:
   ```bash
   grep -nE "(SELECT|INSERT|UPDATE|DELETE|conn\.|cursor\.|psycopg|sqlalchemy)" src/intent_classifier_adapter.py
   ```
   Resultado esperado: vacío. Si aparece algo, reportar y corregir.
- [X] T025 [P] Verificar SC-006 (latencia clasificador-only) con benchmark in-test: añadir test paramétrico opcional `test_perf_classifier_only_latency_within_budget` que instancia adapter sin engine, ejecuta `classify_intent` 1000 veces sobre un transcript fijo y mide la latencia media; comparar contra el baseline capturado en T001 (overhead < 1%). Si T001 no se capturó, escribir el baseline en este task y validar `mean_latency_ms_v140 / mean_latency_ms_v130 - 1 < 0.01`. **Marcar el test con `@pytest.mark.skip(reason="performance benchmark; activar manualmente")`** para no ralentizar la suite por defecto.
- [X] T026 [P] Actualizar docstrings del constructor (6 params) y `classify_intent()` (12 params) en `src/intent_classifier_adapter.py` reflejando los parámetros nuevos, sus defaults y el comportamiento del gate de engine (SC-007). Mantener el estilo y nivel de detalle de los docstrings existentes (Specs 001/004).
- [X] T027 Validar SC-003 (suite verde): ejecutar `pytest tests/test_intent_classifier_adapter.py -v`. Reportar conteo final (≈48 existentes + 7 nuevos de US1/US2/US3 = ≈55). 0 errores, 0 fallos.
- [X] T028 Verificar quickstart.md ejecutando los 4 casos de `specs/005-adapter-hibrido-orquestacion/quickstart.md` (al menos los 3 con código Python — Caso 1, 2 con AsyncMock, 3) como smoke test manual o como script breve. Ningún caso debe arrojar excepción.

> **Nota**: la actualización de `docs/CORTEX_ACUERDOS.md` (§3, §17) y demás docs canónicos quedó **fuera de alcance** de esta spec por decisión del autor — se trabaja en **spec 006-doc-reconciliation-fat-adapter** (Out of Scope §2 de spec.md). El cierre de Spec 005 no la requiere.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: sin dependencias — capturar baseline antes de cualquier modificación.
- **Phase 2 (Foundational)**: depende de Phase 1. Bloquea US1, US2, US3.
- **Phase 3 (US1)**: depende de Phase 2. MVP.
- **Phase 4 (US2)**: depende de Phase 3 (US1 establece el camino "sin engine" que US2 extiende; T021 inserta lógica entre T012 paso 3 y paso 4).
- **Phase 5 (US3)**: depende de Phase 2 (T004). Independiente de US1/US2 — puede ejecutarse en paralelo con cualquiera de ellas si hay capacidad.
- **Phase 6 (Polish)**: depende de US1, US2, US3 cerradas.

### User Story Dependencies

- **US1 (P1, MVP)**: depende de foundational T003–T005. Sin dependencias inter-stories.
- **US2 (P1)**: depende de foundational + US1 implementación T012 (extiende su lógica). Si se quiere paralelización máxima, US2 podría arrancar tests en paralelo con US1, pero T021 debe esperar a T012.
- **US3 (P3)**: depende solo de foundational T004. Los 2 tests son completamente independientes de US1/US2.

### Within Each User Story

- Tests primero, hacer fallar, luego implementación.
- En US1: T010 (actualización de test pre-existente) puede ejecutarse junto con T009/T011 — todos editan funciones diferentes en el mismo archivo, sin conflicto.
- En US2: T020 (helper) puede precederse o seguirse a T021 (lógica en classify_intent) según preferencia, pero T021 invoca a `_pack_with_decision` y por tanto T020 conviene primero.

### Parallel Opportunities

- **Phase 1**: T001 y T002 son completamente independientes → marcar ambos `[P]`.
- **Phase 2**: T003, T004, T005 tocan el mismo archivo en regiones diferentes (imports → constructor → método). En la práctica conviene ejecutarlos secuencialmente para evitar conflictos de merge; **no marcar como [P]**.
- **Phase 3**: T006–T011 son ediciones a funciones de test independientes. Marcar `[P]`.
- **Phase 4**: T013–T019 son tests independientes nuevos. Marcar `[P]`. T020 y T021 modifican `src/intent_classifier_adapter.py` en regiones diferentes (helper nuevo vs cuerpo de método); pragmáticamente secuenciales.
- **Phase 5**: T022 y T023 son tests independientes. Marcar `[P]`.
- **Phase 6**: T024, T025, T026 son tareas de verificación/documentación independientes. Marcar `[P]`. T027 y T028 dependen de las anteriores.

---

## Parallel Example: User Story 1 Tests

```bash
# Tras completar Phase 2 (T003–T005), pueden escribirse en paralelo todos los tests:
Task: "Actualizar test_us1_classify_intent_signature_matches_contract para 12 params"
Task: "Renombrar test_us4_parameter_count_is_exactly_nine → ..._twelve y assert == 12"
Task: "Añadir asserts de defaults nuevos en test_us4_parameter_defaults_match_contract"
Task: "Añadir test_engine_not_invoked_when_not_injected"
Task: "Actualizar test_us1_basic_classification_populates_intent_and_confidence (assertion de transition)"
Task: "Añadir test_fallback_to_transitions_when_no_engine_injected"
```

Una vez los 6 tests existen y fallan según corresponde, ejecutar T012 (implementación) para ponerlos en verde.

## Parallel Example: User Story 2 Tests

```bash
# Las 7 tareas de tests de US2 son funciones independientes en el mismo archivo:
Task: "Añadir fixtures mock_decision_engine y adapter_with_engine"
Task: "Añadir test_engine_invoked_when_injected_and_classification_confident"
Task: "Añadir test_engine_not_invoked_when_classification_below_threshold"
Task: "Añadir test_pack_with_decision_when_engine_resolves"
Task: "Añadir test_fallback_to_transitions_when_engine_returns_resolved_false"
Task: "Añadir test_session_variables_not_mutated_by_adapter"
Task: "Añadir test_extracted_dict_contains_strategy_prompt_and_de_metadata"
```

---

## Implementation Strategy

### MVP First (US1 only)

1. Phase 1: Setup (T001, T002).
2. Phase 2: Foundational (T003 → T004 → T005).
3. Phase 3: US1 (tests T006–T011 → implementación T012).
4. **STOP & VALIDATE**: ejecutar `pytest tests/test_intent_classifier_adapter.py -v`. Confirmar que el adapter sin engine sigue siendo drop-in con GB legacy. Esto es **suficiente para deployment intermedio** mientras GB se prepara para inyectar engine.
5. Demo / merge / deploy si listo.

### Incremental Delivery

1. Setup + Foundational → infraestructura nueva del adapter lista, sin cambio de comportamiento observable aún.
2. + US1 → adapter retrocompatible, soporta nueva firma extendida, comportamiento sin engine idéntico a v1.3.0 (excepto la mejora US1 #1 de transition resolution). **Mergeable y deployable independientemente.**
3. + US2 → orquestación opt-in disponible. Una vez GB pase a inyectar engine y campaign_id, el adapter pre-resuelve transition y extracted desde el engine.
4. + US3 → contrato del constructor reservado para RAG. **No hay deploy nuevo aquí**; es solo cobertura de tests.
5. + Polish → benchmark, docstrings, smoke tests.

### Parallel Team Strategy

Con dos developers:
1. Ambos completan Phase 1 y Phase 2 juntos (cambio coordinado en un mismo archivo).
2. Una vez T005 mergeado:
   - Dev A: US1 (T006–T012).
   - Dev B: US2 tests (T013–T019) en paralelo. T020/T021 esperan a que A termine T012.
3. US3 puede tomarse por cualquiera al final como tarea ligera (T022/T023).
4. Polish lo hace quien termine primero.

---

## Notes

- `[P]` = funciones independientes en el mismo archivo o archivos distintos. No implica concurrencia real, sino disjunción lógica.
- `[Story]` mapea cada task a su user story para trazabilidad.
- **Drift documentado**: T010 actualiza un test pre-existente que la spec no listó (ver §"Drift descubierto" arriba).
- Verificar que cada test nuevo falla antes de implementar (TDD ligero — los tests de Phase 3/4/5 deberían fallar mientras la lógica de US1/US2 no esté presente).
- Commit incremental: tras cada checkpoint (cierre de phase) si el usuario lo pide.
- Evitar: mezclar implementación de US1 y US2 en el mismo commit, refactores no solicitados, cambios fuera de los 2 archivos especificados.
- Spec 006 (doc reconciliation) y modificaciones a `intent_router.py`/`websocket_server.py` de GB están **fuera de alcance** (Out of Scope §1, §2 de spec.md).
