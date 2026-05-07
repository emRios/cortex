# Feature Specification: Separar rutas del IntentClassifierAdapter (bundle_dir + onnx_dir)

**Feature Branch**: `002-adapter-split-paths`
**Created**: 2026-05-07
**Status**: Draft
**Source of Truth**: `docs/CORTEX_ACUERDOS.md` (sec. 3 Integración 1) + `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` (v1.0.0 → v1.1.0)
**Predecesor**: `specs/001-intent-classifier-adapter/` (Fase 1, contrato v1.0.0). Esta spec entrega el bump de contrato v1.1.0; spec 001 permanece como referencia histórica del adapter base.

---

## Contexto y Problema

El `IntentClassifierAdapter` actual recibe un único parámetro `classifier_dir` que se usa simultáneamente para localizar **dos artefactos físicamente distintos**:

1. **Bundle ML versionado en repo** (`tfidf.joblib`, `logreg.joblib`, `metadata.json`) — pesa ~MB, es resultado del entrenamiento, vive en `models/intent_router_v1/`.
2. **Modelo ONNX BGE-M3** (`model.onnx` + `tokenizer.json` + ficheros de tokenizer) — pesa GB, lo gestiona Ops, vive en el servidor en `/opt/models/bge-m3-onnx`.

En desarrollo local ambos pueden coexistir en un mismo directorio, pero en el servidor **el ONNX no se mueve** (ver `src/intent_router/config.py:18` — `MODEL_DIR = Path("/opt/models/bge-m3-onnx")`) y el bundle vive con el código del repo. La conflación impide ese layout y obliga a workarounds (symlinks, copias, mounts) cada vez que se despliega.

El cambio separa los dos parámetros en el constructor del adapter, manteniendo intacto el contrato de runtime con GoldenBridge (`classify_intent()` y `RouterResult` no cambian). Por eso el bump del contrato es **v1.0.0 → v1.1.0** (MINOR): el contrato runtime hacia GB es el mismo; sólo cambia el bootstrap de Cortex.

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Ops despliega el adapter con ONNX en su ubicación canónica del servidor (Priority: P1)

El equipo de operaciones despliega el adapter en producción. El ONNX BGE-M3 ya vive en `/opt/models/bge-m3-onnx` (gestionado por Ops, no por el repo). El bundle ML (`tfidf.joblib`, `logreg.joblib`, `metadata.json`) vive en el directorio del repo (p. ej. `models/intent_router_v1/`). El adapter debe instanciarse apuntando explícitamente a cada uno sin requerir que ambos estén en la misma carpeta.

**Why this priority**: Sin esta separación el despliegue requiere copiar el bundle a `/opt/models/bge-m3-onnx` o el ONNX al repo. Ambos rompen el modelo operativo actual (ONNX inmutable en servidor, bundle versionado en git). Es el bloqueante real que motiva la spec.

**Independent Test**: Crear dos directorios temporales en filesystems distintos, colocar el bundle en uno y el ONNX/tokenizer en el otro; instanciar `IntentClassifierAdapter(bundle_dir=A, onnx_dir=B)`; verificar que `__init__` retorna sin errores y `bool(adapter) is True`.

**Acceptance Scenarios**:

1. **Given** bundle en `/srv/cortex/models/intent_router_v1/` y ONNX en `/opt/models/bge-m3-onnx/`, **When** se llama `IntentClassifierAdapter(bundle_dir="/srv/cortex/models/intent_router_v1", onnx_dir="/opt/models/bge-m3-onnx")`, **Then** la instancia se construye correctamente y queda lista para `classify_intent()`.
2. **Given** sólo se pasa `bundle_dir` (porque ONNX está en su default `/opt/models/bge-m3-onnx`), **When** se llama `IntentClassifierAdapter(bundle_dir="/srv/cortex/models/intent_router_v1")`, **Then** la instancia usa `MODEL_DIR` como `onnx_dir` y se construye correctamente.
3. **Given** falta `bundle_dir`, **When** se llama `IntentClassifierAdapter()` sin argumentos, **Then** se levanta `TypeError` indicando que `bundle_dir` es obligatorio (no hay default sensato para artefactos versionados con código).

---

### User Story 2 - GoldenBridge sigue invocando el adapter sin tocar su flujo de turno (Priority: P1)

GoldenBridge llama `await adapter.classify_intent(transcript, current_state, transitions, ...)` en cada turno. Esa firma y el `RouterResult` que retorna **no cambian**. Sólo cambia la línea de bootstrap donde se construye el adapter (de un parámetro a dos).

