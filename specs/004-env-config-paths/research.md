# Research: Configuración de Rutas del Adapter por Variables de Entorno

**Feature**: 004-env-config-paths | **Date**: 2026-05-07

No hay incógnitas técnicas que requieran investigación externa. Este archivo registra las decisiones de diseño tomadas durante la planificación.

---

## 1. Resolución de `bundle_dir`: parámetro > env > error

**Decisión**: `bundle_dir` pasa a `Optional` con default `None`. Al inicio de `__init__`, antes de cualquier operación, se aplica:

```python
if bundle_dir is None:
    env_bundle = os.environ.get("CORTEX_BUNDLE_DIR") or ""
    if not env_bundle:
        raise MissingBundleConfigurationError(...)
    bundle_dir = env_bundle
```

**Rationale**: Patrón Python estándar para resolución param > env > error. El uso de `or ""` en lugar de `is None` trata también el string vacío como "no configurado" (FR-004). La excepción se lanza antes de cualquier filesystem, satisfaciendo el escenario de US3.

**Alternativas consideradas**:
- Resolver en `__init_subclass__` o metaclase → innecesariamente complejo.
- Resolver en `config.py` como constante → no permite override por parámetro explícito en la misma importación.

---

## 2. Resolución de `onnx_dir`: parámetro > env > default

**Decisión**: `CORTEX_ONNX_DIR` se resuelve en `config.py` al definir `MODEL_DIR`:

```python
import os
MODEL_DIR: Path = Path(os.environ.get("CORTEX_ONNX_DIR") or "/opt/models/bge-m3-onnx")
```

Esto hace que el default del parámetro `onnx_dir` ya incorpore la variable de entorno. El caller que pasa `onnx_dir` explícito gana por mecánica de Python (el parámetro default solo aplica cuando el argumento no se pasa).

**Rationale**: Mínimo cambio posible. No requiere lógica en `__init__`. Retrocompatible: si `CORTEX_ONNX_DIR` no está definida, el comportamiento es idéntico al actual.

**Alternativas consideradas**:
- Lógica explícita en `__init__` similar a `bundle_dir` → añade código innecesario; el mecanismo de default de Python ya resuelve correctamente.

---

## 3. Testing de `CORTEX_ONNX_DIR` con evaluación en import-time

**Decisión**: Para testear que `CORTEX_ONNX_DIR` afecta `onnx_dir`, usar `monkeypatch.setattr` sobre `MODEL_DIR` en el módulo adapter (no reload de módulo):

```python
monkeypatch.setattr("intent_classifier_adapter.MODEL_DIR", Path("/test/onnx"))
adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))
assert str(adapter.onnx_dir) == "/test/onnx"
```

**Rationale**: `MODEL_DIR` se evalúa en import-time de `config.py`. Recargar el módulo en tests es frágil y puede romper mocks existentes. Patchear la constante ya importada en el módulo adapter es el patrón estándar de unittest.mock.

**Scope mínimo**: Si el test de `MODEL_DIR` default ya existe (`test_init_with_only_bundle_dir_uses_model_dir_default`), el test adicional de `CORTEX_ONNX_DIR` verifica el mismo flujo pero con setattr. Puede omitirse si SC-002 ya se cubre con los 4 casos de precedencia principales.

---

## 4. Posición de `MissingBundleConfigurationError` en la jerarquía

**Decisión**: Nueva subclase directa de `AdapterBootstrapError`, al mismo nivel que las tres excepciones de integridad existentes.

```python
class MissingBundleConfigurationError(AdapterBootstrapError):
    """bundle_dir no configurado por ningún medio (parámetro ni CORTEX_BUNDLE_DIR)."""
```

**Rationale**: Conceptualmente es un fallo de bootstrap (Plano 2), coherente con la jerarquía existente. Permite que callers que cachean `AdapterBootstrapError` también capturen este error sin cambios.

---

## 5. Orden de excepciones en el contrato v1.2.0 que se actualiza

**Decisión**: En la tabla de excepciones del contrato v1.3.0, la fila `TypeError` (bundle_dir omitido → Python estándar) se reemplaza por `MissingBundleConfigurationError`. `TypeError` ya no aplica porque `bundle_dir` tiene default `None`.

**Rationale**: Actualizar el contrato a la realidad del código. No hay callers que dependan de `TypeError` en este path (el único test que lo verificaba, `test_init_requires_bundle_dir`, también se actualiza en scope).
