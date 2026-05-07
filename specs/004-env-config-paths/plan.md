# Implementation Plan: Configuración de Rutas del Adapter por Variables de Entorno

**Branch**: `004-env-config-paths` | **Date**: 2026-05-07 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `specs/004-env-config-paths/spec.md`

---

## Summary

Agregar resolución de rutas por variables de entorno (`CORTEX_BUNDLE_DIR`, `CORTEX_ONNX_DIR`) en `IntentClassifierAdapter.__init__`, con precedencia parámetro > env > default. `bundle_dir` pasa de obligatorio a opcional; si no está configurado por ningún medio, se levanta `MissingBundleConfigurationError` (nueva excepción tipada). `MODEL_DIR` en `config.py` pasa a resolverse desde `CORTEX_ONNX_DIR` manteniendo `/opt/models/bge-m3-onnx` como fallback retrocompatible. Las validaciones de integridad de spec 003 y el contrato de runtime (`classify_intent` + `RouterResult`) quedan byte-idénticos.

---

## Technical Context

**Language/Version**: Python 3.11+
**Primary Dependencies**: `os` (stdlib), pytest, unittest.mock — sin dependencias nuevas
**Storage**: N/A (solo variables de entorno, sin filesystem nuevo)
**Testing**: pytest con `monkeypatch` para aislar variables de entorno
**Target Platform**: Linux server (Docker, Kubernetes, systemd)
**Project Type**: Librería interna — adapter de bootstrap
**Performance Goals**: Sin cambio — resolución de paths ocurre una sola vez en Plano 2 (`__init__`), cero overhead en turno
**Constraints**: Plano 3 byte-idéntico (Constitution Principio I); resolución exactamente en `__init__` (Principio II/IV)
**Scale/Scope**: 3 archivos fuente + 1 archivo de tests + 3 docs + 1 contrato

---

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

| Principio | Verificación | Estado |
|-----------|-------------|--------|
| **I — Contratos GB inmutables** | `classify_intent()` y `RouterResult` NO se modifican. | ✅ PASS |
| **II — Planos de ejecución** | Resolución de rutas en `__init__` (Plano 2 — bootstrap). Cero impacto en turno. | ✅ PASS |
| **IV — Validación en activación, no en turno** | Las 3 validaciones de integridad siguen en `__init__`, después de resolver rutas. | ✅ PASS |
| **X — Fail-safe explícito** | `MissingBundleConfigurationError` es un error explícito con mensaje accionable — no fallback silencioso. | ✅ PASS |

Sin violaciones. No requiere sección de Complexity Tracking.

---

## Project Structure

### Documentation (this feature)

```text
specs/004-env-config-paths/
├── plan.md              # Este archivo
├── research.md          # Phase 0 output (sin incógnitas — solo registro de decisiones)
├── contracts/
│   └── classifier-contract.md   # v1.3.0 (bump desde v1.2.0)
└── tasks.md             # Phase 2 output (/speckit-tasks)
```

### Source Code (archivos afectados)

```text
src/
├── intent_router/
│   └── config.py                    # MODEL_DIR → resolución desde CORTEX_ONNX_DIR
└── intent_classifier_adapter.py     # MissingBundleConfigurationError + bundle_dir opcional

tests/
└── test_intent_classifier_adapter.py  # test_init_requires_bundle_dir + 4 tests nuevos

docs/
├── CORTEX_FUNCIONAMIENTO.md          # Sección configuración por ambiente
├── PROMPT_INTEGRACION_GB.md          # Firma constructor + ejemplo config
└── PLAN_INTEGRACION_GB_COLD_START.md # Ejemplo config intent_classifier
```

---

## Phase 0: Research

Sin incógnitas técnicas. Todas las decisiones están determinadas por el spec y el contexto existente.
Ver [`research.md`](./research.md) para el registro de decisiones.

---

## Phase 1: Design

### 1.1 — Cambios en `src/intent_router/config.py`

**Antes:**
```python
MODEL_DIR: Path = Path("/opt/models/bge-m3-onnx")
```

