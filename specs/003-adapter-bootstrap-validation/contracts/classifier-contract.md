# Contrato: IntentClassifierAdapter

**Versión**: 1.2.0
**Fecha**: 2026-05-07
**Estabilidad**: Inmutable hacia GoldenBridge (per Constitution Principle I); el constructor (interno de Cortex) admite evolución MINOR.

> **Estado de este archivo**: contenido planeado para reemplazar `specs/002-adapter-split-paths/contracts/classifier-contract.md` durante `/speckit-implement`. Mantenerlo aquí permite revisarlo y aprobarlo en aislamiento antes de tocar el contrato canónico.

---

## Propósito

Define el contrato técnico entre IntentClassifierAdapter y GoldenBridge. Este contrato es drop-in compatible con el `IntentRouter` legacy en su superficie de runtime (`classify_intent` + `RouterResult`).

A partir de v1.2.0 el adapter ejecuta tres validaciones de integridad en `__init__` (Plano 2 de ejecución, Constitution Principio II y IV), garantizando que el bundle ML y el modelo ONNX son mutuamente compatibles antes de marcarse como listo.

---

## Changelog

### v1.2.0 (2026-05-07)

**Adición**: Tres validaciones de integridad en bootstrap (`__init__`). El contrato runtime (`classify_intent` + `RouterResult`) es **byte-idéntico a v1.1.0**; solo cambia el comportamiento de construcción.

1. **Validación de versión de bundle** (`UnsupportedBundleVersionError`): Verifica que `metadata.json` contiene un campo `version` cuyo valor es soportado por el adapter (`SUPPORTED_BUNDLE_VERSIONS`). Falla antes de marcarse como listo si la versión no es reconocida.

2. **Validación de integridad de clases** (`BundleIntegrityError`): Verifica que el conjunto de clases en `metadata["classes"]` coincide exactamente con el conjunto de `clf.classes_` del `LogisticRegression` cargado. Falla si hay diferencias.

3. **Validación de dimensión de embeddings** (`EmbedderDimensionMismatchError`): Ejecuta una sonda de embedding (texto dummy) y compara la dimensión del vector producido por el ONNX contra la dimensión esperada por el `LogisticRegression`. Falla si difieren.

**Excepciones nuevas** (todas en `intent_classifier_adapter`):
- `AdapterBootstrapError` — clase base común
- `UnsupportedBundleVersionError(AdapterBootstrapError)`
- `BundleIntegrityError(AdapterBootstrapError)`
- `EmbedderDimensionMismatchError(AdapterBootstrapError)`

**Sin cambios**: `classify_intent()` y `RouterResult` son byte-idénticos a v1.1.0.

Spec asociada: `specs/003-adapter-bootstrap-validation/`.

### v1.1.0 (2026-05-07)

Split `classifier_dir` → `bundle_dir` + `onnx_dir`. Spec: `specs/002-adapter-split-paths/`.

### v1.0.0 (2026-05-06)

Fase 1. Constructor con un único parámetro `classifier_dir`. Spec: `specs/001-intent-classifier-adapter/`.

---

## Interfaz Pública

### Clase: `IntentClassifierAdapter`

#### Constantes de versión

```python
SUPPORTED_BUNDLE_VERSIONS: frozenset[int] = frozenset({1})
```

Definida como constante de módulo. Identifica las versiones del bundle (`metadata.json["version"]`) que este adapter acepta. Bump de esta constante es necesario cuando se introduce un nuevo formato de bundle.

#### Excepciones de Bootstrap

```python
class AdapterBootstrapError(Exception):
    """Clase base para fallos de validación de integridad en bootstrap."""

class UnsupportedBundleVersionError(AdapterBootstrapError):
    """Version en metadata.json no está en SUPPORTED_BUNDLE_VERSIONS."""

class BundleIntegrityError(AdapterBootstrapError):
    """metadata.classes y clf.classes_ no coinciden."""

class EmbedderDimensionMismatchError(AdapterBootstrapError):
    """Dimensión de embedding ONNX incompatible con LogisticRegression."""
```

#### Constructor

```python
def __init__(
    self,
    bundle_dir: str | Path,
    onnx_dir: str | Path = MODEL_DIR,
    threshold: float = DEFAULT_THRESHOLD,
    margin: float = DEFAULT_MARGIN,
) -> None
```

**Responsabilidades** (en orden de ejecución):
1. Log `model_load_started`.
2. Instanciar `IntentClassifier(model_dir=onnx_dir, ...)` — carga ONNX.
3. Llamar `self.classifier.load(bundle_dir)` — carga tfidf, logreg, metadata.
4. **Validación 1 — versión**: leer `bundle_dir/metadata.json`, verificar `metadata["version"] in SUPPORTED_BUNDLE_VERSIONS`. Si no → `UnsupportedBundleVersionError`.
5. **Validación 2 — clases**: verificar `set(metadata["classes"]) == set(clf.classes_)`. Si no → `BundleIntegrityError`.
6. **Validación 3 — dimensión de embedding**: ejecutar sonda ONNX con texto dummy, verificar que la dimensión observada coincide con la dimensión esperada por el LogReg. Si no → `EmbedderDimensionMismatchError`.
7. Log `model_load_success` — solo si las tres validaciones pasaron.

**Parámetros**: sin cambios respecto a v1.1.0.

**Excepciones**:

