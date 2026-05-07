---

description: "Tasks de implementación para Separar rutas del IntentClassifierAdapter (bundle_dir + onnx_dir)"
---

# Tasks: Separar rutas del IntentClassifierAdapter (bundle_dir + onnx_dir)

**Input**: Diseño en `specs/002-adapter-split-paths/`
**Prerequisites**: [plan.md](./plan.md), [spec.md](./spec.md), [research.md](./research.md), [contracts/classifier-contract.md](./contracts/classifier-contract.md), [quickstart.md](./quickstart.md)

**Tests**: SÍ se incluyen tareas de tests. La spec lo exige explícitamente (FR-009, FR-010, SC-001, SC-005, SC-006). Toda regresión runtime se verifica re-corriendo la suite v1.0.0 sin modificar aserciones.

**Organization**: Tareas agrupadas por user story para implementación incremental e independiente. La MVP es US1 (P1).

## Format: `[ID] [P?] [Story] Description`

- **[P]**: paralelizable (distintos archivos, sin dependencias bloqueantes).
- **[Story]**: a qué user story pertenece (US1–US4 de [spec.md](./spec.md)).
- Cada tarea incluye paths absolutos al archivo y, cuando aplica, números de línea.

## Path Conventions

Single project. Código en `src/`, tests en `tests/`, docs en `docs/`, specs en `specs/`. Working directory: `/mnt/c/Users/GESTION/Documents/proyectos/cortex/`.

---

## Phase 1: Setup

**Purpose**: confirmar baseline antes de tocar código.

- [X] T001 Confirmar que la suite v1.0.0 pasa en limpio en la branch `002-adapter-split-paths`: ejecutar `pytest tests/test_intent_classifier_adapter.py -v` y verificar que todos los tests pasan. Es el baseline contra el que se compara después de Phase 3.

---

## Phase 2: Foundational

**Purpose**: ninguna — esta feature no introduce infraestructura compartida ni entidades nuevas. Phase 2 está vacía intencionalmente.

> Justificación documentada en [`data-model.md`](./data-model.md). El cambio del constructor *es* la entrega de US1; no hay tareas que deban ejecutarse antes de las US.

---

## Phase 3: User Story 1 — Ops despliega con paths separados (P1) 🎯 MVP

**Goal**: el adapter acepta `bundle_dir` (obligatorio) y `onnx_dir` (default `MODEL_DIR`) como parámetros explícitos del constructor, sin compat shim para `classifier_dir`.

**Independent Test**: ejecutar el subset `pytest tests/test_intent_classifier_adapter.py -v -k "init_"` tras completar las tareas de esta fase y verificar que pasan: tests T024/T025 existentes (renombrados o conservados como cobertura) + 3 tests nuevos de US1.

### Implementación de US1

- [X] T002 [US1] Modificar el constructor en `src/intent_classifier_adapter.py:91-114`: reemplazar el parámetro `classifier_dir: str = MODEL_DIR` por `bundle_dir: str | Path` (sin default) y `onnx_dir: str | Path = MODEL_DIR`; reemplazar `IntentClassifier(model_dir=classifier_dir, ...)` por `IntentClassifier(model_dir=onnx_dir, ...)`; reemplazar `self.classifier.load(classifier_dir)` por `self.classifier.load(bundle_dir)`; eliminar atributo `self.classifier_dir`; reemplazarlo por `self.bundle_dir = bundle_dir` y `self.onnx_dir = onnx_dir`; actualizar logs `model_load_started` y `model_load_success` para usar `bundle_dir=bundle_dir, onnx_dir=onnx_dir` en lugar de `classifier_dir=classifier_dir`. Sin compat shim ni alias.

- [X] T003 [US1] Migrar las 5 instanciaciones del adapter en `tests/test_intent_classifier_adapter.py` (líneas 64, 197, 206, 529, 554) al nuevo constructor:
  - L64 (`adapter` fixture): `IntentClassifierAdapter(classifier_dir="/fake/path")` → `IntentClassifierAdapter(bundle_dir="/fake/bundle", onnx_dir="/fake/onnx")`.
  - L197 (T024 — propagación de `FileNotFoundError`): `IntentClassifierAdapter(classifier_dir="/missing")` → `IntentClassifierAdapter(bundle_dir="/missing-bundle", onnx_dir="/missing-onnx")`.
  - L206 (T025 — propagación de `RuntimeError`): `IntentClassifierAdapter(classifier_dir="/broken")` → análogo a L197.
  - L529 (T057 — low confidence): `IntentClassifierAdapter(classifier_dir="/fake")` → `IntentClassifierAdapter(bundle_dir="/fake")`.
  - L554 (T058 — confidence boundaries): igual que L529.

