# Quickstart: Validación de Integridad del Adapter en Bootstrap

**Feature**: `003-adapter-bootstrap-validation`
**Versión del contrato**: `classifier-contract.md` v1.2.0

---

## ¿Qué cambia?

`IntentClassifierAdapter.__init__` ahora ejecuta tres validaciones antes de marcarse como listo. Si alguna falla, se levanta una excepción tipada antes de emitir el log `model_load_success`.

El contrato runtime (`classify_intent` + `RouterResult`) es **byte-idéntico** a v1.1.0.

---

## Cómo manejar los errores en arranque

```python
from intent_classifier_adapter import (
    IntentClassifierAdapter,
    AdapterBootstrapError,
    UnsupportedBundleVersionError,
    BundleIntegrityError,
    EmbedderDimensionMismatchError,
)

try:
    adapter = IntentClassifierAdapter(
        bundle_dir="models/intent_router_v1",
        onnx_dir="/opt/models/bge-m3-onnx",
    )
except UnsupportedBundleVersionError as e:
    # Bundle con versión incompatible. Actualizar bundle o el adapter.
    raise SystemExit(f"[FATAL] {e}") from e
except BundleIntegrityError as e:
    # Clases en metadata.json y clf no coinciden. Bundle corrompido o desactualizado.
    raise SystemExit(f"[FATAL] {e}") from e
except EmbedderDimensionMismatchError as e:
    # ONNX y bundle entrenados con dimensiones distintas. Necesitan ser coherentes.
    raise SystemExit(f"[FATAL] {e}") from e
except AdapterBootstrapError as e:
    # Catch genérico para cualquier fallo de integridad futuro.
    raise SystemExit(f"[FATAL] {e}") from e
```

---

## Interpretación de errores

### `UnsupportedBundleVersionError`

```
Bundle version '99' not supported.
Supported versions: [1].
Bundle dir: models/intent_router_v1
```

**Acción**: El bundle fue serializado con una versión no reconocida por este adapter. Usar un bundle serializado con versión soportada, o actualizar el adapter para soportar la nueva versión.

### `BundleIntegrityError`

```
Bundle integrity check failed: metadata.classes and clf.classes_ differ.
metadata count: 8, clf count: 7
Diff (symmetric): {'extra_class'}
Bundle dir: models/intent_router_v1
```

**Acción**: `metadata.json` y `logreg.joblib` no son coherentes entre sí. El bundle puede estar corrompido o fue ensamblado manualmente de manera incorrecta. Re-serializar el bundle completo con `IntentClassifier.save()`.

### `EmbedderDimensionMismatchError`

```
Embedding dimension mismatch.
Observed (ONNX output): 768, Expected by LogReg: 1024.
Bundle dir: models/intent_router_v1
ONNX dir: /opt/models/bge-m3-onnx
Suggested action: Retrain the bundle with the ONNX model at onnx_dir, or
                  use the ONNX model that matches the bundle's embedding dimension.
```

**Acción**: El modelo ONNX en `onnx_dir` produce embeddings de dimensión distinta a la que el LogReg espera. O bien re-entrenar el bundle con el ONNX actual, o bien usar el ONNX correcto para ese bundle.

---

## Sin cambios en runtime

```python
# Esto no cambia — Plano 3 byte-idéntico a v1.1.0
result = await adapter.classify_intent(
    transcript="cliente quiere pagar",
    current_state="ESCUCHA_CLIENTE",
    transitions={"acepta_pagar": "@decision_engine"},
)
# result: RouterResult(intent="promesa_pago", confidence=0.92, ...)
```

---

## Tests unitarios

Los tests usan mocks — no requieren modelo real ni filesystem:

```bash
pytest tests/test_intent_classifier_adapter.py -v
```

Los 4 casos cubiertos:
1. `UnsupportedBundleVersionError` — versión de bundle incompatible
2. `BundleIntegrityError` — clases metadata ≠ clases clf
3. `EmbedderDimensionMismatchError` — dim ONNX ≠ dim esperada
4. Happy path — todas las validaciones pasan, `model_load_success` emitido
