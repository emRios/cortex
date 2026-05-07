# Implementation Plan: Separar rutas del IntentClassifierAdapter (bundle_dir + onnx_dir)

**Branch**: `002-adapter-split-paths` | **Date**: 2026-05-07 | **Spec**: [spec.md](./spec.md)
**Input**: Feature specification from `specs/002-adapter-split-paths/spec.md`

## Summary

Cambio quirúrgico al constructor de `IntentClassifierAdapter`: separar el parámetro único `classifier_dir` en dos parámetros explícitos — `bundle_dir` (obligatorio, sin default) para `tfidf.joblib + logreg.joblib + metadata.json`, y `onnx_dir` (default = `intent_router.config.MODEL_DIR`) para el modelo BGE-M3 y su tokenizer.

El contrato `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` se bumpea a v1.1.0 (MINOR): el contrato runtime con GoldenBridge (`classify_intent` + `RouterResult`) permanece byte-idéntico; sólo cambia el bootstrap interno de Cortex. No se introduce compat shim para `classifier_dir` (decisión explícita del usuario; blast radius ≤2 sitios de instanciación).

Los tests existentes mantienen sus aserciones de comportamiento runtime; sólo cambian las fixtures de instanciación. Se añaden tests para los caminos de error nuevos (bundle inválido vs ONNX inválido), distinguidos **por cuál método del mock raisea** (constructor de `IntentClassifier` vs `.load()`), no por el contenido del mensaje.

## Technical Context

**Language/Version**: Python 3.11 (consistente con el resto del repo)
**Primary Dependencies**: scikit-learn (TF-IDF, LogReg), onnxruntime (BGE-M3), transformers (tokenizer), joblib, structlog, pytest
**Storage**: N/A — el cambio sólo toca filesystem en bootstrap (Plano 2). Cero DB.
**Testing**: pytest + `unittest.mock.patch`/`MagicMock` con stubs sintéticos en `tmp_path`; sin modelo real cargado en CI
**Target Platform**: Linux server (`/opt/models/bge-m3-onnx` para ONNX), repo Python para bundle ML
**Project Type**: Library (módulo Python interno consumido por GoldenBridge); single project, sin frontend
**Performance Goals**: Sin cambios respecto a v1.0.0 — el path de turno (Plano 3) es byte-idéntico. Latencia de bootstrap (Plano 2) puede aumentar marginalmente por una stat extra de directorio; no impacta runtime conversacional
**Constraints**: Constitution Principios I (contrato GB inmutable), II (Plano 3 sin DB ni I/O nuevo), IV (validación en activación), X (no silent fallback). Idioma: español en spec/contract/comentarios; identificadores de código en inglés (CLAUDE.md sec. 6)
**Scale/Scope**: Una clase tocada (`IntentClassifierAdapter`); ≤8 fixtures/tests modificadas + 5 tests nuevos; 1 contrato bumpeado; 2 docs operativas actualizadas

## Constitution Check

*GATE: pasa antes de Phase 0 y se re-evalúa tras Phase 1.*

| Principio | Aplica | Cumplimiento | Verificación |
|---|---|---|---|
| **I. Immutable GoldenBridge Contracts** | Sí | ✅ El cambio NO toca `classify_intent()` ni `RouterResult`. Sólo cambia el bootstrap interno de Cortex. | Diff de signature `classify_intent` v1.0.0 vs v1.1.0 = vacío (SC-002). Tests existentes T009, T040–T046 protegen la firma. |
| **II. Three Planes (Strict Separation)** | Sí | ✅ Todo el I/O nuevo (cargar dos paths separados) ocurre en `__init__` (Plano 2). Plano 3 es byte-idéntico. | Test T054 (`no_runtime_model_validation_in_classify_intent`) bloquea regresión de Plano 3. Inspección de source de `classify_intent` confirma cero ramas nuevas. |
| **III. Runtime Snapshot Immutable** | No aplica | El adapter no participa de la cadena de RuntimeSnapshot/decision rules. | — |
| **IV. Validation in Activation** | Sí | ✅ La validación de cada directorio ocurre por las llamadas naturales a `IntentClassifier(model_dir=onnx_dir)` (carga ONNX) y `classifier.load(bundle_dir)` (carga bundle), ambas en `__init__`. | Tests US3 #1 y #2 (mock patrón en research.md) verifican que cada error se origina en su Plano 2 step. |
| **V–IX (Database/Release/Atomicity/Isolation)** | No aplica | El adapter no toca DB, releases ni `RuntimeSnapshot`. | — |
| **X. Adapter Fail-Safe Explicit Reason** | Sí | ✅ Excepciones de `FileNotFoundError`/`RuntimeError` propagan tal cual desde `IntentClassifier` (no se catchean). El caller (bootstrap de GB) decide. | Tests T024, T025 (preservados v1.0.0) + nuevos tests US3 verifican propagación sin envoltorios silenciosos. |
| **XI. Policy Observable Effect** | No aplica | El adapter no implementa policies. | — |

