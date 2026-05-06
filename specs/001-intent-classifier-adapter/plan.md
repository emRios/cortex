# Plan de Implementación: IntentClassifierAdapter

**Rama**: `001-intent-classifier-adapter` | **Fecha**: 2026-05-06 | **Spec**: [spec.md](spec.md)  
**Input**: Especificación aprobada en `specs/001-intent-classifier-adapter/spec.md` + Clarifications Q1-Q4  
**Fuentes de Verdad**: Constitución + Acuerdos + GB Contract + Spec (en orden de precedencia)

---

## Resumen

**IntentClassifierAdapter** es un adaptador que reemplaza el `IntentRouter` legacy como drop-in replacement para GoldenBridge. Integra el clasificador preentrenado (scikit-learn + BGE-M3) en una clase que expone la firma `classify_intent()` con contrato RouterResult inmutable.

**Enfoque técnico**:
- Validación del modelo en bootstrap/reload (Plano 2); en turno solo ejecución (Plano 3)
- Signature idéntica a IntentRouter; RouterResult con 5 campos inmutables
- Medición de latencia en cada call; sin target inventado (medir primero)
- Validación mínima (solo FR-003: transcript vacío → RouterResult vacío)
- Sin cambios a GoldenBridge más allá de instanciación (~10 líneas en main.py)

---

## Contexto Técnico

**Lenguaje/Versión**: Python 3.10+  
**Dependencias Primarias**: scikit-learn ≥1.3, transformers ≥4.30, onnxruntime ≥1.16, joblib ≥1.3  
**Almacenamiento**: N/A (in-memory classifier; no DB en turno per Constitution Principio II)  
**Testing**: pytest ≥8.0, pytest-asyncio ≥0.21, pytest-cov ≥4.1  
**Plataforma Destino**: Linux server (producción en 16.58.43.143)  
**Tipo de Proyecto**: Biblioteca (librería importada por GoldenBridge)  
**Objetivos de Performance**: Latencia medida vía `latency_ms` en RouterResult para observabilidad; sin objetivo cuantitativo en Fase 1 (ver SC-002 — target será definido post-deployment con datos reales)  
**Constraints**: Cero queries a DB en turno; async-compatible; drop-in replacement (no cambios GB)  
**Escala/Scope**: Una sola clase (`IntentClassifierAdapter`); reutiliza `IntentClassifier` existente; compatible con 30 intents consolidados

---

## Constitution Check

**GATE: Validación pre-Phase 0 Research**

| Principio | Validación | Status |
|---|---|---|
| **I. Immutable GB Contracts** | RouterResult signature y tipos NO cambian; adapter es drop-in | ✅ Pass |
| **II. Three Planes Execution** | Bootstrap valida modelo; turno solo ejecuta; cero DB queries | ✅ Pass |
| **IV. Validation in Activation** | Model load validation en `__init__` (boot); no validación en turno (FR-014) | ✅ Pass |
| **X. Adapter Fail-Safe** | Exception propaga si modelo falla en runtime; no silent fallback (RouterResult vacío sería enmascarador) | ✅ Pass |

**Gate Result**: ✅ **PASS** — Plan está alineado con Constitución. Proceder a Phase 0.

---

## Estructura de Proyecto

### Documentación (esta feature)

```text
specs/001-intent-classifier-adapter/
├── spec.md                  # Especificación (APROBADA)
├── plan.md                  # Este archivo
├── research.md              # Phase 0: investigación de unknowns
├── data-model.md            # Phase 1: modelo de datos (si aplica)
├── contracts/               # Phase 1: contratos de interfaz
│   └── classifier-contract.md
├── quickstart.md            # Phase 1: guía de inicio rápido
└── checklists/
    └── requirements.md      # Validación de calidad (APROBADA)
```

### Código Fuente (raíz del repositorio)

```text
src/
├── intent_router/               # Código legacy (existente, reutilizado)
│   ├── classifier.py            # IntentClassifier (reutilizado)
│   ├── schemas.py               # ClassificationResult (NO reutilizar directamente)
│   ├── embedder.py              # load_onnx, embed_batch (reutilizado)
│   ├── features.py              # build_hybrid_features, build_tfidf (reutilizado)
│   └── ...
│
├── cortex_api/                  # (Existente, no modificado)
├── decision_engine/             # (Existente, no modificado)
│   ├── adapter.py               # Contexto: DecisionEngineAdapter existe; IntentClassifierAdapter es separado
│   └── ...
│
└── [NUEVO] intent_classifier_adapter.py  # Adapter de IntentClassifierAdapter (CREAR)
    # Clase: IntentClassifierAdapter
    #   __init__(classifier_dir=..., ...)
    #   async def classify_intent(...) -> RouterResult

tests/
├── intent_router/               # Tests legacy (no modificados)
├── decision_engine/             # Tests legacy (no modificados)
└── [NUEVO] test_intent_classifier_adapter.py
    # Test fixture: trained_adapter (pre-trained classifier)
    # Tests: signature, contract, empty transcript, latency_ms, etc.
```

