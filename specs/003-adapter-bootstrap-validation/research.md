# Research: Validación de Integridad del Adapter en Bootstrap

**Feature**: `003-adapter-bootstrap-validation`
**Fecha**: 2026-05-07
**Estado**: Completo — sin NEEDS CLARIFICATION pendientes

---

## Decisión 1: Tipo del campo `version` en `metadata.json`

**Decision**: El campo `version` en `metadata.json` es un **entero** (`int`), no una cadena semver.

**Rationale**: En `src/intent_router/classifier.py` línea 38 se define `METADATA_VERSION = 1` (int) y en `save()` se escribe `"version": METADATA_VERSION`. El validador en el adapter debe comparar contra `frozenset[int]`, por ejemplo `SUPPORTED_BUNDLE_VERSIONS: frozenset[int] = frozenset({1})`.

**Alternatives considered**: Usar semver string (como sugería el enunciado con "99.0.0"). Rechazado porque cambiaría el contrato existente de `metadata.json`; la validación debe adaptarse al formato actual, no al revés.

---

## Decisión 2: Cómo leer `metadata.json` en el adapter para las validaciones

**Decision**: El adapter lee `metadata.json` directamente desde `bundle_dir` en su propio `__init__`, independientemente de lo que hace `IntentClassifier.load()`.

**Rationale**: `IntentClassifier.load()` lee el metadata pero solo expone `threshold` y `margin` (líneas 135-136 de classifier.py). No expone `version` ni `classes` al caller. El adapter no puede obtener estos valores del objeto `IntentClassifier` sin instrumentarlo. Leer el archivo directamente en el adapter mantiene `IntentClassifier` sin cambios.

**Alternatives considered**: Exponer `self.metadata` en `IntentClassifier`. Rechazado: cambia la interfaz de una clase que no está en scope de esta feature. // Pasar los valores como parámetros al adapter. Rechazado: introduce acoplamiento en la capa de invocación.

---

## Decisión 3: Cómo obtener la dimensión esperada para la validación de embeddings

**Decision**: Calcular la dimensión esperada de embedding como `clf.n_features_in_ - tfidf.transform(["test"]).shape[1]`. La dimensión observada viene de `embed_batch(["test"], tokenizer, session).shape[1]`.

**Rationale**: `clf.n_features_in_` es la dimensión total de las features híbridas. `build_hybrid_features` (features.py línea 39) hace `hstack([X_tfidf, csr(X_embeddings)])`. Por tanto `embedding_dim = clf.n_features_in_ - tfidf_dim`. Este cálculo es model-derived: detectará cualquier ONNX incompatible sin depender de constantes de configuración.

**Alternatives considered**: Comparar contra `EMBEDDING_DIM = 1024` (constante de config). Más simple, pero no detecta el caso donde alguien entrena el clf con un embedder de distinta dimensión y reemplaza ambos coherentemente (aún incorrecto respecto al ONNX en disco).

---

## Decisión 4: Acceso a tokenizer/session del ONNX en la sonda

**Decision**: El adapter accede a `self.classifier.tokenizer` y `self.classifier.session` directamente para ejecutar la sonda. Estos atributos son públicos en `IntentClassifier` (líneas 58-59 de classifier.py).

**Rationale**: No requiere cambios en `IntentClassifier`. Los atributos ya son públicos. La sonda usa exactamente el mismo path que la inferencia real (`embed_batch`).

**Alternatives considered**: Agregar método `probe_embedding()` en `IntentClassifier`. Innecesario y fuera de scope.

---

## Decisión 5: Comparación de clases (orden vs. contenido)

**Decision**: Comparar como **conjuntos** (`set(metadata_classes) == set(clf_classes_)`), no como listas ordenadas.

**Rationale**: El spec dice "coincide exactamente", refiriéndose a que las mismas clases estén presentes. El orden en `clf.classes_` es alfabético (sklearn lo ordena internamente), pero el orden en `metadata["classes"]` puede diferir si el bundle fue serializado de otra forma. Lo que importa es que las clases disponibles sean las mismas.

