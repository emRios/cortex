# Tasks: Configuración de Rutas del Adapter por Variables de Entorno

**Input**: Design documents from `specs/004-env-config-paths/`
**Prerequisites**: plan.md ✓, spec.md ✓, research.md ✓, contracts/classifier-contract.md ✓

---

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Puede correr en paralelo (archivos distintos, sin dependencias incompletas)
- **[Story]**: US1, US2, US3, US4 — según user story del spec
- Paths exactos en cada descripción

---

## Phase 1: Fundacional (Blocking Prerequisites)

**Propósito**: Cambios compartidos que ALL las user stories P1 requieren. DEBEN completarse antes de escribir cualquier test.

**Archivos**: `src/intent_router/config.py`, `src/intent_classifier_adapter.py`

- [x] T001 [P] Agregar `import os` y actualizar `MODEL_DIR` en `src/intent_router/config.py` para resolverse desde `CORTEX_ONNX_DIR` con fallback `/opt/models/bge-m3-onnx` usando `Path(os.environ.get("CORTEX_ONNX_DIR") or "/opt/models/bge-m3-onnx")`
- [x] T002 [P] Agregar `MissingBundleConfigurationError(AdapterBootstrapError)` a la jerarquía de excepciones en `src/intent_classifier_adapter.py` (después de `EmbedderDimensionMismatchError`)
- [x] T003 Cambiar `bundle_dir` de obligatorio a `Optional[str | Path] = None` en `__init__` de `IntentClassifierAdapter` en `src/intent_classifier_adapter.py` y agregar lógica de resolución `os.environ.get("CORTEX_BUNDLE_DIR") or ""` con `raise MissingBundleConfigurationError` si no está configurado (depende de T002)

**Checkpoint**: T001, T002 pueden correr en paralelo. T003 depende de T002. Después de T003, el adapter resuelve rutas desde variables de entorno y lanza el error correcto.

---

## Phase 2: User Story 1 — Configuración por variable de entorno (Priority: P1) 🎯 MVP

**Goal**: Instanciar `IntentClassifierAdapter()` sin argumentos, con variables de entorno definidas, arranca correctamente.

**Independent Test**: Con `CORTEX_BUNDLE_DIR` y `CORTEX_ONNX_DIR` definidas, `IntentClassifierAdapter()` carga y `adapter.bundle_dir` / `adapter.onnx_dir` reflejan los valores de las variables de entorno.

- [x] T004 [P] [US1] Agregar test `test_bundle_dir_from_env` en `tests/test_intent_classifier_adapter.py`: usa `monkeypatch.setenv("CORTEX_BUNDLE_DIR", str(valid_bundle_dir))`, instancia sin args, verifica que `adapter.bundle_dir` coincide con el valor de entorno
- [x] T005 [P] [US1] Agregar test `test_onnx_dir_from_env` en `tests/test_intent_classifier_adapter.py`: usa `monkeypatch.setattr("intent_classifier_adapter.MODEL_DIR", Path("/test/onnx"))`, instancia con `bundle_dir=str(valid_bundle_dir)`, verifica que `adapter.onnx_dir` es `/test/onnx`

**Checkpoint**: US1 cubierta — env var es el mecanismo de configuración operacional.

---

## Phase 3: User Story 2 — Parámetro explícito toma precedencia (Priority: P1)

**Goal**: Con `CORTEX_BUNDLE_DIR` definida en entorno, un `bundle_dir` explícito en el constructor gana sobre la variable de entorno.

**Independent Test**: Con `CORTEX_BUNDLE_DIR=/env/path`, instanciar `IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))` y verificar que `adapter.bundle_dir` es el path explícito, no `/env/path`.

- [x] T006 [US2] Agregar test `test_explicit_bundle_dir_wins_over_env` en `tests/test_intent_classifier_adapter.py`: `monkeypatch.setenv("CORTEX_BUNDLE_DIR", "/from/env")`, instancia con `bundle_dir=str(valid_bundle_dir)`, verifica que `adapter.bundle_dir == str(valid_bundle_dir)` (no `/from/env`)

**Checkpoint**: US2 cubierta — precedencia parámetro > env verificada.

---

## Phase 4: User Story 3 — Error claro cuando bundle_dir no configurado (Priority: P1)

**Goal**: Sin parámetro ni variable de entorno, `IntentClassifierAdapter()` lanza `MissingBundleConfigurationError` con mensaje accionable antes de tocar el filesystem.

**Independent Test**: Sin `CORTEX_BUNDLE_DIR` en entorno y sin `bundle_dir` explícito, se levanta `MissingBundleConfigurationError`. Con `CORTEX_BUNDLE_DIR=""` (vacío), mismo resultado.

- [x] T007 [P] [US3] Actualizar test `test_init_requires_bundle_dir` en `tests/test_intent_classifier_adapter.py`: agregar `monkeypatch` al fixture, `monkeypatch.delenv("CORTEX_BUNDLE_DIR", raising=False)`, cambiar `pytest.raises(TypeError)` → `pytest.raises(MissingBundleConfigurationError)` con import de la excepción
- [x] T008 [P] [US3] Agregar test `test_empty_env_raises_missing_error` en `tests/test_intent_classifier_adapter.py`: `monkeypatch.setenv("CORTEX_BUNDLE_DIR", "")`, verifica que `IntentClassifierAdapter()` lanza `MissingBundleConfigurationError`

**Checkpoint**: US3 cubierta — todos los casos de error accionable verificados.

---

## Phase 5: User Story 4 — Documentación operacional (Priority: P2)

