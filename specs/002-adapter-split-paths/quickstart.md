# Quickstart — Separar rutas del IntentClassifierAdapter

**Phase**: 1 | **Spec**: [spec.md](./spec.md) | **Plan**: [plan.md](./plan.md) | **Contract v1.1.0**: [contracts/classifier-contract.md](./contracts/classifier-contract.md)

Esta guía permite a quien implemente este feature (`/speckit-implement`) o a quien revise el cambio entender en ≤10 minutos cómo instanciar el adapter v1.1.0, cómo migrar callers existentes y cómo correr los tests nuevos.

---

## 1. Instanciación

### Producción (caso típico)

ONNX vive en `/opt/models/bge-m3-onnx` (default `MODEL_DIR`); bundle vive con el código del repo:

```python
from intent_classifier_adapter import IntentClassifierAdapter

adapter = IntentClassifierAdapter(bundle_dir="/srv/cortex/models/intent_router_v1")
# onnx_dir = MODEL_DIR (default) = /opt/models/bge-m3-onnx
```

### Desarrollo local

Si tienes ambos artefactos en el mismo directorio (porque copiaste el ONNX a tu repo para experimentar):

```python
adapter = IntentClassifierAdapter(
    bundle_dir="./models/intent_router_v1",
    onnx_dir="./models/intent_router_v1",  # mismo path es válido
)
```

### Servidor con ONNX en otra ruta

Si Ops decidió cambiar la ubicación del ONNX (raro, pero el default es configurable):

```python
adapter = IntentClassifierAdapter(
    bundle_dir="/srv/cortex/models/intent_router_v1",
    onnx_dir="/opt/ml/bge-m3-v2",
)
```

---

## 2. Migración desde v1.0.0

### Patrón antiguo (v1.0.0) → patrón nuevo (v1.1.0)

```python
# Antes (v1.0.0):
adapter = IntentClassifierAdapter(classifier_dir="models/intent_router_v1")

# Después (v1.1.0), con onnx_dir == MODEL_DIR:
adapter = IntentClassifierAdapter(bundle_dir="models/intent_router_v1")

# Después (v1.1.0), con paths separados:
adapter = IntentClassifierAdapter(
    bundle_dir="models/intent_router_v1",
    onnx_dir="/opt/models/bge-m3-onnx",
)
```

### Sitios afectados en este repo

- `tests/test_intent_classifier_adapter.py` (líneas 64, 197, 206, 529, 554) — fixtures.
- `docs/PROMPT_INTEGRACION_GB.md` (líneas 112, 116, 195) — snippets ilustrativos.
- `docs/PLAN_INTEGRACION_GB_COLD_START.md` (línea 90) — snippet de cold start.
- `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` — contrato canónico (reemplazar con v1.1.0).
- `specs/001-intent-classifier-adapter/spec.md` — añadir párrafo de cross-ref en sec. "Notes for Planning Phase".

NO tocar `specs/001-intent-classifier-adapter/{quickstart,research,plan,tasks}.md` — son record histórico de v1.0.0.

---

## 3. Tests nuevos: patrón de mock para errores diferenciados

Los tests T024 y T025 existentes ya validan propagación genérica de `FileNotFoundError`/`RuntimeError` desde `__init__`. Para v1.1.0 añadimos dos tests más que distinguen el origen del error **por cuál método del mock raisea**, no por contenido del mensaje (cumple Constitution Principio X y la Assumption explícita de la spec).

### Setup

La fixture `patched_classifier` actual (`tests/test_intent_classifier_adapter.py:38-52`) sigue igual: mockea la clase `IntentClassifier` completa. Los nuevos tests sólo configuran `side_effect` de manera distinta:

```python
def test_init_propagates_when_onnx_dir_invalid(patched_classifier):
    """ONNX malo: el constructor de IntentClassifier raisea ANTES de .load()."""
    patched_classifier.side_effect = FileNotFoundError("model.onnx not found")

    from intent_classifier_adapter import IntentClassifierAdapter

    with pytest.raises(FileNotFoundError):
        IntentClassifierAdapter(
            bundle_dir="/whatever",
            onnx_dir="/missing-onnx",
        )

    # Verificación clave: instance.load NO se invocó porque el constructor falló.
    instance = patched_classifier.return_value
    instance.load.assert_not_called()


def test_init_propagates_when_bundle_dir_invalid(patched_classifier):
    """Bundle malo: el constructor de IntentClassifier construye OK,
    pero .load(bundle_dir) raisea."""
    instance = patched_classifier.return_value
    instance.load.side_effect = FileNotFoundError("tfidf.joblib not found")

    from intent_classifier_adapter import IntentClassifierAdapter

    with pytest.raises(FileNotFoundError):
        IntentClassifierAdapter(
            bundle_dir="/missing-bundle",
            onnx_dir="/whatever",
        )

    # Verificación clave: el constructor de IntentClassifier sí se invocó
    # (con onnx_dir como model_dir) antes de que .load() raiseara.
    patched_classifier.assert_called_once()
    call_kwargs = patched_classifier.call_args.kwargs
    assert call_kwargs.get("model_dir") == "/whatever"
    instance.load.assert_called_once_with("/missing-bundle")
```

### Por qué este patrón

