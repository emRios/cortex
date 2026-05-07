# Contrato: IntentClassifierAdapter

**Versión**: 1.3.0
**Fecha**: 2026-05-07
**Estabilidad**: Inmutable hacia GoldenBridge (per Constitution Principle I); el constructor (interno de Cortex) admite evolución MINOR.

> **Contrato canónico v1.3.0** (implementado 2026-05-07). Reemplaza a `specs/003-adapter-bootstrap-validation/contracts/classifier-contract.md` (v1.2.0). Para implementaciones que referencien el contrato del adapter, usar este archivo.

---

## Propósito

Define el contrato técnico entre IntentClassifierAdapter y GoldenBridge. Este contrato es drop-in compatible con el `IntentRouter` legacy en su superficie de runtime (`classify_intent` + `RouterResult`).

A partir de v1.3.0 el adapter resuelve `bundle_dir` y `onnx_dir` desde variables de entorno (`CORTEX_BUNDLE_DIR`, `CORTEX_ONNX_DIR`) cuando no se pasan explícitos, siguiendo la precedencia parámetro > entorno > default/error. `bundle_dir` pasa a parámetro opcional.

---

## Changelog

### v1.3.0 (2026-05-07)

**Cambio**: Resolución de rutas por variables de entorno. El contrato runtime (`classify_intent` + `RouterResult`) es **byte-idéntico a v1.2.0**; solo cambia el comportamiento de construcción.

1. **`bundle_dir` pasa a opcional** (`None` por defecto): Si no se pasa explícito, se resuelve desde `CORTEX_BUNDLE_DIR`. Si tampoco está definida (o es string vacío), se levanta `MissingBundleConfigurationError`.

2. **`onnx_dir` resuelto desde `CORTEX_ONNX_DIR`**: `MODEL_DIR` en `config.py` incorpora `CORTEX_ONNX_DIR` si está definida; de lo contrario mantiene `/opt/models/bge-m3-onnx` como fallback retrocompatible. Los callers que no pasan `onnx_dir` explícito obtienen el valor de entorno automáticamente.

3. **Nueva excepción `MissingBundleConfigurationError`** (subclase de `AdapterBootstrapError`): Levantada cuando `bundle_dir` no está disponible por ningún medio. Mensaje incluye las dos acciones de resolución.

**Sin cambios**: `classify_intent()`, `RouterResult`, y las tres validaciones de integridad (B1, B2, B3) de v1.2.0 son byte-idénticos.

Spec asociada: `specs/004-env-config-paths/`.

### v1.2.0 (2026-05-07)

Tres validaciones de integridad en bootstrap. Spec: `specs/003-adapter-bootstrap-validation/`.

### v1.1.0 (2026-05-07)

Split `classifier_dir` → `bundle_dir` + `onnx_dir`. Spec: `specs/002-adapter-split-paths/`.

### v1.0.0 (2026-05-06)

Fase 1. Constructor con un único parámetro `classifier_dir`. Spec: `specs/001-intent-classifier-adapter/`.

---

## Variables de Entorno

| Variable | Rol | Obligatoria | Fallback |
|----------|-----|-------------|---------|
| `CORTEX_BUNDLE_DIR` | Ruta al directorio del bundle ML (tfidf+logreg+metadata). | Sí, si `bundle_dir` no se pasa explícito. | `MissingBundleConfigurationError` |
| `CORTEX_ONNX_DIR` | Ruta al directorio del modelo ONNX + tokenizer. | No. | `/opt/models/bge-m3-onnx` |

**Precedencia de resolución**:
1. Parámetro explícito en `__init__` (gana siempre)
2. Variable de entorno
3. Default / error

**Tratamiento de string vacío**: `CORTEX_BUNDLE_DIR=""` se trata equivalente a variable no definida → `MissingBundleConfigurationError`.

---

## Interfaz Pública

### Clase: `IntentClassifierAdapter`

#### Constantes de versión

```python
SUPPORTED_BUNDLE_VERSIONS: frozenset[int] = frozenset({1})
```

#### Excepciones de Bootstrap

```python
class AdapterBootstrapError(Exception):
    """Clase base para fallos de validación de integridad en bootstrap."""

class MissingBundleConfigurationError(AdapterBootstrapError):
    """bundle_dir no configurado por ningún medio (parámetro ni CORTEX_BUNDLE_DIR)."""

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
    bundle_dir: str | Path | None = None,   # opcional desde v1.3.0
    onnx_dir: str | Path = MODEL_DIR,
    threshold: float = DEFAULT_THRESHOLD,
    margin: float = DEFAULT_MARGIN,
) -> None
```