- [X] T004 [P] [US1] Añadir test `test_init_with_separate_paths(patched_classifier)` en `tests/test_intent_classifier_adapter.py` (sección Phase 3 o en bloque nuevo "Phase 8 — US1 v1.1.0 constructor"): instancia con `bundle_dir="/srv/bundle"` y `onnx_dir="/opt/models/bge-m3-onnx"`; verifica `bool(adapter) is True`; verifica `patched_classifier.call_args.kwargs["model_dir"] == "/opt/models/bge-m3-onnx"`; verifica `instance.load.assert_called_once_with("/srv/bundle")`. Código de referencia en [quickstart.md sección 4](./quickstart.md).

- [X] T005 [P] [US1] Añadir test `test_init_with_only_bundle_dir_uses_model_dir_default(patched_classifier)` en `tests/test_intent_classifier_adapter.py`: instancia con `bundle_dir="/srv/bundle"` (sin `onnx_dir`); importa `MODEL_DIR` de `intent_router.config`; verifica `patched_classifier.call_args.kwargs["model_dir"] == MODEL_DIR`. Código de referencia en [quickstart.md sección 4](./quickstart.md).

- [X] T006 [P] [US1] Añadir test `test_init_requires_bundle_dir()` en `tests/test_intent_classifier_adapter.py`: invoca `IntentClassifierAdapter()` sin argumentos dentro de `pytest.raises(TypeError)`; sin fixture `patched_classifier` (el `TypeError` ocurre antes de tocar `IntentClassifier`). Código de referencia en [quickstart.md sección 4](./quickstart.md).

**Checkpoint**: corriendo `pytest tests/test_intent_classifier_adapter.py -v -k "init_"` los 3 tests nuevos (`test_init_with_separate_paths`, `test_init_with_only_bundle_dir_uses_model_dir_default`, `test_init_requires_bundle_dir`) pasan, y los tests T024/T025 reciclados también. SC-001 y SC-005 satisfechos.

---

## Phase 4: User Story 2 — GoldenBridge sigue invocando el adapter sin tocar el flujo de turno (P1)

**Goal**: la firma de `classify_intent()` y la estructura de `RouterResult` permanecen byte-idénticas a v1.0.0; los tests de comportamiento runtime existentes pasan sin modificar aserciones.

**Independent Test**: correr `pytest tests/test_intent_classifier_adapter.py -v -k "us1 or us2 or us3 or us4 or fr014 or non_ascii or very_long or low_confidence or boundaries"` y verificar 100% pass sin haber tocado ninguna de sus aserciones (sólo se actualizó la fixture `adapter` en T003).

### Implementación de US2

- [X] T007 [US2] Ejecutar `pytest tests/test_intent_classifier_adapter.py -v` completo tras T002+T003 y confirmar que **todas** las pruebas Phase 3–7 (T009–T058) pasan sin modificación alguna en sus assertions. Si alguna falla por algo más allá de la migración de fixture, abrir clarificación: la spec exige que el comportamiento runtime sea idéntico (FR-005, FR-006, SC-003).

- [X] T008 [US2] Verificar manualmente SC-002 (firma byte-idéntica): ejecutar `python -c "import inspect; from intent_classifier_adapter import IntentClassifierAdapter; print(inspect.signature(IntentClassifierAdapter.classify_intent))"`. La salida debe ser idéntica a:

  ```
  (self, transcript: str, current_state: str, transitions: Dict[str, str], state_objective: str = '', agent_last_message: str = '', system_prompt_modifier: str = '', extract_fields: Optional[List[Dict[str, Any]]] = None, intent_descriptions: Optional[Dict[str, str]] = None) -> RouterResult
  ```

  Cualquier divergencia indica que T002 tocó algo más allá del constructor — corregir antes de avanzar.

**Checkpoint**: T007 + T008 OK ⇒ contrato runtime con GB invariante. SC-002, SC-003 satisfechos. La drop-in property con GB se mantiene.

---

## Phase 5: User Story 3 — Falla rápido y diferenciado (P1)

**Goal**: instanciar con `bundle_dir` o `onnx_dir` inválido propaga la excepción nativa, identificable por el punto del bootstrap donde rompe (constructor de `IntentClassifier` vs `.load()`).

**Independent Test**: correr `pytest tests/test_intent_classifier_adapter.py -v -k "propagates_when"` y verificar que los 2 tests nuevos pasan, cada uno verificando `assert_called` / `assert_not_called` en el método correcto del mock.