**Resultado**: 0 violations. No requiere Complexity Tracking.

## Project Structure

### Documentation (este feature)

```text
specs/002-adapter-split-paths/
├── plan.md                              # Este archivo
├── research.md                          # Phase 0: auditoría de callers + patrón de tests
├── data-model.md                        # Phase 1: stub (no hay entidades nuevas)
├── quickstart.md                        # Phase 1: cómo migrar callers; cómo correr tests nuevos
├── contracts/
│   └── classifier-contract.md           # Phase 1: contenido completo de v1.1.0 (se aplicará en /implement)
├── checklists/
│   └── requirements.md                  # Creado por /speckit-specify
├── spec.md                              # Creado por /speckit-specify
└── tasks.md                             # Creado por /speckit-tasks (NO por /plan)
```

### Source Code (repo root)

```text
src/
├── intent_classifier_adapter.py         # MODIFICA: __init__ acepta bundle_dir + onnx_dir; sin compat shim
├── intent_router/
│   ├── classifier.py                    # NO TOCAR — IntentClassifier ya separa naturalmente:
│   │                                    #   __init__(model_dir=...) carga ONNX vía load_onnx(model_dir)
│   │                                    #   .load(path) carga tfidf+logreg+metadata
│   ├── config.py                        # NO TOCAR — MODEL_DIR sigue siendo /opt/models/bge-m3-onnx
│   ├── embedder.py                      # NO TOCAR
│   ├── features.py                      # NO TOCAR
│   ├── abstention.py                    # NO TOCAR
│   └── schemas.py                       # NO TOCAR
└── decision_engine/                     # NO TOCAR — adapter del Decision Engine, ortogonal

tests/
└── test_intent_classifier_adapter.py    # MODIFICA: fixtures pasan bundle_dir; +5 tests nuevos
                                         #   (paths separados; solo bundle_dir; bundle_dir faltante;
                                         #    bundle inválido; ONNX inválido)

docs/
├── PROMPT_INTEGRACION_GB.md             # MODIFICA: líneas 112, 116, 195 → bundle_dir + onnx_dir
└── PLAN_INTEGRACION_GB_COLD_START.md    # MODIFICA: línea 90 → bundle_dir + onnx_dir

specs/001-intent-classifier-adapter/
├── spec.md                              # MODIFICA: añadir párrafo de cross-ref en "Notes for Planning Phase"
│                                        #           apuntando a spec 002 / contrato v1.1.0. NO reescribir lógica.
├── contracts/
│   └── classifier-contract.md           # REEMPLAZA: contenido completo de v1.1.0 desde
│                                        #   specs/002-adapter-split-paths/contracts/classifier-contract.md
└── (quickstart.md, research.md, plan.md, tasks.md NO se tocan — son record histórico)
```

**Structure Decision**: Single project. El adapter vive en `src/intent_classifier_adapter.py`, sus tests en `tests/test_intent_classifier_adapter.py`. El bundle ML en repo (`models/intent_router_v1/`) y el ONNX en servidor (`/opt/models/bge-m3-onnx`) son artefactos de runtime, no de código. No requiere reorganización.

## Migración de docs y especificaciones — alcance acotado

Auditoría por grep `classifier_dir|IntentClassifierAdapter` (resumida en `research.md`):

| Archivo | Acción | Justificación |
|---|---|---|
| `src/intent_classifier_adapter.py` | **Modificar** (constructor) | Es el cambio raíz. |
| `tests/test_intent_classifier_adapter.py` | **Modificar** (fixtures + 5 tests nuevos) | FR-009, FR-010. |
| `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` | **Reemplazar** con v1.1.0 | FR-008. Canónico hacia adelante. |
| `specs/001-intent-classifier-adapter/spec.md` | **Anotar** cross-ref en sec. "Notes" | Trazabilidad bidireccional. NO rewrite. |
| `docs/PROMPT_INTEGRACION_GB.md` (L112, L116, L195) | **Modificar** | Doc operativa que muestra el constructor. |
| `docs/PLAN_INTEGRACION_GB_COLD_START.md` (L90) | **Modificar** | Plan de cold start muestra instanciación. |
| `docs/CORTEX_ACUERDOS.md` (L349, L361) | **NO tocar** | Verificado: solo muestran cuerpo de `classify_intent`, no el constructor. |
| `specs/001-intent-classifier-adapter/{quickstart,research,plan,tasks}.md` | **NO tocar** | Record histórico de la implementación de spec 001. Reescribirlo borraría trazabilidad. |
| `docs/CORTEX_FUNCIONAMIENTO.md`, `docs/CORTEX_SPEC.md` | **NO tocar** | Sólo nombran la clase; no muestran constructor. |

## Complexity Tracking

> No hay violations. Sección omitida.