**Why this priority**: Es el invariante de Constitution Principio I (Immutable GoldenBridge Contracts) y el motivo por el que el bump es MINOR y no MAJOR. Si la firma de runtime cambiara, el contrato sería v2.0.0 e implicaría coordinación con GB.

**Independent Test**: Tomar el test suite existente de spec 001 (`tests/test_intent_classifier_adapter.py`) y verificar que todos los casos `classify_intent()` pasan sin modificaciones de aserción — sólo cambia la fixture/instanciación del adapter.

**Acceptance Scenarios**:

1. **Given** un adapter instanciado con `bundle_dir` y `onnx_dir` separados, **When** GB llama `await adapter.classify_intent(transcript="cliente paga todo", current_state="ESCUCHA_CLIENTE", transitions={...})`, **Then** retorna `RouterResult(intent=..., confidence=..., latency_ms=..., transition=None, extracted=None)` igual que en v1.0.0.
2. **Given** `transcript=""`, **When** se invoca `classify_intent`, **Then** retorna `RouterResult()` (todos los campos en default), idéntico a v1.0.0.
3. **Given** la signature pública de `classify_intent` se inspecciona vía `inspect.signature`, **When** se compara contra v1.0.0, **Then** todos los parámetros, defaults y tipos son **exactamente iguales** (zero diff).

---

### User Story 3 - Falla rápido y con mensaje claro cuando alguna ruta es inválida (Priority: P1)

Si el bundle no contiene `tfidf.joblib`/`logreg.joblib`/`metadata.json`, o si el directorio ONNX no contiene los ficheros del modelo/tokenizer, la instanciación debe fallar inmediatamente (Plano 2: bootstrap/reload, per Constitution Principio IV) con un mensaje que **indique cuál de los dos directorios está mal**. Esto evita arrancar GoldenBridge con un adapter roto y reduce el tiempo de diagnóstico en despliegues.

**Why this priority**: Constitution Principio IV (validación en activación, no en turno) + Principio X (no silent fallback). Si el adapter fallara silenciosamente en runtime, el Plano 3 quedaría comprometido y el debugging sería costoso. La fail-fast con mensaje específico es un requisito operativo.

**Independent Test**: Construir tres escenarios — (a) `bundle_dir` sin los joblib, (b) `onnx_dir` sin `model.onnx`, (c) ambos válidos — y verificar que (a) y (b) levantan excepciones cuyo mensaje identifica el directorio culpable; (c) construye correctamente.

**Acceptance Scenarios**:

1. **Given** `bundle_dir` apunta a un directorio sin `tfidf.joblib`, **When** se instancia el adapter, **Then** se propaga una excepción cuya causa permite identificar que el problema está en el bundle (no en el ONNX).
2. **Given** `onnx_dir` apunta a un directorio sin `model.onnx`, **When** se instancia el adapter, **Then** se propaga una excepción cuya causa permite identificar que el problema está en el ONNX (no en el bundle).
3. **Given** ambos directorios válidos pero en filesystems distintos, **When** se instancia el adapter, **Then** la construcción es exitosa.

---

### User Story 4 - Auditor lee el contrato y entiende el cambio v1.0.0 → v1.1.0 (Priority: P2)

Un revisor (otro desarrollador, auditor de seguridad, o el propio equipo a futuro) abre `specs/001-intent-classifier-adapter/contracts/classifier-contract.md`, ve la sección de versionado, y entiende:
- Qué cambió entre v1.0.0 y v1.1.0
- Qué se mantiene inmutable (contrato runtime con GB)
- Por qué el bump es MINOR y no MAJOR
- Cómo migrar callers existentes (de `classifier_dir=X` a `bundle_dir=X, onnx_dir=Y`)

**Why this priority**: La trazabilidad del contrato es requisito de Constitution Principio I. Un cambio sin changelog rompe la auditabilidad incluso si la implementación es correcta.

**Independent Test**: Leer el contrato actualizado y validar que un desarrollador nuevo puede:
1. Identificar la versión actual (v1.1.0).
2. Encontrar la entrada del changelog para v1.1.0 con fecha y descripción.
3. Ver el ejemplo de migración del constructor.
4. Confirmar que la sección de `classify_intent()` y `RouterResult` no cambió respecto a v1.0.0.

**Acceptance Scenarios**:

