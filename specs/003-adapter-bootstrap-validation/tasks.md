# Tasks: Validación de Integridad del Adapter en Bootstrap

**Input**: Design documents from `specs/003-adapter-bootstrap-validation/`
**Prerequisites**: plan.md ✅ | spec.md ✅ | research.md ✅ | contracts/ ✅ | quickstart.md ✅

**Organización**: Tareas agrupadas por User Story para implementación y testing independiente.
**Tests**: Incluidos explícitamente — spec requiere cobertura de cada path de fallo y verificación del orden de logs.

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Paralelizable (archivos distintos, sin dependencias pendientes)
- **[Story]**: User Story correspondiente (US1–US4)
- Todos los paths son relativos a la raíz del repositorio

---

## Phase 1: Setup (Preparación del módulo)

**Purpose**: Agregar imports a nivel de módulo que la implementación y los mocks requieren. Sin estos imports a nivel de módulo, `patch("intent_classifier_adapter.embed_batch")` no funcionará.

- [x] T001 Añadir `import json` y `from intent_router.embedder import embed_batch` a nivel de módulo en `src/intent_classifier_adapter.py` (después de los imports existentes, antes de `RouterResult`)

**Checkpoint**: El módulo importa correctamente sin errores. Los imports existentes y `classify_intent` no cambian.

---

## Phase 2: Foundational (Jerarquía de excepciones)

**Purpose**: Definir las clases de excepción y la constante de versiones soportadas. **Bloquea todas las User Stories** — ningún test puede escribirse sin estas clases.

- [x] T002 Definir `SUPPORTED_BUNDLE_VERSIONS: frozenset[int] = frozenset({1})` y las 4 clases de excepción (`AdapterBootstrapError`, `UnsupportedBundleVersionError`, `BundleIntegrityError`, `EmbedderDimensionMismatchError`) en `src/intent_classifier_adapter.py`, entre el bloque de imports (T001) y la definición de `RouterResult`
- [x] T003 Añadir fixture `valid_bundle_dir(tmp_path)` en `tests/test_intent_classifier_adapter.py` que crea `metadata.json` con `version: 1`, `classes: ["intent_0", ..., "intent_6"]`, `threshold: 0.4`, `margin: 0.2` — usada por los tests de US1 a US4

**Checkpoint**: `from intent_classifier_adapter import AdapterBootstrapError, UnsupportedBundleVersionError, BundleIntegrityError, EmbedderDimensionMismatchError` funciona. Las 4 clases son importables. Fixture `valid_bundle_dir` disponible para todos los tests. `RouterResult` y `IntentClassifierAdapter` permanecen byte-idénticos a v1.1.0.

---

## Phase 3: User Story 1 — Versión de bundle no soportada (Priority: P1) 🎯 MVP

**Goal**: El adapter rechaza en `__init__` un bundle con `metadata["version"]` fuera de `SUPPORTED_BUNDLE_VERSIONS`, levantando `UnsupportedBundleVersionError` antes del log `model_load_success`.

**Independent Test**: `pytest tests/test_intent_classifier_adapter.py::test_unsupported_bundle_version -v`

### Tests para US1

> **Escribir y verificar que fallan ANTES de implementar T005**

- [x] T004 [US1] Añadir `test_unsupported_bundle_version` en `tests/test_intent_classifier_adapter.py`: crea `metadata.json` con `{"version": 99, "classes": [...], "threshold": 0.4, "margin": 0.2}` en `tmp_path`; mockea `IntentClassifier` con `clf.classes_` configurado; usa `structlog.testing.capture_logs()`; verifica `pytest.raises(UnsupportedBundleVersionError) as exc_info` y que `str(exc_info.value)` contiene `"99"` (versión leída) y `"[1]"` (versiones soportadas); verifica que `model_load_success` no está en los eventos capturados

### Implementación de US1

- [x] T005 [US1] Implementar Validación 1 en `IntentClassifierAdapter.__init__` en `src/intent_classifier_adapter.py`: leer `metadata.json` desde `bundle_dir` con `json.loads(...)`, obtener `version = metadata.get("version")`, levantar `UnsupportedBundleVersionError` si `version not in SUPPORTED_BUNDLE_VERSIONS` (insertar después de `self.classifier.load(bundle_dir)`, antes del log `model_load_success`)

**Checkpoint**: `test_unsupported_bundle_version` pasa. Bundle con `version: 99` (int) levanta `UnsupportedBundleVersionError`. Bundle con `version: 1` continúa sin excepción. Todos los tests previos de `classify_intent` siguen pasando.

---

## Phase 4: User Story 2 — Inconsistencia de clases detectada (Priority: P1)

