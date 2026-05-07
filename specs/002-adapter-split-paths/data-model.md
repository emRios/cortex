# Data Model — Separar rutas del IntentClassifierAdapter

**Phase**: 1 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md)

## Stub intencional

Este feature **no introduce entidades de dominio nuevas**. No hay tablas, dataclasses, modelos persistentes ni objetos compartidos creados por este cambio. Toda la información estructural relevante vive en:

- **Constructor de `IntentClassifierAdapter`** (parámetros y semántica): documentada en [`contracts/classifier-contract.md`](./contracts/classifier-contract.md) v1.1.0, sección "Constructor".
- **`RouterResult`** (dataclass de retorno): inmutable y byte-idéntico a v1.0.0; ver [`contracts/classifier-contract.md`](./contracts/classifier-contract.md) sección "Estructura: RouterResult".

## Constantes referenciadas (no nuevas)

| Símbolo | Origen | Rol en este feature |
|---|---|---|
| `intent_router.config.MODEL_DIR` | `src/intent_router/config.py:18` | Default de `onnx_dir` (`/opt/models/bge-m3-onnx`). NO se redefine ni se renombra. |
| `intent_router.config.DEFAULT_THRESHOLD`, `DEFAULT_MARGIN` | `src/intent_router/config.py` | Defaults de `threshold`/`margin` del constructor. Sin cambios. |
| `BUNDLE_TFIDF`, `BUNDLE_LOGREG`, `BUNDLE_METADATA` | `src/intent_router/classifier.py:35-37` | Nombres de fichero esperados en `bundle_dir`. Sin cambios. |

## Justificación del stub

El template estándar de `/speckit-plan` espera una sección de data model. Aquí se documenta su ausencia explícitamente para evitar que `/speckit-implement` invente entidades o estructuras especulativas (CLAUDE.md sec. 2: "No abstractions for single-use code").
