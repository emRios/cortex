# Phase 0 Research — Separar rutas del IntentClassifierAdapter

**Fecha**: 2026-05-07
**Spec**: [spec.md](./spec.md)
**Plan**: [plan.md](./plan.md)

## Resumen

No hay `[NEEDS CLARIFICATION]` en la spec — el prompt del usuario fue específico (parámetros, defaults, semver, ausencia de compat shim). Esta fase consolida dos investigaciones operativas que sí requieren ser fijadas antes de Phase 1:

1. **Auditoría de callers** de `classifier_dir` y `IntentClassifierAdapter` en el repo (alcance real de migración).
2. **Patrón de tests** para distinguir error de bundle vs error de ONNX sin envolver excepciones (cumple Constitution Principio X: no silent fallback, no wrapping innecesario).

---

## Investigación 1: Auditoría de callers

### Comando ejecutado

```bash
grep -rn "classifier_dir\|IntentClassifierAdapter" src/ tests/ docs/ prompts/ specs/
```

### Sitios que cambian

| Archivo | Líneas | Tipo |
|---|---|---|
| `src/intent_classifier_adapter.py` | 1, 71, 74, 93, 97, 102, 104, 108, 112 | Constructor + log + atributo |
| `tests/test_intent_classifier_adapter.py` | 64, 197, 206, 529, 554 | Fixtures de instanciación |
| `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` | 24, 31, 36 | Contrato a v1.1.0 |
| `docs/PROMPT_INTEGRACION_GB.md` | 112, 116, 195 | Snippets de constructor |
| `docs/PLAN_INTEGRACION_GB_COLD_START.md` | 90 | Snippet de instanciación |

### Sitios que **no** cambian

| Archivo | Líneas | Razón |
|---|---|---|
| `docs/CORTEX_ACUERDOS.md` | 349, 361 | Sólo muestran cuerpo de `classify_intent`, no el constructor (verificado por lectura directa) |
| `docs/CORTEX_FUNCIONAMIENTO.md`, `docs/CORTEX_SPEC.md` | n/a | Sólo nombran la clase; no exponen constructor |
| `specs/001-intent-classifier-adapter/{quickstart,research,plan,tasks}.md` | varias | Record histórico de cómo se implementó spec 001 (v1.0.0). Reescribirlos borra trazabilidad. |
| `specs/001-intent-classifier-adapter/spec.md` | 197 | Sólo dice "~10 lines in main.py" — no menciona `classifier_dir`. Sólo se añade un párrafo de cross-ref a spec 002 en la sección Notes. |
| `src/decision_engine/adapter.py` | n/a | `DecisionEngineAdapter` es ortogonal; no comparte el path del bundle ni del ONNX. |

### Decisión

- **Decision**: Tocar 7 archivos (1 código, 1 test, 1 contrato, 2 docs operativas, 1 anotación a spec 001 spec.md, 1 archivo de `specs/002-adapter-split-paths/contracts/`).
- **Rationale**: La auditoría confirma que la conflación está aislada en estas 7 superficies. Spec 001 quedará como record histórico inalterado salvo el cross-ref; el contrato es el único artefacto canónico de spec 001 que se actualiza porque vive hacia adelante (es la fuente de verdad para callers nuevos).
- **Alternatives considered**:
  - *Reescribir quickstart/research/tasks de spec 001*: descartado. Esos documentos describen la implementación histórica de v1.0.0; reescribirlos pierde trazabilidad de cómo se llegó a la decisión inicial.
  - *Añadir compat shim que acepte `classifier_dir=` como alias*: descartado por el usuario en el prompt original. Blast radius ≤2 sitios reales (tests + 1 main.py futuro), no justifica la deuda.

---

## Investigación 2: Patrón de tests para errores diferenciados (US3)

### Problema

US3 / FR-010 / SC-006 exigen tests donde:
- Bundle inválido → excepción cuya causa permite identificar que el problema es del bundle.
- ONNX inválido → excepción cuya causa permite identificar que el problema es del ONNX.

El **assumption explícita** en la spec es: la diferenciación NO requiere catchear y re-lanzar (eso violaría Principio X). Debe surgir naturalmente del orden de carga.

### Análisis del código actual

Tras la separación, `__init__` ejecuta dos llamadas en este orden:

```python
self.classifier = IntentClassifier(model_dir=onnx_dir, threshold=..., margin=...)
#                  └─ load_onnx(model_dir) en su __init__ ─ raisea si ONNX/tokenizer faltan
self.classifier.load(bundle_dir)
#                    └─ joblib.load + json.loads ─ raisea si tfidf/logreg/metadata faltan
```

Esto significa que **la posición en el bootstrap identifica el origen** del error sin necesidad de wrappers:
- Si raisea la línea de `IntentClassifier(...)` → ONNX está mal.
- Si raisea la línea de `.load(...)` → bundle está mal.