### Implementación de US3

- [X] T009 [P] [US3] Añadir test `test_init_propagates_when_onnx_dir_invalid(patched_classifier)` en `tests/test_intent_classifier_adapter.py`: configura `patched_classifier.side_effect = FileNotFoundError("model.onnx not found")`; instancia con `bundle_dir="/whatever", onnx_dir="/missing-onnx"` dentro de `pytest.raises(FileNotFoundError)`; verifica `patched_classifier.return_value.load.assert_not_called()` (la excepción ocurrió en el constructor, antes de `.load()`). Código de referencia en [quickstart.md sección 3](./quickstart.md).

- [X] T010 [P] [US3] Añadir test `test_init_propagates_when_bundle_dir_invalid(patched_classifier)` en `tests/test_intent_classifier_adapter.py`: configura `patched_classifier.return_value.load.side_effect = FileNotFoundError("tfidf.joblib not found")`; instancia con `bundle_dir="/missing-bundle", onnx_dir="/whatever"` dentro de `pytest.raises(FileNotFoundError)`; verifica `patched_classifier.assert_called_once()` y que `call_args.kwargs.get("model_dir") == "/whatever"`; verifica `patched_classifier.return_value.load.assert_called_once_with("/missing-bundle")`. Código de referencia en [quickstart.md sección 3](./quickstart.md).

**Checkpoint**: SC-006 satisfecho. La diferenciación queda probada por *en qué método del mock raisea*, no por contenido del mensaje. Cumple la Assumption de la spec ("validación específica por directorio NO requiere catchear y re-lanzar excepciones") y Constitution Principio X.

---

## Phase 6: User Story 4 — Auditor lee el contrato y entiende v1.0.0 → v1.1.0 (P2)

**Goal**: el contrato canónico `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` está en versión 1.1.0 con changelog y nota de migración; spec 001 tiene un cross-ref a spec 002; las docs operativas reflejan la nueva nomenclatura.

**Independent Test**: leer el contrato actualizado y validar que un revisor encuentra la versión, el changelog, y el ejemplo de migración. Verificar SC-004 con `grep -n "Versión\|1.1.0\|2026-05-07\|migración" specs/001-intent-classifier-adapter/contracts/classifier-contract.md`.

### Implementación de US4

- [X] T011 [P] [US4] Reemplazar completamente `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` con el contenido íntegro de `specs/002-adapter-split-paths/contracts/classifier-contract.md` (v1.1.0). El archivo destino queda con `**Versión**: 1.1.0`, sección "Versionado" con entrada `1.1.0 (2026-05-07): split classifier_dir → bundle_dir + onnx_dir`, y sección "Compatibilidad" con el bloque de migración. Esto satisface FR-008 y SC-004.

- [X] T012 [P] [US4] Añadir un párrafo de cross-referencia al final de la sección "Notes for Planning Phase" en `specs/001-intent-classifier-adapter/spec.md`, con el siguiente texto:

  > **Actualización 2026-05-07 — Contrato v1.1.0**: el contrato `classifier-contract.md` se ha bumpeado a v1.1.0 mediante `specs/002-adapter-split-paths/`. El cambio separa el constructor en `bundle_dir` (obligatorio) y `onnx_dir` (default `MODEL_DIR`). El contrato runtime con GoldenBridge (`classify_intent` + `RouterResult`) permanece invariante. Los artefactos de implementación de spec 001 (quickstart, research, plan, tasks) se mantienen como record histórico de v1.0.0; la fuente de verdad operativa para callers nuevos es la spec 002.

  No reescribir otras secciones de `spec.md`. No alterar `quickstart.md`, `research.md`, `plan.md` ni `tasks.md` de spec 001.

- [X] T013 [P] [US4] Actualizar `docs/PROMPT_INTEGRACION_GB.md`:
  - Línea 112 (signature del constructor en el snippet): cambiar `classifier_dir: str = MODEL_DIR,` por dos líneas: `bundle_dir: str | Path,` y `onnx_dir: str | Path = MODEL_DIR,` (en orden, manteniendo `threshold` y `margin` debajo).
  - Línea 116 (comentario explicativo): cambiar `# Carga IntentClassifier desde classifier_dir` por `# Carga ONNX desde onnx_dir y bundle (tfidf+logreg+metadata) desde bundle_dir`.
  - Línea 195 (snippet de instanciación): cambiar `classifier_dir=config["intent_classifier"]["bundle_path"],` por `bundle_dir=config["intent_classifier"]["bundle_path"],` (y opcionalmente añadir línea `onnx_dir=config["intent_classifier"].get("onnx_path", MODEL_DIR),`).