| Excepción | Cuándo | Mensaje incluye |
|---|---|---|
| `TypeError` | `bundle_dir` omitido | Python estándar |
| `FileNotFoundError` | archivos del bundle o ONNX no existen | path no encontrado |
| `RuntimeError` | sesión ONNX no puede iniciarse | error del runtime |
| `UnsupportedBundleVersionError` | versión en metadata no soportada | versión leída, versiones soportadas |
| `BundleIntegrityError` | clases en metadata ≠ clases en clf | conteo metadata, conteo clf, symmetric_difference |
| `EmbedderDimensionMismatchError` | dim ONNX ≠ dim esperada por clf | dim observada, dim esperada, bundle_dir, onnx_dir, acción sugerida |

**Garantías**:
- Si `__init__` retorna sin excepción → las tres validaciones de integridad pasaron.
- `model_load_success` se emite exactamente una vez por construcción exitosa, después de todas las validaciones.
- `model_load_success` NUNCA se emite si alguna validación falla.

#### Método: `classify_intent`

> **Sin cambios respecto a v1.1.0** — esta sección es byte-idéntica al contrato anterior.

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
) -> RouterResult
```

Sin cambios de comportamiento, garantías, o excepciones respecto a v1.1.0.

---

## Estructura: RouterResult

> **Sin cambios respecto a v1.1.0** — byte-idéntica.

```python
@dataclass(frozen=True)
class RouterResult:
    intent: Optional[str] = None
    transition: Optional[str] = None
    confidence: float = 0.0
    extracted: Optional[Dict[str, Any]] = None
    latency_ms: float = 0.0
```

---

## Invariantes de Bootstrap (nuevo en v1.2.0)

Los invariantes siguientes son verificados exactamente **una vez** en `__init__`, después de cargar bundle y ONNX, y antes del log `model_load_success`. No se verifican en ningún turno conversacional (Plano 3).

### Invariante B1: Versión de bundle soportada

```
metadata["version"] ∈ SUPPORTED_BUNDLE_VERSIONS
```

- Campo `version` en `metadata.json` es un entero.
- `SUPPORTED_BUNDLE_VERSIONS = frozenset({1})` en v1.2.0.
- Si el campo está ausente, se trata como versión incompatible.

**Violación → `UnsupportedBundleVersionError`**:
```
Bundle version '{version_read}' not supported.
Supported versions: {sorted(SUPPORTED_BUNDLE_VERSIONS)}.
Bundle dir: {bundle_dir}
```

### Invariante B2: Coherencia de clases metadata ↔ LogReg

```
set(metadata["classes"]) == set(clf.classes_)
```

- `metadata["classes"]` es `list[str]` serializado en `save()`.
- `clf.classes_` es `numpy.ndarray` de str ordenada alfabéticamente por sklearn.
- La comparación ignora el orden; lo que importa es la misma cardinalidad y los mismos elementos.

**Violación → `BundleIntegrityError`**:
```
Bundle integrity check failed: metadata.classes and clf.classes_ differ.
metadata count: {len(metadata_classes)}, clf count: {len(clf_classes)}
Diff (symmetric): {symmetric_difference}
Bundle dir: {bundle_dir}
```

### Invariante B3: Compatibilidad de dimensión de embedding

```
observed_embedding_dim == expected_embedding_dim
```

donde:
- `observed_embedding_dim = embed_batch(["test"], tokenizer, session).shape[1]`
- `expected_embedding_dim = clf.n_features_in_ - tfidf.transform(["test"]).shape[1]`

La sonda usa texto dummy fijo `"test"`. No requiere ser semánticamente válido.

**Violación → `EmbedderDimensionMismatchError`**:
```
Embedding dimension mismatch.
Observed (ONNX output): {observed_dim}, Expected by LogReg: {expected_dim}.
Bundle dir: {bundle_dir}
ONNX dir: {onnx_dir}
Suggested action: Retrain the bundle with the ONNX model at onnx_dir, or
                  use the ONNX model that matches the bundle's embedding dimension.
```

---

## Comportamiento

Sin cambios respecto a v1.1.0 para `classify_intent`, `RouterResult`, empty transcript handling, exception propagation, y responsabilidades adapter/GB.

---

## Compatibilidad

**Drop-in Replacement (runtime)**: byte-idéntico a v1.0.0 y v1.1.0. GB no necesita cambios en su código de turno.

**Cambio en bootstrap**: los mismos parámetros de construcción que v1.1.0 (`bundle_dir`, `onnx_dir`, `threshold`, `margin`). Los callers no necesitan cambiar su código de instanciación. La diferencia es que ahora pueden recibir `AdapterBootstrapError` (o subclases) en lugar de arrancar silenciosamente con un bundle incompatible.

---

## Versionado

- **1.0.0** (2026-05-06): Fase 1, parámetro único `classifier_dir`.
- **1.1.0** (2026-05-07): Split `classifier_dir` → `bundle_dir` + `onnx_dir`. Sin validaciones de integridad.
- **1.2.0** (2026-05-07): Validaciones de integridad en bootstrap (versión, clases, dimensión). Contrato runtime byte-idéntico a v1.1.0. Excepciones tipadas: `AdapterBootstrapError`, `UnsupportedBundleVersionError`, `BundleIntegrityError`, `EmbedderDimensionMismatchError`.

---

## Referencias

- Spec: `specs/003-adapter-bootstrap-validation/spec.md`
- Research: `specs/003-adapter-bootstrap-validation/research.md`
- Contrato previo (v1.1.0): `specs/002-adapter-split-paths/contracts/classifier-contract.md`
- Acuerdos: `docs/CORTEX_ACUERDOS.md` Sección 3
- Constitución: `.specify/memory/constitution.md` Principios I, II, IV, X