**Goal**: El adapter rechaza en `__init__` un bundle donde `metadata["classes"]` no coincide exactamente (como conjunto) con `clf.classes_`, levantando `BundleIntegrityError` antes del log `model_load_success`.

**Independent Test**: `pytest tests/test_intent_classifier_adapter.py::test_bundle_integrity_error -v`

### Tests para US2

> **Escribir y verificar que fallan ANTES de implementar T007**

- [x] T006 [US2] Añadir `test_bundle_integrity_error` en `tests/test_intent_classifier_adapter.py`: usa `valid_bundle_dir(tmp_path)` con `version: 1` pero `classes: ["a", "b", "extra"]`; configura mock con `instance.clf.classes_ = ["a", "b"]`; usa `capture_logs()`; verifica `pytest.raises(BundleIntegrityError) as exc_info` y que `str(exc_info.value)` contiene los conteos (`"3"`, `"2"`) y la clase diferente (`"extra"`); verifica ausencia de `model_load_success` en logs

### Implementación de US2

- [x] T007 [US2] Implementar Validación 2 en `IntentClassifierAdapter.__init__` en `src/intent_classifier_adapter.py`: comparar `set(metadata.get("classes", []))` con `set(self.classifier.clf.classes_)`; si difieren, calcular `symmetric_difference` y levantar `BundleIntegrityError` con conteos y diff (insertar después de Validación 1)

**Checkpoint**: `test_bundle_integrity_error` pasa. `metadata.classes = ["a","b","extra"]` vs `clf.classes_ = ["a","b"]` levanta `BundleIntegrityError`. Clases coincidentes no levantan excepción. Tests de US1 y previos siguen pasando.

---

## Phase 5: User Story 3 — Dimensión de embeddings incompatible (Priority: P1)

**Goal**: El adapter rechaza en `__init__` cuando el ONNX emite embeddings de dimensión distinta a la esperada por el LogReg, levantando `EmbedderDimensionMismatchError` antes del log `model_load_success`.

**Independent Test**: `pytest tests/test_intent_classifier_adapter.py::test_embedder_dimension_mismatch -v`

### Tests para US3

> **Escribir y verificar que fallan ANTES de implementar T009**

- [x] T008 [US3] Añadir `test_embedder_dimension_mismatch` en `tests/test_intent_classifier_adapter.py`: usa `valid_bundle_dir(tmp_path)` con clases coincidentes; configura mock con `instance.clf.n_features_in_ = 1100` y `instance.tfidf.transform.return_value` de shape `(1, 100)` (expected=1000); mockea `embed_batch` para retornar array de shape `(1, 512)` (observed=512); usa `capture_logs()`; verifica `pytest.raises(EmbedderDimensionMismatchError) as exc_info` y que `str(exc_info.value)` contiene `"512"` (observed), `"1000"` (expected) y el path del bundle; verifica ausencia de `model_load_success` en logs

### Implementación de US3

- [x] T009 [US3] Implementar Validación 3 en `IntentClassifierAdapter.__init__` en `src/intent_classifier_adapter.py`: llamar `embed_batch(["test"], self.classifier.tokenizer, self.classifier.session)`; calcular `observed_dim = emb.shape[1]` y `expected_dim = self.classifier.clf.n_features_in_ - self.classifier.tfidf.transform(["test"]).shape[1]`; si difieren, levantar `EmbedderDimensionMismatchError` con dims, paths y acción sugerida (insertar después de Validación 2)

**Checkpoint**: `test_embedder_dimension_mismatch` pasa. Dimensión observada ≠ esperada levanta `EmbedderDimensionMismatchError`. Dimensiones iguales continúan sin excepción. Tests de US1, US2 y previos siguen pasando.

---

## Phase 6: User Story 4 — Happy path (Priority: P1)

**Goal**: Cuando bundle y ONNX son íntegros, `__init__` completa sin excepción, emite `model_load_success` exactamente una vez, y `classify_intent` funciona con normalidad.

**Independent Test**: `pytest tests/test_intent_classifier_adapter.py::test_bootstrap_happy_path -v`

### Tests para US4

- [x] T010 [US4] Añadir `test_bootstrap_happy_path` en `tests/test_intent_classifier_adapter.py`: usa `valid_bundle_dir(tmp_path)` con `version: 1` y `classes` coincidentes con `clf.classes_`; mockea `embed_batch` para retornar array de shape `(1, 1024)` coherente con `clf.n_features_in_`; usa `capture_logs()`; verifica que `__init__` no levanta excepción, que exactamente un evento `model_load_success` aparece en los logs, y que `bool(adapter) is True`
- [ ] T011 [P] [US4] Ejecutar suite completa de tests del adapter y verificar que ningún test previo regresa: `pytest tests/test_intent_classifier_adapter.py -v` — todos deben pasar (Plano 3 byte-idéntico)