**Responsabilidades** (en orden de ejecución):
1. **Resolución de `bundle_dir`**: si `None`, leer `CORTEX_BUNDLE_DIR`. Si vacío o ausente → `MissingBundleConfigurationError` (antes de cualquier filesystem).
2. Log `model_load_started`.
3. Instanciar `IntentClassifier(model_dir=onnx_dir, ...)` — carga ONNX.
4. Llamar `self.classifier.load(bundle_dir)` — carga tfidf, logreg, metadata.
5. **Validación 1 — versión**: leer `bundle_dir/metadata.json`, verificar `metadata["version"] in SUPPORTED_BUNDLE_VERSIONS`. Si no → `UnsupportedBundleVersionError`.
6. **Validación 2 — clases**: verificar `set(metadata["classes"]) == set(clf.classes_)`. Si no → `BundleIntegrityError`.
7. **Validación 3 — dimensión de embedding**: ejecutar sonda ONNX con texto dummy, verificar dimensión. Si no → `EmbedderDimensionMismatchError`.
8. Log `model_load_success` — solo si todas las validaciones pasaron.

**Excepciones**:

| Excepción | Cuándo | Mensaje incluye |
|---|---|---|
| `MissingBundleConfigurationError` | `bundle_dir` no en parámetro ni en `CORTEX_BUNDLE_DIR` | Las dos opciones de configuración |
| `FileNotFoundError` | archivos del bundle o ONNX no existen | path no encontrado |
| `RuntimeError` | sesión ONNX no puede iniciarse | error del runtime |
| `UnsupportedBundleVersionError` | versión en metadata no soportada | versión leída, versiones soportadas |
| `BundleIntegrityError` | clases en metadata ≠ clases en clf | conteo metadata, conteo clf, symmetric_difference |
| `EmbedderDimensionMismatchError` | dim ONNX ≠ dim esperada por clf | dim observada, dim esperada, bundle_dir, onnx_dir, acción sugerida |

**Garantías**:
- Si `__init__` retorna sin excepción → `bundle_dir` fue resuelto y las tres validaciones de integridad pasaron.
- `MissingBundleConfigurationError` se levanta antes de cualquier operación de filesystem o log.
- `model_load_success` se emite exactamente una vez por construcción exitosa.

#### Método: `classify_intent`

> **Sin cambios respecto a v1.2.0** — byte-idéntico.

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

---

## Estructura: RouterResult

> **Sin cambios respecto a v1.2.0** — byte-idéntica.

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

## Invariantes de Bootstrap (heredados de v1.2.0, sin cambios)

B1, B2 y B3 se ejecutan exactamente una vez en `__init__`, después de resolver rutas y cargar bundle/ONNX. Ver v1.2.0 para definición completa.

---

## Compatibilidad

**Drop-in Replacement (runtime)**: byte-idéntico a v1.0.0, v1.1.0, v1.2.0. GB no necesita cambios en su código de turno.

**Cambio en bootstrap**: `bundle_dir` ahora es opcional. Los callers existentes que lo pasan explícito no cambian su código. Los nuevos despliegues pueden omitirlo y usar `CORTEX_BUNDLE_DIR`.

---

## Versionado

- **1.0.0** (2026-05-06): Fase 1, parámetro único `classifier_dir`.
- **1.1.0** (2026-05-07): Split `classifier_dir` → `bundle_dir` + `onnx_dir`.
- **1.2.0** (2026-05-07): Validaciones de integridad en bootstrap.
- **1.3.0** (2026-05-07): Resolución por variables de entorno. `bundle_dir` opcional. `MissingBundleConfigurationError`. Contrato runtime byte-idéntico a v1.2.0.

---

## Referencias

- Spec: `specs/004-env-config-paths/spec.md`
- Research: `specs/004-env-config-paths/research.md`
- Contrato previo (v1.2.0): `specs/003-adapter-bootstrap-validation/contracts/classifier-contract.md`
- Acuerdos: `docs/CORTEX_ACUERDOS.md` Sección 3
- Constitución: `.specify/memory/constitution.md` Principios I, II, IV, X
