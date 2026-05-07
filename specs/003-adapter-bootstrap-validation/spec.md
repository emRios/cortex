# Feature Specification: Validación de Integridad del Adapter en Bootstrap

**Feature Branch**: `003-adapter-bootstrap-validation`
**Created**: 2026-05-07
**Status**: Draft
**Source of Truth**: `docs/CORTEX_ACUERDOS.md` | `specs/002-adapter-split-paths/contracts/classifier-contract.md`

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Versión de bundle no soportada rechazada en bootstrap (Priority: P1)

Al arrancar el servidor con un bundle cuyo `metadata.json` declara una versión incompatible con el adapter, el sistema falla en `__init__` con un error tipado y accionable antes de marcarse como listo.

**Por qué esta prioridad**: Sin esta guardia, un bundle de versión incompatible podría cargarse silenciosamente y producir predicciones incorrectas en producción. La falla temprana protege a GoldenBridge de arrancar con un adapter roto.

**Test independiente**: Instanciar `IntentClassifierAdapter` con un bundle cuyo `metadata.json` tiene `version: 99` (int no soportado). Verificar que levanta `UnsupportedBundleVersionError` antes de cualquier `log model_load_success`.

**Acceptance Scenarios**:

1. **Given** un bundle cuyo `metadata.json` tiene `version: 99` (entero fuera de las versiones soportadas), **When** se instancia `IntentClassifierAdapter(bundle_dir=..., onnx_dir=...)`, **Then** se levanta `UnsupportedBundleVersionError` con mensaje que indica la versión leída (99) y las versiones soportadas por el adapter ([1]).

2. **Given** el mismo bundle inválido, **When** falla la validación de versión, **Then** el log `model_load_success` NO se emite (la excepción ocurre antes).

3. **Given** un bundle cuyo `metadata.json` tiene `version: 1` (entero soportado), **When** se instancia el adapter, **Then** la validación de versión pasa sin excepción y el bootstrap continúa.

---

### User Story 2 — Inconsistencia entre metadata.classes y clf.classes_ detectada en bootstrap (Priority: P1)

Al cargar un bundle donde `metadata.json` lista clases que no coinciden exactamente con las clases del `LogisticRegression`, el adapter falla en `__init__` indicando los conteos y diferencias.

**Por qué esta prioridad**: Una discrepancia silenciosa entre las clases del metadata y las del clf produce mapeos de intents incorrectos en tiempo real, afectando todas las llamadas de ese servidor. La detección en bootstrap previene ese daño.

**Test independiente**: Construir un bundle donde `metadata.classes` difiere de `clf.classes_` (ej. una clase extra en metadata). Verificar que `IntentClassifierAdapter.__init__` levanta `BundleIntegrityError` con la información de los conteos y diferencias.

**Acceptance Scenarios**:

1. **Given** un bundle donde `metadata.classes = ["a", "b", "extra"]` pero `clf.classes_ = ["a", "b"]`, **When** se instancia el adapter, **Then** se levanta `BundleIntegrityError` indicando: conteo de clases en metadata (3), conteo en clf (2), y las clases que difieren.

2. **Given** un bundle donde `metadata.classes` y `clf.classes_` son exactamente iguales (mismo contenido, mismo orden), **When** se instancia el adapter, **Then** la validación pasa sin excepción.

3. **Given** el bundle inválido, **When** falla la validación de integridad, **Then** el log `model_load_success` NO se emite.

---

### User Story 3 — Dimensión de embeddings ONNX incompatible con LogReg detectada en bootstrap (Priority: P1)

Al cargar un par bundle/ONNX donde el vector de embedding producido por el modelo ONNX no coincide en dimensiones con las esperadas por el `LogisticRegression`, el adapter falla en `__init__` con un mensaje accionable.

**Por qué esta prioridad**: Una discrepancia de dimensiones entre embedder y clasificador produce errores en runtime en cada turno conversacional. Detectarla en bootstrap permite a Ops corregir la configuración antes de recibir tráfico.

**Test independiente**: Construir o simular un ONNX que emita embeddings de dimensión distinta a la del LogReg entrenado. Verificar que el adapter levanta `EmbedderDimensionMismatchError` con dims observadas, dims esperadas, paths relevantes y acción correctiva sugerida.

**Acceptance Scenarios**:

