# Implementation Plan: Validación de Integridad del Adapter en Bootstrap

**Branch**: `003-adapter-bootstrap-validation` | **Date**: 2026-05-07 | **Spec**: [spec.md](spec.md)
**Input**: Feature specification from `specs/003-adapter-bootstrap-validation/spec.md`

---

## Summary

Añadir tres validaciones de integridad en `IntentClassifierAdapter.__init__` (Plano 2 de ejecución): (1) versión de bundle soportada, (2) coherencia de clases entre `metadata.json` y `clf.classes_`, (3) compatibilidad de dimensión de embedding entre ONNX y LogReg. Cada validación levanta una excepción tipada nueva antes del log `model_load_success`. El contrato runtime (`classify_intent` + `RouterResult`) es byte-idéntico a v1.1.0. El contrato `classifier-contract.md` se bumpeará a v1.2.0.

---

## Technical Context

**Language/Version**: Python 3.11+
**Primary Dependencies**: scikit-learn (LogisticRegression, FeatureUnion), onnxruntime, structlog, pytest, unittest.mock
**Storage**: N/A — validaciones operan sobre objetos ya cargados en memoria (Plano 2)
**Testing**: pytest con mocks (no modelo real); `structlog.testing.capture_logs()` para verificar orden de logs
**Target Platform**: Linux server (misma plataforma que el adapter actual)
**Project Type**: Librería interna / módulo Python
**Performance Goals**: Las tres validaciones se ejecutan exactamente una vez en bootstrap; impacto en latencia de turno = cero (Plano 3 invariante)
**Constraints**: Sin cambios en `classify_intent` ni `RouterResult` (Constitution Principio I); sin cambios en `IntentClassifier` (fuera de scope)
**Scale/Scope**: Un módulo (`intent_classifier_adapter.py`), un archivo de tests, un contrato, una sección de docs

---

## Constitution Check

| Principio | Check | Estado |
|---|---|---|
| **I — Contratos GB inmutables** | `classify_intent` y `RouterResult` no cambian | ✅ PASS |
| **II — Tres planos separados** | Validaciones solo en `__init__` (Plano 2); cero lógica nueva en Plano 3 | ✅ PASS |
| **IV — Validación en activación, no en turno** | Exactamente una vez en bootstrap, nunca en `classify_intent` | ✅ PASS |
| **X — Fallo explícito sin fallback silencioso** | Las tres excepciones propagan; no hay catch ni degradación silenciosa | ✅ PASS |

**Resultado**: Todos los gates pasan. No se requiere justificación de complejidad.

---

## Project Structure

### Documentation (this feature)

```text
specs/003-adapter-bootstrap-validation/
├── plan.md              # Este archivo
├── research.md          # Decisiones de diseño (versión campo, acceso metadata, etc.)
├── spec.md              # Feature specification
├── quickstart.md        # Guía de uso y manejo de errores
├── contracts/
│   └── classifier-contract.md   # v1.2.0 (reemplaza al de spec 002)
├── checklists/
│   └── requirements.md
└── tasks.md             # Generado por /speckit-tasks
```

### Source Code (repository root)

```text
src/
└── intent_classifier_adapter.py     # MODIFICAR: añadir excepciones + validaciones en __init__

tests/
└── test_intent_classifier_adapter.py  # MODIFICAR: añadir 4 test cases nuevos

docs/
└── CORTEX_FUNCIONAMIENTO.md           # MODIFICAR: sección carga de modelos

specs/
└── 003-adapter-bootstrap-validation/
    └── contracts/
        └── classifier-contract.md     # CREAR: v1.2.0 (canónico temporal hasta implement)
```

**Structure Decision**: Single project, modificación quirúrgica. Solo se tocan los 3 archivos de código más el contrato.

---

## Design

### Excepciones (añadir al principio de `intent_classifier_adapter.py`, antes de `RouterResult`)