**Checkpoint**: Suite completa del adapter pasa. `test_bootstrap_happy_path` verifica el happy path. Cero regresiones en tests de `classify_intent` y `RouterResult`.

---

## Phase 7: Polish & Cross-Cutting

**Purpose**: Documentación y contrato canónico.

- [ ] T012 [P] Actualizar `docs/CORTEX_FUNCIONAMIENTO.md` sección de carga de modelos (línea ~49 y área relevante): añadir párrafo que describa las tres validaciones de integridad ejecutadas en bootstrap — versión, clases y dimensión — y los tres tipos de excepción que se propagan si alguna falla
- [ ] T013 [P] Verificar que `specs/003-adapter-bootstrap-validation/contracts/classifier-contract.md` (v1.2.0) está completo y coherente con la implementación final; añadir nota en el archivo indicando que reemplaza al de `specs/002-adapter-split-paths/contracts/classifier-contract.md`

**Checkpoint**: `docs/CORTEX_FUNCIONAMIENTO.md` refleja el comportamiento de bootstrap v1.2.0. El contrato v1.2.0 es el canónico de referencia para esta feature.

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: Sin dependencias — comenzar aquí
- **Foundational (Phase 2)**: Depende de Phase 1 — **bloquea todas las User Stories**
- **US1 (Phase 3)**: Depende de Phase 2 (incluye T003)
- **US2 (Phase 4)**: Depende de Phase 2 (incluye T003); paralelo a US1 y US3
- **US3 (Phase 5)**: Depende de Phase 2 (incluye T003); paralelo a US1 y US2
- **US4 (Phase 6)**: Depende de Phase 3+4+5 (las tres validaciones deben estar implementadas para el happy path completo)
- **Polish (Phase 7)**: Depende de Phase 6 (implementación completa)

### Dependencias entre tareas

```
T001 → T002 → T003 → T004 → T005 (US1)
                     T006 → T007 (US2, paralelo a US1 post-T003)
                     T008 → T009 (US3, paralelo a US1/US2 post-T003)
T005 + T007 + T009 → T010 → T011 (US4)
T011 → T012 [P], T013 [P]
```

### Oportunidades de paralelismo

- **US1, US2, US3 pueden implementarse en paralelo** una vez completado T002 (Foundational)
- T012 y T013 son independientes entre sí (archivos distintos)
- T004 y T008 son independientes (tests en distintas funciones del mismo archivo)

---

## Parallel Example: US1 + US2 + US3 en paralelo

```bash
# Una vez completadas Phase 1 y Phase 2 (incluyendo T003 — fixture compartida):

# Desarrollador A — US1:
Task: "T004 test_unsupported_bundle_version en tests/test_intent_classifier_adapter.py"
Task: "T005 Validación 1 en src/intent_classifier_adapter.py"

# Desarrollador B — US2 (paralelo a A):
Task: "T006 test_bundle_integrity_error en tests/test_intent_classifier_adapter.py"
Task: "T007 Validación 2 en src/intent_classifier_adapter.py"

# Desarrollador C — US3 (paralelo a A y B):
Task: "T008 test_embedder_dimension_mismatch en tests/test_intent_classifier_adapter.py"
Task: "T009 Validación 3 en src/intent_classifier_adapter.py"
```

---

## Implementation Strategy

### MVP (US1 únicamente)

1. Completar Phase 1: Setup (T001)
2. Completar Phase 2: Foundational (T002)
3. Completar Phase 3: US1 (T003–T005)
4. **VALIDAR**: `pytest tests/test_intent_classifier_adapter.py -v`
5. El adapter ya protege contra bundles con versión incompatible

### Entrega incremental

1. Phase 1 + Phase 2 → Excepciones disponibles para import
2. Phase 3 → Protección contra versión incompatible ✓
3. Phase 4 → Protección contra clases inconsistentes ✓
4. Phase 5 → Protección contra ONNX incompatible ✓
5. Phase 6 → Happy path verificado, suite completa pasa ✓
6. Phase 7 → Docs y contrato actualizados ✓

---

## Notes

- Toda la implementación cabe en un solo archivo (`src/intent_classifier_adapter.py`) — cambio quirúrgico
- Los tests usan `tmp_path` de pytest para `metadata.json` — no dependen del filesystem real
- `structlog.testing.capture_logs()` es el mecanismo para verificar el orden de logs
- `patch("intent_classifier_adapter.embed_batch")` requiere que T001 esté completo (import a nivel de módulo)
- El mock de `IntentClassifier` ya está establecido en el test existente — extender el patrón, no reemplazarlo
- Verificar que `METADATA_VERSION = 1` (int) en `classifier.py` al configurar los mocks de tests