1. **Given** un ONNX que emite embeddings de dim=512 pero el LogReg fue entrenado con dim=1024, **When** se instancia el adapter, **Then** se levanta `EmbedderDimensionMismatchError` indicando: dim observada (512), dim esperada (1024), path del bundle, path del ONNX, y acción correctiva sugerida.

2. **Given** ONNX y LogReg compatibles (misma dimensión), **When** se instancia el adapter, **Then** la sonda de embeddings pasa sin excepción y el bootstrap concluye con `model_load_success`.

3. **Given** el par incompatible, **When** falla la validación de dimensiones, **Then** el log `model_load_success` NO se emite.

---

### User Story 4 — Bootstrap exitoso cuando bundle y ONNX son íntegros (Priority: P1)

Cuando los tres checks de integridad pasan, el adapter completa `__init__` normalmente y emite `model_load_success` exactamente una vez.

**Por qué esta prioridad**: El happy path debe seguir funcionando. Cualquier regresión en el bootstrap rompe todos los despliegues.

**Test independiente**: Instanciar el adapter con bundle y ONNX válidos y compatibles. Verificar que no se levanta ninguna excepción de integridad, que `model_load_success` se emite, y que `classify_intent()` funciona con normalidad post-init.

**Acceptance Scenarios**:

1. **Given** bundle con versión soportada, `metadata.classes` coincidente con `clf.classes_`, y ONNX compatible en dimensiones, **When** se instancia el adapter, **Then** `__init__` completa sin excepción y el log `model_load_success` se emite exactamente una vez.

2. **Given** el adapter inicializado correctamente, **When** se llama `classify_intent("texto de prueba", ...)`, **Then** retorna un `RouterResult` válido (Plano 3 byte-idéntico, sin cambios).

---

### Edge Cases

- ¿Qué ocurre si `metadata.json` no tiene campo `version`? → Tratado como versión incompatible: levantar `UnsupportedBundleVersionError` indicando que el campo es ausente (`version_read=None`).
- ¿Qué ocurre si `metadata.json` existe pero contiene JSON malformado (truncado, encoding incorrecto)? → `json.JSONDecodeError` propaga sin envolver. No es un error de integridad de bundle sino de corrupción de archivo (Constitution Principio X: fallo explícito sin silent fallback).
- ¿Qué ocurre si el ONNX emite tensor vacío o shape inesperado (ej. [0, 1024])? → `EmbedderDimensionMismatchError` con la shape completa observada.
- ¿Las tres validaciones se ejecutan siempre en orden fijo? → Sí: (1) versión, (2) clases, (3) dimensiones. Un fallo en (1) impide ejecutar (2) y (3).
- ¿Las validaciones se re-ejecutan en runtime? → No. Exactamente una vez en `__init__`.

---

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El adapter DEBE verificar en `__init__`, tras cargar bundle y ONNX, que `metadata.json` contiene un campo `version` cuyo valor está en la lista de versiones soportadas por el adapter.
- **FR-002**: Si la validación de versión falla, el adapter DEBE levantar `UnsupportedBundleVersionError` con un mensaje que indique la versión leída y las versiones soportadas; la excepción DEBE propagarse antes del log `model_load_success`.
- **FR-003**: El adapter DEBE verificar que el conjunto de clases en `metadata.classes` coincide exactamente con `clf.classes_` del `LogisticRegression` cargado (mismo contenido, misma cardinalidad).
- **FR-004**: Si la validación de clases falla, el adapter DEBE levantar `BundleIntegrityError` indicando el conteo de clases en metadata, el conteo en clf, y las diferencias; la excepción DEBE propagarse antes del log `model_load_success`.
- **FR-005**: El adapter DEBE verificar la compatibilidad de dimensiones ejecutando una sonda de embedding (texto dummy) con el ONNX y comparando la dimensión de salida contra `clf.n_features_in_` (o equivalente del LogReg cargado).
- **FR-006**: Si la validación de dimensiones falla, el adapter DEBE levantar `EmbedderDimensionMismatchError` indicando: dim observada, dim esperada, path de `bundle_dir`, path de `onnx_dir`, y una acción correctiva sugerida; la excepción DEBE propagarse antes del log `model_load_success`.
- **FR-007**: Las tres validaciones (versión, clases, dimensiones) DEBEN ejecutarse en ese orden fijo, exactamente una vez, en `__init__`, después de cargar bundle y ONNX y antes del log `model_load_success`.
- **FR-008**: Las tres excepciones (`UnsupportedBundleVersionError`, `BundleIntegrityError`, `EmbedderDimensionMismatchError`) DEBEN definirse en el módulo `intent_classifier_adapter` como clases tipadas (no genéricas). Deben heredar de una clase base común `AdapterBootstrapError`.
- **FR-009**: El método `classify_intent()` y la clase `RouterResult` NO deben modificarse. El Plano 3 permanece byte-idéntico a v1.1.0 (Constitution Principio I).
- **FR-010**: El contrato `classifier-contract.md` DEBE bumpearse a v1.2.0 con changelog detallando las tres validaciones y una sección nueva de invariantes de bootstrap.
- **FR-011**: La documentación de `docs/CORTEX_FUNCIONAMIENTO.md` en la sección de carga de modelos DEBE actualizarse para reflejar el comportamiento de bootstrap con las tres validaciones.