1. **Given** el contrato en `specs/001-intent-classifier-adapter/contracts/classifier-contract.md`, **When** se lee la sección de versionado, **Then** aparece la entrada `1.1.0 (2026-05-07): split classifier_dir → bundle_dir + onnx_dir`.
2. **Given** un caller existente con `IntentClassifierAdapter(classifier_dir=X)`, **When** consulta el contrato v1.1.0, **Then** encuentra una nota explícita de migración indicando los nuevos nombres de parámetro y ausencia de compat shim.
3. **Given** la sección "Estructura: RouterResult" del contrato, **When** se compara con v1.0.0, **Then** el diff es vacío (contrato runtime inmutable).

---

### Edge Cases

- ¿Qué pasa si `bundle_dir` y `onnx_dir` apuntan al mismo directorio (compatibilidad con dev local que tiene todo junto)? → Soportado: el adapter no exige que sean distintos; sólo separa qué se carga de dónde.
- ¿Qué pasa si `bundle_dir` es un `pathlib.Path` en lugar de `str`? → Soportado: ambos parámetros aceptan `str | Path`, igual que en v1.0.0 (`MODEL_DIR` ya es `Path`).
- ¿Qué pasa con callers existentes que usan `classifier_dir=`? → Romperán intencionalmente. No hay compat shim porque el usuario lo descartó explícitamente; la migración es: reemplazar `classifier_dir=X` por `bundle_dir=X, onnx_dir=Y` (o sólo `bundle_dir=X` si Y == `MODEL_DIR`).
- ¿Qué pasa si `onnx_dir` no se pasa en producción? → Usa `MODEL_DIR = /opt/models/bge-m3-onnx`. Si ese path no existe en la máquina, la instanciación falla con error de ONNX (US3 #2).

---

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El constructor de `IntentClassifierAdapter` MUST aceptar dos parámetros de ruta separados con la siguiente semántica:
  - `bundle_dir`: directorio que contiene `tfidf.joblib`, `logreg.joblib` y `metadata.json`. **Obligatorio** (sin default).
  - `onnx_dir`: directorio que contiene el modelo ONNX BGE-M3 y su tokenizer. **Default**: el valor existente de `intent_router.config.MODEL_DIR` (`/opt/models/bge-m3-onnx`).
- **FR-002**: El constructor MUST eliminar el parámetro `classifier_dir` por completo (sin alias, sin shim de compatibilidad, sin warning de deprecación).
- **FR-003**: El adapter MUST cargar el modelo ONNX y el tokenizer desde `onnx_dir` y los artefactos del bundle (TF-IDF, LogReg, metadata) desde `bundle_dir`, en directorios potencialmente distintos sin requerir que coincidan.
- **FR-004**: El adapter MUST validar la disponibilidad de ambos artefactos en `__init__` (Constitution Principio IV); si `bundle_dir` o `onnx_dir` no contienen los ficheros esperados, la instanciación MUST fallar con una excepción cuya causa identifique cuál de los dos directorios es el problema.
- **FR-005**: La firma del método `classify_intent()` MUST permanecer **byte-for-byte idéntica** a v1.0.0 (mismos 9 parámetros, mismos defaults, mismo tipo de retorno `RouterResult`, mismo `async def`).
- **FR-006**: La estructura del dataclass `RouterResult` MUST permanecer inmutable respecto a v1.0.0 (mismos 5 campos, mismos tipos, `frozen=True`).
- **FR-007**: El adapter MUST seguir siendo truthy (`bool(adapter) is True`) tras un `__init__` exitoso (regresión de FR-010 en spec 001).
- **FR-008**: El contrato `specs/001-intent-classifier-adapter/contracts/classifier-contract.md` MUST actualizarse a versión `1.1.0` con:
  - Entrada en la sección "Versionado" con fecha y resumen del cambio.
  - Bloque de constructor actualizado con los nuevos parámetros.
  - Nota explícita de migración (qué cambia para callers existentes).
  - Texto sin cambios para `classify_intent()` y `RouterResult` (verificable por diff).
- **FR-009**: Los tests de regresión existentes en `tests/test_intent_classifier_adapter.py` MUST actualizarse para usar la nueva signature del constructor; los assertions de `classify_intent()` y `RouterResult` MUST permanecer sin cambios.
- **FR-010**: La suite de tests MUST cubrir explícitamente: (a) instanciación con ambos paths separados, (b) instanciación sólo con `bundle_dir` (usando default de `onnx_dir`), (c) `bundle_dir` faltante levanta `TypeError`, (d) bundle inválido levanta excepción identificable, (e) ONNX inválido levanta excepción identificable.
- **FR-011**: Documentos de boundary y contexto del adapter que mencionen `classifier_dir` MUST actualizarse para reflejar la nueva nomenclatura. Lista mínima a auditar:
  - `specs/001-intent-classifier-adapter/spec.md` (sección Notes / cross-reference)
  - `specs/001-intent-classifier-adapter/contracts/classifier-contract.md`
  - Cualquier referencia a `classifier_dir` en `docs/` (auditar con grep durante /speckit-plan).
- **FR-012**: El cambio MUST NO requerir modificaciones en GoldenBridge salvo la línea (~1 línea) que pasa `bundle_dir` y opcionalmente `onnx_dir` en la instanciación del adapter (dentro del scope acotado de Acuerdos sec. 11 Fase 1).
- **FR-013**: El cambio MUST NO introducir queries a DB ni I/O adicional en el path de turno (Plano 3); todo el I/O de filesystem ocurre en `__init__` (Plano 2).

### Key Entities

- **`bundle_dir`** (parámetro de constructor): ruta al directorio del bundle ML versionado con código (`tfidf.joblib`, `logreg.joblib`, `metadata.json`). Tipo: `str | Path`. Sin default.
- **`onnx_dir`** (parámetro de constructor): ruta al directorio del modelo ONNX BGE-M3 + tokenizer. Tipo: `str | Path`. Default: `intent_router.config.MODEL_DIR`.
- **Contrato `classifier-contract.md`**: documento versionado que define la interfaz pública del adapter. Pasa de v1.0.0 a v1.1.0.
- **Bundle ML**: conjunto inseparable `tfidf.joblib + logreg.joblib + metadata.json` (los tres deben provenir del mismo run de entrenamiento — `metadata.json` lo identifica).

---

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: El adapter puede instanciarse con `bundle_dir` y `onnx_dir` apuntando a directorios distintos en el servidor (validado por test de integración en `tests/test_intent_classifier_adapter.py`).
- **SC-002**: La firma de `classify_intent()` (parámetros, defaults, tipos, retorno) es **byte-idéntica** entre v1.0.0 y v1.1.0, verificable mediante `inspect.signature` o diff textual.
- **SC-003**: El 100% de los assertions de comportamiento runtime de la suite v1.0.0 pasan en v1.1.0 sin modificaciones (sólo cambia la fixture/setup de instanciación).
- **SC-004**: El contrato `classifier-contract.md` muestra explícitamente la versión `1.1.0`, una entrada en su changelog con fecha `2026-05-07`, y una sección de migración para callers existentes.
- **SC-005**: La instanciación con `bundle_dir` faltante (`IntentClassifierAdapter()`) levanta `TypeError` antes de tocar el filesystem (validado por test).
- **SC-006**: Una instanciación con bundle inválido levanta una excepción cuyo mensaje o tipo permite identificar que el problema es del bundle; análogamente para ONNX inválido (validado por dos tests de error path independientes).
- **SC-007**: Tras el cambio, `grep -rn "classifier_dir" src/ tests/` retorna **cero coincidencias** (excepto, opcionalmente, una entrada de changelog en el contrato que documente la eliminación).

---

## Assumptions

- **`MODEL_DIR` permanece como constante canónica del ONNX BGE-M3**: el default de `onnx_dir` reusa el valor de `src/intent_router/config.py:MODEL_DIR`. No se redefine ni se renombra esa constante.
- **El bundle ML actual (`models/intent_router_v1/`) es la fuente de verdad para `bundle_dir` en repo**: existe (verificado por listing) y contiene `tfidf.joblib`, `logreg.joblib`, `metadata.json`. El path del bundle en producción depende del despliegue; la spec no lo fija.
- **No se requiere compat shim ni alias de `classifier_dir`**: el usuario lo descartó explícitamente. Callers existentes deben migrar atómicamente. Como la única instanciación viva del adapter está en el propio repo y en GoldenBridge (que aún no lo integra en producción), el blast radius es controlado.
- **El bump v1.0.0 → v1.1.0 es semánticamente MINOR**: el contrato runtime con GB (firma `classify_intent` + estructura `RouterResult`) es lo que el principio I declara inmutable; el constructor del adapter es bootstrap interno de Cortex. El cambio del constructor sin compat shim sí rompe a callers internos del adapter, pero esos callers son código de Cortex, no GoldenBridge.
- **Spec 001 permanece como documento histórico**: no se reescribe; recibe sólo una nota cruzada apuntando a esta spec 002 como entrega del bump v1.1.0.
- **Validación específica por directorio NO requiere catchear y re-lanzar excepciones**: basta con que la excepción nativa (`FileNotFoundError`, `RuntimeError` de `IntentClassifier.__init__` o `.load()`) propague con un mensaje suficientemente claro. La separación natural de las dos llamadas (`load_onnx(onnx_dir)` y `classifier.load(bundle_dir)`) ya identifica el origen sin envoltorios.
- **Tests con fixtures sintéticas**: tests de error path pueden usar directorios temporales vacíos en lugar de bundle/ONNX reales. Tests de happy path requieren artefactos reales o stubs que la suite ya tenía en v1.0.0; se mantienen.
- **Idioma**: la spec, el changelog del contrato y los comentarios nuevos están en español; los identificadores en código (parámetros, variables) en inglés (CLAUDE.md sec. 6).

---

## Conflicts Detected

### No Conflicts with Canonical References

- **`docs/CORTEX_ACUERDOS.md` sec. 3 (Integración 1)**: define la firma de `classify_intent` y el contrato GB, ambos invariantes en este cambio. ✅
- **`.specify/memory/constitution.md` Principios I, II, IV, X**: el cambio respeta el contrato GB (I), no toca el path de turno (II), valida en bootstrap (IV) y no introduce silent fallback (X). ✅
- **`docs/GB_CONTRACT.md`**: contrato Cortex ↔ GB; la separación de paths es interna a Cortex, no afecta el contrato GB. ✅
- **`specs/001-intent-classifier-adapter/spec.md`**: spec original del adapter; esta spec la complementa, no la reemplaza. ✅

### Potential Conflicts Requiring Review

- **`docs/PROMPT_INTEGRACION_GB.md`** (referenciado por spec 001): ya está en v2.0; revisar si menciona `classifier_dir` para actualizar a la nueva nomenclatura (parte de FR-011, auditar en /speckit-plan).
- **Cualquier prompt o doc en `prompts/`** que muestre el constructor del adapter: auditar con grep en /speckit-plan; FR-011 cubre la actualización.

---

## Notes for Planning Phase

1. **Constitution Compliance**:
   - Principio I (Immutable GB Contracts): el cambio NO toca `classify_intent()` ni `RouterResult`. Verificable por diff de spec/contrato.
   - Principio II (Strict Plane Separation): todo el I/O nuevo del bootstrap (cargar ONNX desde un path, bundle desde otro) ocurre en `__init__` (Plano 2). El path de turno (Plano 3) es idéntico.
   - Principio IV (Validation in Activation): la validación de ambos directorios ocurre en `__init__`, no en `classify_intent()`.
   - Principio X (No Silent Fallback): excepciones de carga propagan; no hay catch silencioso.

2. **Scope acotado**: este cambio es exclusivamente sobre el constructor del adapter, su contrato, sus tests y docs referenciales. NO toca el classifier interno (`src/intent_router/classifier.py`), NO toca `IntentClassifier`, NO modifica `MODEL_DIR`. Si /speckit-plan detecta un cambio fuera de este alcance, reabrir clarificación.

3. **Migración de callers**: en /speckit-plan o /speckit-tasks, identificar por grep todos los callers de `IntentClassifierAdapter(classifier_dir=...)` y planificar la migración atómica. La expectativa es que sean ≤2 sitios (tests + un main.py futuro de GB).

4. **Test strategy**:
   - Mantener todos los tests de comportamiento runtime de v1.0.0 sin cambios en aserciones.
   - Añadir tests de constructor: ambos paths separados, sólo bundle_dir, bundle_dir faltante, bundle inválido, onnx inválido.
   - Los tests de error path pueden usar `tmp_path` de pytest sin requerir artefactos reales.

5. **Versionado del contrato**: el bump es MINOR (v1.0.0 → v1.1.0). Justificación documentada en sec. "Versionado" del contrato actualizado: contrato runtime con GB inmutable; sólo cambia bootstrap interno.

6. **Deployment gate**: este cambio debe estar en main antes de la integración real con GoldenBridge en producción (Acuerdos sec. 11 Fase 1), porque el ONNX en el servidor no se va a mover.