**Después:**
```python
import os
MODEL_DIR: Path = Path(os.environ.get("CORTEX_ONNX_DIR") or "/opt/models/bge-m3-onnx")
```

Uso de `or` (en lugar de `if not None`) para tratar también string vacío como "no definido", consistente con FR-004.

### 1.2 — Cambios en `src/intent_classifier_adapter.py`

#### Nueva excepción (en jerarquía existente, después de `EmbedderDimensionMismatchError`)

```python
class MissingBundleConfigurationError(AdapterBootstrapError):
    """bundle_dir no configurado por ningún medio (parámetro ni CORTEX_BUNDLE_DIR)."""
```

#### Firma del constructor: `bundle_dir` pasa a opcional

```python
def __init__(
    self,
    bundle_dir: str | Path | None = None,   # antes: str | Path (obligatorio)
    onnx_dir: str | Path = MODEL_DIR,
    threshold: float = DEFAULT_THRESHOLD,
    margin: float = DEFAULT_MARGIN,
) -> None:
```

#### Lógica de resolución (al inicio de `__init__`, antes de cualquier log)

```python
# Resolución de bundle_dir: param > CORTEX_BUNDLE_DIR > error
if bundle_dir is None:
    env_bundle = os.environ.get("CORTEX_BUNDLE_DIR") or ""
    if not env_bundle:
        raise MissingBundleConfigurationError(
            "bundle_dir no configurado. "
            "Opciones: (1) definir variable de entorno CORTEX_BUNDLE_DIR, "
            "o (2) pasar bundle_dir explícito al constructor."
        )
    bundle_dir = env_bundle
```

**Nota sobre `onnx_dir`**: No requiere lógica adicional en `__init__` — la resolución ya ocurre en `config.py` al importar `MODEL_DIR`. Si `CORTEX_ONNX_DIR` está definida, `MODEL_DIR` ya la incorpora como valor por defecto del parámetro. Si el caller pasa `onnx_dir` explícito, ese valor gana sobre el default (comportamiento Python estándar).

**Import necesario**: `import os` (ya puede estar presente; verificar en implementación).

### 1.3 — Test actualizado: `test_init_requires_bundle_dir`

**Antes** (espera `TypeError`):
```python
def test_init_requires_bundle_dir():
    with pytest.raises(TypeError):
        IntentClassifierAdapter()
```

**Después** (espera `MissingBundleConfigurationError`):
```python
def test_init_requires_bundle_dir(monkeypatch):
    monkeypatch.delenv("CORTEX_BUNDLE_DIR", raising=False)
    with pytest.raises(MissingBundleConfigurationError):
        IntentClassifierAdapter()
```

### 1.4 — Tests nuevos de precedencia (4 tests, US1-US3)

```python
# US1 / SC-002: env var CORTEX_BUNDLE_DIR usada cuando no hay param explícito
def test_bundle_dir_from_env(monkeypatch, patched_classifier, valid_bundle_dir, patched_embed_batch):
    monkeypatch.setenv("CORTEX_BUNDLE_DIR", str(valid_bundle_dir))
    adapter = IntentClassifierAdapter()  # sin bundle_dir explícito
    assert adapter.bundle_dir == str(valid_bundle_dir)  # o Path(valid_bundle_dir)

# US2 / SC-002: param explícito gana sobre CORTEX_BUNDLE_DIR
def test_explicit_bundle_dir_wins_over_env(monkeypatch, patched_classifier, valid_bundle_dir, patched_embed_batch):
    monkeypatch.setenv("CORTEX_BUNDLE_DIR", "/from/env")
    adapter = IntentClassifierAdapter(bundle_dir=str(valid_bundle_dir))
    assert str(adapter.bundle_dir) == str(valid_bundle_dir)

# US3 / SC-002: CORTEX_BUNDLE_DIR vacío equivale a no definido
def test_empty_env_raises_missing_error(monkeypatch):
    monkeypatch.setenv("CORTEX_BUNDLE_DIR", "")
    with pytest.raises(MissingBundleConfigurationError):
        IntentClassifierAdapter()

# US1/SC-002: CORTEX_ONNX_DIR usada cuando no hay onnx_dir explícito
def test_onnx_dir_from_env(monkeypatch, patched_classifier, valid_bundle_dir, patched_embed_batch):
    monkeypatch.setenv("CORTEX_ONNX_DIR", "/from/env/onnx")
    # MODEL_DIR se resuelve en import time de config.py — necesitamos recargar o mockear
    # Estrategia: verificar que onnx_dir del adapter corresponde al env var
    # Ver nota de implementación en research.md sobre reload vs monkeypatch
    ...
```