**Goal**: Equipo de Ops puede consultar la documentación y configurar el adapter sin mirar el código fuente.

**Independent Test**: `docs/CORTEX_FUNCIONAMIENTO.md` tiene tabla de precedencia. `docs/PROMPT_INTEGRACION_GB.md` refleja `bundle_dir` como opcional. `docs/PLAN_INTEGRACION_GB_COLD_START.md` no tiene paths hardcodeados en config del intent_classifier.

- [x] T009 [P] [US4] Agregar subsección "Configuración por ambiente" en `docs/CORTEX_FUNCIONAMIENTO.md` con tabla de precedencia (parámetro > `CORTEX_BUNDLE_DIR` / `CORTEX_ONNX_DIR` > fallback), descripción de `MissingBundleConfigurationError`, y ejemplos de configuración Docker/systemd
- [x] T010 [P] [US4] Actualizar `docs/PROMPT_INTEGRACION_GB.md`: sección del constructor (línea ~112) para reflejar `bundle_dir: str | Path | None = None`, actualizar el ejemplo de instanciación en `main.py` para mostrar uso con variables de entorno
- [x] T011 [P] [US4] Actualizar `docs/PLAN_INTEGRACION_GB_COLD_START.md`: el bloque de config `intent_classifier` (línea ~108) debe referenciar `CORTEX_BUNDLE_DIR` como mecanismo de configuración en lugar de solo `bundle_path` hardcodeado
- [x] T012 [P] [US4] Marcar `specs/003-adapter-bootstrap-validation/contracts/classifier-contract.md` como obsoleto (v1.2.0 → reemplazado por v1.3.0 en `specs/004-env-config-paths/contracts/classifier-contract.md`), siguiendo el mismo patrón que v1.1.0 fue marcado obsoleto

**Checkpoint**: US4 cubierta — documentación operacional completa y sin paths hardcodeados.

---

## Phase Final: Verificación y Polish

**Propósito**: Confirmar que todos los tests pasan (SC-003: 37+ tests sin regresiones) y que la feature cumple SC-001 a SC-005.

- [x] T013 Ejecutar suite completa `pytest tests/test_intent_classifier_adapter.py -v` y verificar que todos los tests pasan (incluyendo los 4 tests nuevos y el test actualizado) — resultado: 41/41 ✅
- [x] T014 [P] Verificar que los imports de `MissingBundleConfigurationError` en el test file están completos y consistentes con los de las otras excepciones de bootstrap

---

## Dependencies & Execution Order

### Phase Dependencies

- **Fase 1 (Fundacional)**: Sin dependencias externas — empieza aquí. T001 y T002 en paralelo; T003 depende de T002.
- **Fases 2, 3, 4 (US1, US2, US3)**: Dependen de que Fase 1 esté completa. Los tests de US1-US3 son independientes entre sí (todos editan el mismo archivo de tests, pero cada test es una adición discreta).
- **Fase 5 (US4 — docs)**: Puede correr en paralelo con Fases 2-4 (archivos distintos).
- **Fase Final**: Depende de todas las fases anteriores.

### User Story Dependencies

- **US1 (P1)**: Depende de T003 (bundle_dir resolución) y T001 (MODEL_DIR config)
- **US2 (P1)**: Depende de T003 (bundle_dir resolución)
- **US3 (P1)**: Depende de T002 (excepción) y T003 (lógica de raise)
- **US4 (P2)**: Independiente del código; puede empezar después de confirmar el diseño en Fase 1

### Parallel Opportunities

- T001 ‖ T002 (archivos distintos: `config.py` vs `adapter.py`)
- T004 ‖ T005 (tests independientes del mismo test file, añaden funciones distintas)
- T007 ‖ T008 (idem)
- T009 ‖ T010 ‖ T011 ‖ T012 (todos en archivos distintos)

---

## Parallel Example: Fase 1 (Fundacional)

```text
# En paralelo (archivos distintos):
T001 — config.py: MODEL_DIR desde CORTEX_ONNX_DIR
T002 — adapter.py: MissingBundleConfigurationError

# Secuencial (T003 depende de T002):
T003 — adapter.py: bundle_dir opcional + resolución
```

---

## Implementation Strategy

### MVP Mínimo (US1 + US2 + US3 — todas P1)

1. Completar Fase 1 (T001, T002, T003)
2. Completar Fases 2, 3, 4 (T004–T008)
3. Verificar tests (T013, T014)
4. **STOP y VALIDAR**: `pytest tests/test_intent_classifier_adapter.py -v` — todos pasan
5. Continuar con US4 (docs) si aplica

### Entrega completa (US1–US4)

1. Fase 1 → Fases 2–4 en paralelo con Fase 5 → Fase Final
2. Cada US es testeable independientemente al completarse su fase

---

## Notes

- T001 y T002 pueden ejecutarse en cualquier orden entre sí — archivos distintos
- T003 DEBE ir después de T002 (necesita que `MissingBundleConfigurationError` exista)
- Los tests de US1–US3 (T004–T008) son adiciones al mismo archivo de tests; ejecutarlos secuencialmente es lo más simple
- Los tests de US4 (T009–T012) son ediciones de docs — todos en archivos distintos, totalmente paralelos
- T013 corre el conjunto completo: confirma que los 37 tests existentes más los 4-5 nuevos pasan (resultado: 41/41)
- `monkeypatch` es el fixture de pytest para aislar variables de entorno — ya disponible en el test file existente
- **Nota de implementación**: `onnx_dir` también se resolvió en el cuerpo de `__init__` (no como default) para que `monkeypatch.setattr` sobre `MODEL_DIR` funcione correctamente en tests