**Alternatives considered**: Comparación ordenada (list to list). Rechazado porque genera falsos positivos si el orden difiere pero el contenido es igual. La información en `BundleIntegrityError.diff` muestra el `symmetric_difference` (lo que falta o sobra), que es lo operativamente relevante.

---

## Decisión 6: Estrategia de tests — mock vs. real modelo

**Decision**: Tests usan `unittest.mock.patch("intent_classifier_adapter.IntentClassifier")` para evitar cargar modelo real. `metadata.json` se crea en `tmp_path` (pytest fixture). `embed_batch` se mockea a nivel del módulo adapter.

**Rationale**: Consistente con la estrategia ya establecida en `tests/test_intent_classifier_adapter.py`. Los 4 test cases (3 fallos + happy path) son deterministas sin dependencia de filesystem ni ONNX real. La verificación de "excepción antes de `model_load_success`" usa el logger estructurado.

**Alternatives considered**: Tests con modelo real. Rechazado: lento, frágil en CI, fuera de scope de tests unitarios.

---

## Decisión 7: Verificación de orden (excepción antes de log `model_load_success`)

**Decision**: Tests capturan el log de `structlog` usando `structlog.testing.capture_logs()` o mockean el logger. Si la excepción se levanta, `model_load_success` no puede haberse logueado. Tests verifican que el log no aparece en los eventos capturados.

**Rationale**: `structlog` tiene soporte nativo para testing via `capture_logs()` context manager. Verificar la ausencia del log es equivalente a verificar el orden temporal.

---

## Decisión 8: Clase base `AdapterBootstrapError`

**Decision**: Definir `AdapterBootstrapError(Exception)` como base. Las tres excepciones tipadas heredan de ella. No usar `RuntimeError` o `ValueError` como base.

**Rationale**: Permite que infraestructura de arranque haga `except AdapterBootstrapError as e:` para capturar cualquier fallo de integridad con un solo handler. Usar `Exception` como base directa es correcto; no usar `RuntimeError` para no mezclar semánticas.

---

## Decisión 9: Comportamiento ante `metadata.json` malformado (JSON inválido)

**Decision**: `json.JSONDecodeError` propaga sin envolver. No se crea una excepción `BundleReadError` ni se envuelve en `AdapterBootstrapError`.

**Rationale**: JSON malformado es corrupción de archivo (problema de infraestructura), no una violación de integridad del bundle. Constitution Principio X exige fallo explícito; el `JSONDecodeError` estándar de Python es suficientemente accionable. Añadir una cuarta excepción tipada aumentaría el scope sin valor operativo adicional.

**Alternatives considered**: Envolver en `BundleReadError(AdapterBootstrapError)`. Rechazado: fuera de scope (spec establece 3 excepciones tipadas), y la semántica es distinta (corrupción vs. incompatibilidad).

---

## Hallazgos relevantes del código existente

| Hallazgo | Impacto en diseño |
|---|---|
| `METADATA_VERSION = 1` (int, no str semver) | `SUPPORTED_BUNDLE_VERSIONS = frozenset({1})` en el adapter |
| `metadata["classes"]` es `list[str]`, `clf.classes_` es `numpy.ndarray` de str | Comparar con `set()` en ambos lados |
| `embed_batch` retorna `np.ndarray` shape `(N, dim)` después de L2-norm | `observed_dim = emb.shape[1]` |
| `tfidf` es `FeatureUnion` de sklearn, `.transform(["x"]).shape[1]` da dim TF-IDF | `expected_emb_dim = clf.n_features_in_ - tfidf.transform(["test"]).shape[1]` |
| `IntentClassifier` atributos `tokenizer`, `session`, `clf`, `tfidf` son públicos | Acceso directo sin cambios a `IntentClassifier` |
| Tests existentes mockan `IntentClassifier` y usan `instance.clf.classes_` | Las nuevas fixtures extienden ese patrón |