```python
SUPPORTED_BUNDLE_VERSIONS: frozenset[int] = frozenset({1})

class AdapterBootstrapError(Exception):
    """Clase base para fallos de validación de integridad en bootstrap."""

class UnsupportedBundleVersionError(AdapterBootstrapError):
    """Version en metadata.json no está en SUPPORTED_BUNDLE_VERSIONS."""

class BundleIntegrityError(AdapterBootstrapError):
    """metadata.classes y clf.classes_ no coinciden."""

class EmbedderDimensionMismatchError(AdapterBootstrapError):
    """Dimensión de embedding ONNX incompatible con LogisticRegression."""
```

### Validaciones en `__init__` (insertar después de `self.classifier.load(bundle_dir)`, antes del log `model_load_success`)

```python
# --- Validaciones de integridad (Plano 2 — una vez, no en turno) ---
# json.JSONDecodeError propaga sin envolver si metadata.json está malformado
# (no es error de integridad de bundle sino de corrupción de archivo)
metadata = json.loads((Path(bundle_dir) / "metadata.json").read_text(encoding="utf-8"))

# Validación 1: versión de bundle (campo es int, ej. 1)
version = metadata.get("version")
if version not in SUPPORTED_BUNDLE_VERSIONS:
    raise UnsupportedBundleVersionError(
        f"Bundle version '{version}' not supported. "
        f"Supported versions: {sorted(SUPPORTED_BUNDLE_VERSIONS)}. "
        f"Bundle dir: {bundle_dir}"
    )

# Validación 2: coherencia de clases
metadata_classes = set(metadata.get("classes", []))
clf_classes = set(self.classifier.clf.classes_)
if metadata_classes != clf_classes:
    diff = metadata_classes.symmetric_difference(clf_classes)
    raise BundleIntegrityError(
        f"Bundle integrity check failed: metadata.classes and clf.classes_ differ. "
        f"metadata count: {len(metadata_classes)}, clf count: {len(clf_classes)}. "
        f"Diff (symmetric): {diff}. "
        f"Bundle dir: {bundle_dir}"
    )

# Validación 3: dimensión de embedding
emb = embed_batch(["test"], self.classifier.tokenizer, self.classifier.session)
observed_dim = emb.shape[1]
expected_dim = (
    self.classifier.clf.n_features_in_
    - self.classifier.tfidf.transform(["test"]).shape[1]
)
if observed_dim != expected_dim:
    raise EmbedderDimensionMismatchError(
        f"Embedding dimension mismatch. "
        f"Observed (ONNX output): {observed_dim}, Expected by LogReg: {expected_dim}. "
        f"Bundle dir: {bundle_dir}. ONNX dir: {onnx_dir}. "
        f"Suggested action: Retrain the bundle with the ONNX model at onnx_dir, "
        f"or use the ONNX model that matches the bundle's embedding dimension."
    )
```

**Nota**: `embed_batch` se importa a nivel de módulo en `intent_classifier_adapter.py` (no dentro de `__init__`) para que el mock en tests funcione con `patch("intent_classifier_adapter.embed_batch")`.

### Estrategia de tests

Los 4 test cases nuevos en `tests/test_intent_classifier_adapter.py` usan:
- `patch("intent_classifier_adapter.IntentClassifier")` — mock estándar del adapter
- `tmp_path` (pytest fixture) — para crear `metadata.json` controlado con `version: int`
- `patch("intent_classifier_adapter.embed_batch")` — para controlar dimensión ONNX
- `structlog.testing.capture_logs()` — para verificar ausencia de `model_load_success`

Cada test de fallo verifica:
1. Que se levanta la excepción correcta con el tipo correcto.
2. Que el log `model_load_success` NO aparece en los logs capturados.

### Clarificaciones incorporadas post-spec (sesión 2026-05-07)

- `version` en `metadata.json` es `int` (ej. `1`), no semver string. `SUPPORTED_BUNDLE_VERSIONS: frozenset[int]`. Test de versión inválida usa `{"version": 99}`.
- `metadata.json` malformado (JSON inválido) → `json.JSONDecodeError` propaga sin envolver. No es error de integridad, es corrupción de archivo.

---

## Complexity Tracking

> No hay violaciones de la Constitution. Sin tabla requerida.