- [X] T014 [P] [US4] Actualizar `docs/PLAN_INTEGRACION_GB_COLD_START.md`:
  - Línea 90 (snippet de instanciación): cambiar `classifier_dir=classifier_config["bundle_path"],` por `bundle_dir=classifier_config["bundle_path"],` (preservando indentación del bloque).
  - Si en el mismo bloque (líneas 88–92) hay otras referencias a `classifier_dir`, actualizarlas con la misma lógica.

**Checkpoint**: SC-004 satisfecho. El contrato canónico expone v1.1.0 con changelog y migración; spec 001 referencia spec 002 explícitamente; las dos docs operativas (`PROMPT_INTEGRACION_GB.md`, `PLAN_INTEGRACION_GB_COLD_START.md`) están alineadas. La auditoría documental queda cerrada.

---

## Phase 7: Polish & Cross-Cutting Concerns

**Purpose**: verificaciones finales que cubren múltiples user stories.

- [X] T015 Verificar SC-007 ejecutando `grep -rn "classifier_dir" src/ tests/ --exclude-dir=__pycache__`. La salida debe ser **vacía** (cero líneas). Si aparece alguna referencia residual, eliminarla.

- [X] T016 Verificar SC-007 extendido ejecutando `grep -rn "classifier_dir" docs/ --exclude-dir=__pycache__`. Sólo se aceptan apariciones dentro del **changelog del contrato v1.1.0** (línea de migración) y dentro de **spec 002 (sección Edge Cases / FR-002 / SC-007)**. Cualquier otra mención (snippets en `docs/PROMPT_INTEGRACION_GB.md`, `docs/PLAN_INTEGRACION_GB_COLD_START.md`) debe haber desaparecido tras T013/T014.

- [X] T017 Ejecutar la suite completa una última vez: `pytest tests/test_intent_classifier_adapter.py -v --tb=short` y confirmar 100% pass. Anotar el conteo final de tests; debe ser ≥ baseline + 5 (los nuevos T004–T006, T009–T010).

- [X] T018 [P] Marcar todos los items pendientes en `specs/002-adapter-split-paths/checklists/requirements.md` como completados (ya están en `[x]`; verificar que sigue siendo el caso tras este sprint).

- [ ] T019 [P] Smoke verification manual en producción/staging (si aplica): instanciar el adapter con `bundle_dir` y `onnx_dir` reales en un Python REPL del servidor; ejecutar `await adapter.classify_intent("hola, voy a pagar mañana", "ESCUCHA_CLIENTE", {})` y verificar que retorna `RouterResult` con `intent`, `confidence` poblados. Reportar latencia. **Pendiente — requiere acceso a staging con ONNX real; no ejecutable desde el entorno de desarrollo de esta sesión.**

---

## Dependencies & Execution Order

### Phase Dependencies

- **Phase 1 (Setup)**: sin dependencias; primer paso.
- **Phase 2 (Foundational)**: vacía; no bloquea.
- **Phase 3 (US1)**: depende de Phase 1 (baseline confirmado). T002 es prerequisito de T003 (T003 mueve fixtures que asumen el nuevo constructor); T004–T006 dependen de T002 (importan el nuevo constructor). T003 puede paralelizarse con T004–T006 si se trabaja en archivos lógicamente disjuntos, pero dado que las 4 tocan el mismo archivo (`tests/test_intent_classifier_adapter.py`), conviene hacerlas secuenciales para evitar merge conflicts: T002 → T003 → (T004 || T005 || T006).
- **Phase 4 (US2)**: depende de Phase 3 (necesita el nuevo constructor + fixtures migradas). T007 corre toda la suite; T008 verifica firma.
- **Phase 5 (US3)**: depende de T002 (constructor nuevo) y T003 (fixtures migradas). T009 y T010 son paralelizables entre sí (mismo archivo pero secciones distintas; el riesgo de merge es bajo).
- **Phase 6 (US4)**: T011–T014 son **independientes de Phase 3–5** (tocan documentos, no código). Se pueden ejecutar en paralelo con la implementación si se reparte trabajo. Todas las tareas de Phase 6 son `[P]` entre sí (archivos distintos).
- **Phase 7 (Polish)**: depende de todas las anteriores. T015–T017 son secuenciales en lógica pero los comandos en sí son independientes; T018, T019 son paralelizables.

### User Story Dependencies (semánticas)