---

## Phase 0: Research (Investigación de Unknowns)

### Unknowns a Resolver

1. **[NEEDS CLARIFICATION]** RouterResult vs ClassificationResult
   - ClassificationResult (legacy, src/intent_router/schemas.py): intent, confidence, margin, abstained, top2_intent, top2_confidence
   - RouterResult (spec): intent, transition, confidence, extracted, latency_ms
   - Pregunta: ¿Adaptar ClassificationResult a RouterResult o crear nuevo?
   - Decisión: Crear RouterResult nuevo en `intent_classifier_adapter.py`; no reutilizar ClassificationResult

2. **[NEEDS CLARIFICATION]** IntentClassifier.classes_ accesibility
   - Spec FR-014 asume "cero validación en turno"
   - Código legacy muestra `self.clf.classes_` accesible
   - Pregunta: ¿El adapter necesita acceso a classes_ para algo o puro uso?
   - Decisión: Usar `classifier.predict()` → ClassificationResult.intent; no acceder a classes_ directamente

3. **[NEEDS CLARIFICATION]** Latency measurement granularity
   - Spec FR-004: medir latencia de clasificación en ms
   - Pregunta: ¿Incluir latencia de carga de embeddings + TF-IDF + inference, o solo inference?
   - Decisión: Medir tiempo **total de classify_intent()** (entrada a salida), incluyendo embedding, TF-IDF, inference

4. **[NEEDS CLARIFICATION]** Logging pattern
   - Spec NO define observabilidad
   - requirements.txt tiene structlog ≥23.0
   - Pregunta: ¿Replicar structlog como en resto de cortex o logging simple?
   - Decisión: Usar structlog para consistencia; logs en `__init__` (validación modelo), silencio en turno (no overhead)

5. **[NEEDS CLARIFICATION]** GoldenBridge main.py changes
   - Acuerdos: "~10 líneas en main.py"
   - Pregunta: ¿Exactamente cuál es el cambio? (instanciación, inyección, etc.)
   - Decisión: Documentar en quickstart.md; no es responsabilidad del adapter, es del integrador GB

### Artefactos Phase 0

**Salida**: `research.md` con decisiones documentadas para cada unknown

---

## Phase 1: Diseño e Integración

### 1. Data Model

**Entidades**:

#### RouterResult (dataclass)
```python
@dataclass(frozen=True)
class RouterResult:
    intent: Optional[str] = None           # Predicción del clasificador o None
    transition: Optional[str] = None       # Reservado (siempre None)
    confidence: float = 0.0                # Softmax score [0.0, 1.0)
    extracted: Optional[Dict[str, Any]] = None  # Siempre None para adapter
    latency_ms: float = 0.0                # Tiempo total classify_intent() en ms
```

#### IntentClassifierAdapter
```python
class IntentClassifierAdapter:
    __init__(
        self,
        classifier_dir: str = MODEL_DIR,
        threshold: float = DEFAULT_THRESHOLD,  # Threshold INTERNO para abstención del classifier
        margin: float = DEFAULT_MARGIN,         # Margin INTERNO para abstención del classifier
    )
        # Valida: modelo existe en classifier_dir
        # Carga: IntentClassifier (reutiliza src/intent_router/classifier.py)
        # Raises: FileNotFoundError si modelo no disponible (FR-013)
    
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
        # Valida: transcript vacío → RouterResult()
        # Ignora: todos los parámetros excepto transcript (per Assumptions)
        # Predice: classifier.predict(transcript) usando threshold/margin internos
        # Retorna: RouterResult con latency_ms medido
        
        # NOTA DE ARQUITECTURA: threshold/margin son parámetros INTERNOS del classifier (abstención).
        # GB aplica su PROPIO threshold (default 0.7 per Acuerdos) sobre RouterResult.confidence.
        # El adapter no aplica threshold a la salida; GoldenBridge es responsable de eso.
```

**Validaciones**:
- FR-003: `transcript in ("", None)` → `RouterResult()` (all None/0)
- FR-013: `__init__` valida modelo disponible; raises si no; post-return, model está garantizado cargado
- FR-014: `classify_intent()` no valida (por contrato: __init__ exitoso ⟹ modelo disponible)
- **Invariante de Contrato**: Si `__init__` retorna exitosamente, `self.classifier` está cargado. Estado `classifier=None` es imposible por construcción. No puede llegarse a `classify_intent()` con modelo indisponible.

**Relaciones**:
- IntentClassifierAdapter **usa** IntentClassifier (composición)
- Retorna RouterResult (contrato con GoldenBridge)
- NO depende de Decision Engine, runtime, DB

---

### 2. Contratos de Interfaz

**Ubicación**: `specs/001-intent-classifier-adapter/contracts/classifier-contract.md`