**Nota**: El test de `CORTEX_ONNX_DIR` requiere atención especial porque `MODEL_DIR` se evalúa al momento del `import`. Ver sección de investigación en `research.md` (sección 3.2).

### 1.5 — Contrato v1.3.0

Archivo: `specs/003-adapter-bootstrap-validation/contracts/classifier-contract.md`

Cambios:
- Versión → `1.3.0`
- Nueva excepción: `MissingBundleConfigurationError(AdapterBootstrapError)`
- Firma constructor actualizada: `bundle_dir: str | Path | None = None`
- Tabla de excepciones: reemplazar fila `TypeError` por `MissingBundleConfigurationError`
- Variables de entorno: nueva sección documenting `CORTEX_BUNDLE_DIR` y `CORTEX_ONNX_DIR`
- Changelog v1.3.0

### 1.6 — Documentación operacional

**`docs/CORTEX_FUNCIONAMIENTO.md`**: Añadir subsección "Configuración por ambiente" con tabla de precedencia:

| Variable | Rol | Precedencia | Fallback |
|----------|-----|-------------|---------|
| `CORTEX_BUNDLE_DIR` | Ruta al bundle ML (tfidf+logreg+metadata) | 2° (env) | Error `MissingBundleConfigurationError` |
| `CORTEX_ONNX_DIR` | Ruta al modelo ONNX | 2° (env) | `/opt/models/bge-m3-onnx` |

Incluir ejemplo Docker y Kubernetes.

**`docs/PROMPT_INTEGRACION_GB.md`**: Actualizar firma del constructor (línea ~112) y el ejemplo de `main.py` (línea ~195) para reflejar que `bundle_dir` es ahora opcional y puede venir de `CORTEX_BUNDLE_DIR`.

**`docs/PLAN_INTEGRACION_GB_COLD_START.md`**: Actualizar el bloque de config `intent_classifier` para referenciar variables de entorno en lugar de path hardcodeado en `bundle_path`.

---

## Consideraciones de implementación

### Sobre `CORTEX_ONNX_DIR` y evaluación en import-time

`MODEL_DIR` se evalúa una vez al importar `config.py`. Si un test usa `monkeypatch.setenv("CORTEX_ONNX_DIR", ...)` después del import, `MODEL_DIR` ya tiene el valor anterior.

**Solución en tests**: Para verificar el comportamiento de `CORTEX_ONNX_DIR`, los tests deben hacer mock de `MODEL_DIR` directamente en el módulo adapter, no depender del reload de `config.py`:

```python
monkeypatch.setattr("intent_classifier_adapter.MODEL_DIR", Path("/from/env/onnx"))
```

O alternativamente, verificar el comportamiento observado (que `onnx_dir` del adapter sea el valor esperado) pasando `onnx_dir` explícito en otros tests y confiando en que el test de `MODEL_DIR` default ya existe (`test_init_with_only_bundle_dir_uses_model_dir_default`).

La estrategia concreta (mock vs setattr vs skip) se decide en implementación según el scope mínimo necesario para cubrir SC-002.

### Sobre el import de `os` en `intent_classifier_adapter.py`

Verificar si `os` ya está importado; si no, agregarlo. La resolución de `bundle_dir` desde env ocurre en `__init__`, por lo que el import en el módulo adapter es el punto correcto (no en `config.py`, cuyo `MODEL_DIR` ya maneja su propia resolución).

---

## Artefactos generados

- ✅ `specs/004-env-config-paths/plan.md` — este archivo
- ✅ `specs/004-env-config-paths/research.md` — decisiones de implementación
- ✅ `specs/004-env-config-paths/contracts/classifier-contract.md` — v1.3.0