- **US1 (P1)**: independiente. Es la MVP — su implementación entrega la capacidad core.
- **US2 (P1)**: depende **funcionalmente** de US1 (no se puede verificar la preservación de la firma sin antes haber tocado el constructor). Tareas de US2 son verificación, no implementación nueva.
- **US3 (P1)**: depende funcionalmente de US1 (necesita el nuevo constructor para los caminos de error).
- **US4 (P2)**: independiente del código. Puede empezar en paralelo con US1 una vez fijada la firma del nuevo constructor (que ya está en [contracts/classifier-contract.md](./contracts/classifier-contract.md)).

### Parallel Opportunities

- T011, T012, T013, T014 son **completamente paralelizables**: archivos distintos, sin dependencias.
- Dentro de US1: T004, T005, T006 pueden pensarse como "lotes paralelos" sobre el mismo archivo; en práctica, hacerlas en serie para evitar merges (pero la planificación las marca `[P]` para señalar que un equipo grande podría repartirlas).
- Dentro de US3: T009 y T010 son paralelizables.
- US4 entera (T011–T014) corre en paralelo con US1+US2+US3 si hay capacidad humana.
- T015 y T016 (grep audits) son independientes.

### Within Each User Story

- US1: implementación primero (T002), migración de fixtures inmediata después (T003), tests nuevos al final (T004–T006).
- US2: verificación pura; ningún código nuevo.
- US3: tests nuevos directamente (no hay implementación adicional).
- US4: edición documental; tests no aplican.

---

## Parallel Example: User Story 4 (independiente del código)

```bash
# T011, T012, T013, T014 son archivos completamente disjuntos:
Task: "Reemplazar specs/001/contracts/classifier-contract.md con v1.1.0"
Task: "Añadir párrafo de cross-ref en specs/001/spec.md"
Task: "Actualizar docs/PROMPT_INTEGRACION_GB.md (3 líneas)"
Task: "Actualizar docs/PLAN_INTEGRACION_GB_COLD_START.md (1 línea)"
```

Esto se puede ejecutar concurrentemente con US1 una vez que la signature del constructor está fijada (lo está, en [contracts/classifier-contract.md](./contracts/classifier-contract.md) v1.1.0 de spec 002).

---

## Implementation Strategy

### MVP First (User Story 1 sola)

1. **Phase 1**: T001 (baseline confirmado).
2. **Phase 2**: vacía.
3. **Phase 3 (US1)**: T002 → T003 → (T004, T005, T006). Suite específica de constructor pasa.
4. **Stop & Validate**: ejecutar `pytest tests/test_intent_classifier_adapter.py` completo. Si la regresión runtime se mantiene (T007 implícito), el adapter v1.1.0 ya es funcional.
5. Decidir si continuar con US2/US3 (verificación) y US4 (docs) en este sprint o dejar US4 para un sprint de polish.

### Incremental Delivery

1. Setup → confirmado (T001).
2. US1 → adapter v1.1.0 funcional (MVP).
3. US2 → confirmación de no-regresión (T007, T008).
4. US3 → cobertura de error path (T009, T010).
5. US4 → contrato + docs alineados (T011–T014).
6. Polish → audit final (T015–T019).

### Parallel Team Strategy

Con 2 desarrolladores:

- **Dev A**: Phase 3 (US1: T002–T006) + Phase 5 (US3: T009–T010).
- **Dev B**: Phase 6 (US4: T011–T014) en paralelo con Dev A.
- **Dev A o B (al final)**: Phase 4 (US2: verificación) + Phase 7 (Polish).

---

## Notes

- `[P]` = archivos distintos, sin dependencias bloqueantes.
- `[Story]` mapea cada tarea a su user story para trazabilidad.
- Tests T004–T006 y T009–T010 son **nuevos**; deben fallar antes de T002 (porque el constructor nuevo no existe aún) y pasar después.
- Tests T024/T025 existentes se conservan tras T003 como cobertura **adicional** al nuevo test específico de cada path; no se eliminan.
- Commits sugeridos: uno por checkpoint (al cerrar cada fase) o uno por user story.
- No tocar `src/intent_router/classifier.py`, `src/intent_router/config.py`, ni nada en `src/decision_engine/`. La spec acota explícitamente el scope.
- Si `/speckit-implement` detecta que `IntentClassifier` necesita cambios para soportar la separación, **detenerse y reportar**: la spec asume que la separación natural ya existe (`IntentClassifier(model_dir=...)` carga ONNX; `.load(...)` carga bundle), y eso fue verificado en research.md.