### Key Entities

- **`UnsupportedBundleVersionError`**: Excepción tipada que indica versión de bundle incompatible. Campos: `version_read` (int | None), `supported_versions` (list[int]).
- **`BundleIntegrityError`**: Excepción tipada que indica discrepancia entre clases de metadata y clf. Campos: `metadata_classes` (list), `clf_classes` (list), `diff` (set de diferencias).
- **`EmbedderDimensionMismatchError`**: Excepción tipada que indica dimensión de embedding incompatible. Campos: `observed_dim` (int), `expected_dim` (int), `bundle_dir` (str), `onnx_dir` (str), `suggested_action` (str).
- **`AdapterBootstrapError`**: Clase base común para las tres excepciones de bootstrap. Permite catch genérico en tests y en infraestructura de arranque.

---

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Las tres validaciones de integridad fallan independientemente con el tipo de excepción correcto para cada escenario de fallo (verificable vía test suite).
- **SC-002**: En el happy path (bundle y ONNX íntegros y compatibles), el bootstrap completa sin excepción y `model_load_success` se emite exactamente una vez.
- **SC-003**: Ningún test de `classify_intent()` o `RouterResult` existente regresa (Plano 3 byte-idéntico).
- **SC-004**: Los mensajes de excepción contienen información suficiente para que Ops identifique el bundle o ONNX problemático y tome acción correctiva sin consultar código fuente.
- **SC-005**: La cobertura de tests incluye: los 3 paths de fallo + el happy path + verificación explícita de que cada excepción ocurre antes de `model_load_success` (4 casos mínimos).

---

## Assumptions

- El `LogisticRegression` cargado expone `clf.classes_` (array de strings) y `clf.n_features_in_` (int) como atributos estándar de scikit-learn — no requieren instrumentación adicional.
- La sonda de dimensiones usa un texto dummy fijo (ej. `"test"`) que no requiere ser semánticamente válido para el dominio; solo debe producir un vector de embedding de la forma esperada.
- Las versiones soportadas por el adapter en v1.2.0 se definen como constante interna en el módulo adapter (ej. `SUPPORTED_BUNDLE_VERSIONS: frozenset[int] = frozenset({1})`); no se leen de un archivo externo. El campo `version` en `metadata.json` es un entero (tal como lo serializa `IntentClassifier.save()`), no una cadena semver.
- El orden de las tres validaciones (versión → clases → dimensiones) es fijo por diseño: si falla la primera, las posteriores no se ejecutan.
- Las validaciones de integridad semántica del modelo (accuracy, calibración de embeddings) quedan fuera de scope para esta spec; se planifican para Spec 4 (staging).
- Las validaciones en runtime (Plano 3) también quedan fuera de scope: únicamente se valida en `__init__` (Plano 2).
- El contrato `classifier-contract.md` canónico actualmente vive en `specs/002-adapter-split-paths/contracts/`. El bump a v1.2.0 produce un nuevo archivo en `specs/003-adapter-bootstrap-validation/contracts/classifier-contract.md` con la indicación de reemplazar al anterior durante `/speckit-implement`.

## Clarifications

### Sesión 2026-05-07

- Q: ¿Cuál es el tipo del campo `version` en `metadata.json`? → A: `int` (formato actual de `IntentClassifier.save()`, ej. `1`). `SUPPORTED_BUNDLE_VERSIONS` es `frozenset[int]`. US1 usa `version: 99` en los tests, no semver string.
- Q: ¿Cómo manejar `metadata.json` con JSON malformado? → A: Propagar `json.JSONDecodeError` sin envolver — no es un error de integridad de bundle sino de corrupción de archivo. Constitution Principio X: fallo explícito.