- **No envuelve excepciones**: Principio X. La excepción nativa propaga.
- **No depende de strings de mensaje**: el mensaje viene de `joblib`/`onnxruntime` y puede cambiar entre versiones; tests frágiles si los inspeccionamos.
- **Discrimina por punto de fallo**: el orden de las llamadas en `__init__` (primero `IntentClassifier(model_dir=onnx_dir, ...)`, luego `.load(bundle_dir)`) hace inevitable que el origen del error sea el directorio que estaba mal.

---

## 4. Tests nuevos: parámetro requerido + ambos paths

```python
def test_init_requires_bundle_dir():
    """SC-005: bundle_dir es obligatorio. Sin él, TypeError antes de tocar filesystem."""
    from intent_classifier_adapter import IntentClassifierAdapter

    with pytest.raises(TypeError):
        IntentClassifierAdapter()  # noqa: type checker — el test es justo verificar esto


def test_init_with_separate_paths(patched_classifier):
    """US1 #1: bundle_dir y onnx_dir distintos, ambos válidos → instancia correcta."""
    from intent_classifier_adapter import IntentClassifierAdapter

    adapter = IntentClassifierAdapter(
        bundle_dir="/srv/bundle",
        onnx_dir="/opt/models/bge-m3-onnx",
    )

    assert bool(adapter) is True
    patched_classifier.assert_called_once()
    assert patched_classifier.call_args.kwargs["model_dir"] == "/opt/models/bge-m3-onnx"
    instance = patched_classifier.return_value
    instance.load.assert_called_once_with("/srv/bundle")


def test_init_with_only_bundle_dir_uses_model_dir_default(patched_classifier):
    """US1 #2: omitir onnx_dir → usa MODEL_DIR como default."""
    from intent_classifier_adapter import IntentClassifierAdapter
    from intent_router.config import MODEL_DIR

    adapter = IntentClassifierAdapter(bundle_dir="/srv/bundle")

    assert bool(adapter) is True
    assert patched_classifier.call_args.kwargs["model_dir"] == MODEL_DIR
```

---

## 5. Tests existentes que deben actualizarse (no añadirse)

Las siguientes 5 ubicaciones en `tests/test_intent_classifier_adapter.py` cambian sólo la línea de instanciación; sus aserciones permanecen idénticas:

| Línea original | Cambio |
|---|---|
| `64`: `IntentClassifierAdapter(classifier_dir="/fake/path")` | `IntentClassifierAdapter(bundle_dir="/fake/bundle", onnx_dir="/fake/onnx")` |
| `197`: `IntentClassifierAdapter(classifier_dir="/missing")` | `IntentClassifierAdapter(bundle_dir="/missing-bundle", onnx_dir="/missing-onnx")` (test T024 — propagación genérica de `FileNotFoundError`; queda como cobertura adicional al nuevo test específico de `onnx_dir`) |
| `206`: `IntentClassifierAdapter(classifier_dir="/broken")` | igual que arriba (T025 — `RuntimeError`) |
| `529`: `IntentClassifierAdapter(classifier_dir="/fake")` | `IntentClassifierAdapter(bundle_dir="/fake")` |
| `554`: `IntentClassifierAdapter(classifier_dir="/fake")` | `IntentClassifierAdapter(bundle_dir="/fake")` |

---

## 6. Cómo verificar los criterios de éxito

| SC | Comprobación |
|---|---|
| **SC-001** | Test `test_init_with_separate_paths` pasa. |
| **SC-002** | `inspect.signature(IntentClassifierAdapter.classify_intent)` antes y después del cambio devuelve la misma string. Tests T009, T040–T046 protegen esto automáticamente. |
| **SC-003** | `pytest tests/test_intent_classifier_adapter.py` pasa todas las pruebas de Phase 3–7 sin modificar aserciones. |
| **SC-004** | `grep -n "Versión" specs/001-intent-classifier-adapter/contracts/classifier-contract.md` devuelve `**Versión**: 1.1.0` y la sección "Versionado" tiene la entrada `1.1.0 (2026-05-07)`. |
| **SC-005** | Test `test_init_requires_bundle_dir` pasa. |
| **SC-006** | Tests `test_init_propagates_when_onnx_dir_invalid` y `test_init_propagates_when_bundle_dir_invalid` pasan, cada uno verificando un punto distinto de fallo via `assert_called` / `assert_not_called`. |
| **SC-007** | `grep -rn "classifier_dir" src/ tests/` devuelve cero líneas. (En el contrato y docs queda mencionado dentro de la nota de migración / changelog — se puede excluir con `--exclude-dir=specs --exclude-dir=docs`.) |

---

## 7. Comandos útiles

```bash
# Auditoría previa (debería retornar 0 líneas tras el cambio en src/ y tests/):
grep -rn "classifier_dir" src/ tests/ --exclude-dir=__pycache__

# Correr sólo los tests del adapter:
pytest tests/test_intent_classifier_adapter.py -v

# Correr sólo los tests nuevos del bootstrap:
pytest tests/test_intent_classifier_adapter.py -v -k "init_"

# Verificar que la firma de classify_intent no cambió (debe mostrar idéntico output):
python -c "import inspect; from intent_classifier_adapter import IntentClassifierAdapter; print(inspect.signature(IntentClassifierAdapter.classify_intent))"
```