**Contrato classify_intent()**:
- **Firma**: Exacta como en Acuerdos Sección 3 (9 parámetros, async, → RouterResult)
- **Semántica**:
  - Input: transcript (str), state (str), transitions (Dict), opcionales
  - Output: RouterResult (5 campos, inmutable)
  - Efecto: Clasifica intent del transcript; mide latencia; no afecta session/DB
  - Excepción: Solo si modelo no cargado (programmatic error, no runtime error handling)

**Contrato con GoldenBridge**:
- Llamador: GB (`if self.intent_router:` check)
- Responsabilidad GB: validar estructura de parámetros
- Responsabilidad adapter: solo FR-003 (transcript vacío)
- No hay retry, no hay fallback — excepción propaga

---

### 3. Quickstart

**Ubicación**: `specs/001-intent-classifier-adapter/quickstart.md`

**Secciones**:
1. Instalación (requirements.txt: todas las dependencias ya presentes)
2. Uso mínimo (importar, instanciar, llamar)
3. Integración con GoldenBridge (~10 líneas esperadas en main.py)
4. Testing (pytest fixtures, casos básicos)
5. Observabilidad (structlog patterns)

---

## Phase 1b: Constitution Re-Check

**GATE: Post-Design Review**

| Principio | Phase 1 Design | Status |
|---|---|---|
| **I. Immutable GB Contracts** | RouterResult == spec exacto; no extensiones | ✅ Pass |
| **II. Three Planes** | Boot: `__init__` carga modelo; Turn: classify_intent() solo ejecuta | ✅ Pass |
| **IV. Validation in Activation** | Model validation en `__init__`; zero validation en classify_intent | ✅ Pass |
| **X. Fail-Safe** | Exception propaga (no catching/converting to empty RouterResult) | ✅ Pass |

**Re-check Result**: ✅ **PASS** — Design está alineado post-Phase 1.

---

## Conflicts Detected

### Conflicto Identificado: ClassificationResult vs RouterResult

**Descripción**: El código legacy en `src/intent_router/schemas.py` define `ClassificationResult` con 6 campos (intent, confidence, margin, abstained, top2_intent, top2_confidence). La spec requiere `RouterResult` con 5 campos (intent, transition, confidence, extracted, latency_ms).

**Qué dice el legacy**: `ClassificationResult` es la salida de `IntentClassifier.predict()`.

**Qué dice la spec**: RouterResult es el contrato inmutable con GoldenBridge.

**Qué dice Acuerdos**: Sección 3, líneas 37-46 definen exactamente RouterResult.

**Resolución**: NO reutilizar ClassificationResult. Definir RouterResult nuevo en `intent_classifier_adapter.py`. El adapter convierte ClassificationResult (legacy) → RouterResult (contract) internamente.

**Rationale**: ClassificationResult incluye abstención + top2 (para análisis). RouterResult es minimalista (para GB). Son capas distintas.

---

## Dependencies & Blockers

### Fase 1 (Esta feature)

- ✅ IntentClassifier ya existe y funciona
- ✅ Todas las librerías requeridas en requirements.txt
- ✅ Spec aprobada con 4 clarifications resueltas

### Bloqueadores

- 🟡 **SC-006 (TBD/BLOCKED)**: Accuracy baseline será definido post-dataset-generation (docs/PROMPT_DATASET_30_INTENTS.md, Acuerdos P1). No afecta implementación de Fase 1.
- 🟡 **GoldenBridge integration**: Requiere cambios en GB main.py (~10 líneas). Es responsabilidad del integrador GB, no del adapter.

---

## Decisiones Técnicas Documentadas

| Decisión | Rationale |
|---|---|
| **Crear RouterResult nuevo, no reutilizar ClassificationResult** | Capas distintas: legacy (6 campos con abstención) vs contract (5 campos minimalista) |
| **Medir latencia total (embedding+TF-IDF+inference)** | Spec requiere latency_ms per call; usuario ve tiempo total |
| **Usar structlog para logs** | Consistencia con resto de cortex; requirements.txt ya incluye |
| **Sin logging en turno (classify_intent)** | Constitution Principio II: cero overhead en Plano 3 |
| **Validación mínima (solo FR-003)** | Acuerdos + Spec: GoldenBridge garantiza estructura |
| **Exception propagates si modelo falla en runtime** | Constitution Principio X: no silent fallback; ops debe detectar |

---

## Next Steps

**Phase 2 (no en este comando)**: `/speckit-tasks` generará task list con:
1. Crear `intent_classifier_adapter.py`
2. Crear `RouterResult` dataclass
3. Implementar `__init__` (model load validation)
4. Implementar `classify_intent()` (prediction + latency)
5. Tests (signature, contract, empty transcript, latency, exceptions)
6. Documentación (docstrings, quickstart.md)
7. Integración con GB (~10 líneas, documentadas)

---

**Versión del Plan**: 1.0.0  
**Estado**: Ready for Phase 2 (task generation via `/speckit-tasks`)  
**Última validación**: 2026-05-06 (Constitution Check PASS pre y post-Phase 1)