### Patrón de mock para los tests

La fixture actual `patched_classifier` en `tests/test_intent_classifier_adapter.py:38-52` mockea sólo el constructor (`mock_cls.return_value`). Para distinguir los dos caminos de error necesitamos dos modos de fallo:

```python
# Caso 1: ONNX inválido — el constructor de IntentClassifier raisea
patched_classifier.side_effect = FileNotFoundError("model.onnx not found")
# El test verifica: la excepción se origina antes de llamar a .load()

# Caso 2: bundle inválido — el constructor sí construye, pero .load() raisea
instance = patched_classifier.return_value
instance.load.side_effect = FileNotFoundError("tfidf.joblib not found")
# El test verifica: el constructor se invocó (ONNX OK) y .load() raiseó (bundle KO)
```

### Decisión

- **Decision**: Añadir dos tests nuevos a `tests/test_intent_classifier_adapter.py`:
  - `test_init_propagates_when_onnx_dir_invalid` — usa `patched_classifier.side_effect = FileNotFoundError(...)` y verifica que `instance.load` **no** fue llamado (el error ocurrió antes).
  - `test_init_propagates_when_bundle_dir_invalid` — usa `instance.load.side_effect = FileNotFoundError(...)` y verifica que el constructor de `IntentClassifier` **sí** fue llamado (con `model_dir=onnx_dir`) antes de que `load(bundle_dir)` raiseara.
- **Rationale**: Discrimina el origen del error sin envolver excepciones (cumple Principio X), y sin construir mensajes "marcados" desde el adapter (cumple "no invented requirements"). Los tests T024/T025 existentes (que ya validan propagación genérica) se renombran o se mantienen como cobertura adicional.
- **Alternatives considered**:
  - *Catch + re-raise con tipo específico (`BundleError`/`OnnxError`)*: descartado. Inventa tipos de excepción sin necesidad real; la posición en el bootstrap ya discrimina; viola Principio X.
  - *Inspeccionar el contenido del mensaje (`"bundle" in str(exc)`)*: descartado. Frágil; depende de cadenas literales que no controlamos (vienen de `joblib`/`onnxruntime`/sistema).
  - *Mockear `load_onnx` directamente en `intent_router.embedder`*: alternativa más profunda; descartada porque el mock al nivel de `IntentClassifier` es suficiente y mantiene los tests cerca del adapter.

### Implicación para Phase 1

La fixture `patched_classifier` debe quedar tal cual está (mockea la clase entera). Los dos tests nuevos no requieren una nueva fixture — sólo configurar `side_effect` de manera diferente en cada test. Esto se documenta en `quickstart.md` para que `/speckit-implement` no invente algo más complejo.

---

## Investigación 3 (cierre): semver del contrato

### Contexto

El usuario pidió bump v1.0.0 → **v1.1.0** (MINOR). Estrictamente, eliminar `classifier_dir` del constructor sin alias es un break para callers internos del adapter, lo que normalmente sería MAJOR.

### Decisión

- **Decision**: Mantener el bump como MINOR (v1.1.0).
- **Rationale**: Constitution Principio I declara *"Immutable GoldenBridge Contracts"*. El contrato versionado en `classifier-contract.md` es **el contrato runtime con GB**, no el contrato de instanciación. Los componentes inmutables (firma `classify_intent`, estructura `RouterResult`, semántica de campos) son byte-idénticos. El constructor es bootstrap interno de Cortex; cambiarlo no requiere coordinación con GB. La política semver del contrato refleja esa asimetría: MAJOR está reservado para cambios que afectan al runtime de GB.
- **Alternatives considered**:
  - *v2.0.0 (MAJOR)*: descartado. Sobre-señalaría disrupción y obligaría coordinación innecesaria con GB cuando este cambio no afecta a GB en absoluto.
  - *v1.0.1 (PATCH)*: descartado. PATCH es para clarificaciones sin cambio semántico; aquí sí cambia la firma del constructor.
- **Documentación del bump**: se añade en `contracts/classifier-contract.md` sección "Versionado" con entrada `1.1.0 (2026-05-07): split classifier_dir → bundle_dir + onnx_dir` y nota explícita "el contrato runtime con GB es invariante respecto a v1.0.0".

---

## Resultado

- ✅ Cero `NEEDS CLARIFICATION` resueltos (no había).
- ✅ Auditoría completa: 5 archivos modifican, 7 confirmados sin cambios.
- ✅ Patrón de tests fijado: discriminación por punto de fallo, no por wrapping.
- ✅ Decisión de semver justificada explícitamente para Phase 1.

Listos para Phase 1 (data-model.md mínimo + contracts/classifier-contract.md con contenido completo de v1.1.0 + quickstart.md con el patrón de tests y la migración de callers).
