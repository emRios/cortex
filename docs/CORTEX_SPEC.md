# CORTEX — Specification

## 1. Propósito

Cortex es la capa de inteligencia que GoldenBridge consume para tomar decisiones en llamadas de contact center. Recibe texto del cliente y retorna: qué intent tiene, qué acción tomar, y con qué estrategia responder.

GoldenBridge es el sistema de voz (STT, TTS, WebSocket, state machine). Cortex es el cerebro que le dice qué hacer. GoldenBridge no se modifica — Cortex se adapta a sus contratos.

---

## 2. Componentes

```
cortex/
├── intent_router      Clasifica intents (TF-IDF + BGE-M3 + LogReg + abstención)
├── decision_engine    Evalúa reglas de negocio (condiciones + acciones en PostgreSQL)
└── rag                Retrieval Augmented Generation (futuro — pgvector)
```

### 2.1 Intent Router

**Entrada:** Texto crudo del STT (ej: "lo pago el viernes")
**Salida:** Intent clasificado con confianza (ej: `promesa_pago`, 0.70)
**Stack:** TF-IDF word (1,2) + char (3,5) → BGE-M3 ONNX 1024 dims → hstack → LogReg → abstención (threshold=0.40, margin=0.20)
**Latencia:** 65ms por predicción
**Determinismo:** 100% — mismo input, mismo output, siempre
**Modelo:** Serializado en `models/intent_router_v1/` (logreg.joblib + tfidf.joblib + metadata.json)
**Embeddings:** BGE-M3 ONNX en `/opt/models/bge-m3-onnx/` (servidor)

### 2.2 Decision Engine

**Entrada:** Intent + contexto de sesión (dias_mora, saldo, promesas_rotas, segmento, producto)
**Salida:** Acción + next_state + strategy_prompt + variables + eventos + escalación
**Stack:** Reglas en PostgreSQL → evaluación de condiciones → cálculos seguros (sin eval) → template rendering
**Modos:** Fast path (TTS directo), LLM acotado (strategy_prompt), escalación
**Latencia:** <1ms por resolución
**Determinismo:** 100% — mismas reglas + mismo contexto = misma decisión

### 2.3 RAG (futuro)

**Entrada:** Query del cliente que no tiene regla aplicable
**Salida:** Contexto documental para que el LLM responda
**Stack planificado:** BGE-M3 (mismo modelo) + pgvector en PostgreSQL
**Criterio de activación:** Cuando 8-15% de turnos no matcheen reglas del engine

---

## 3. Arquitectura de ejecución

### 3.1 Servidor

```
Host:     eraxiom@16.58.43.143 (Ubuntu 22.04)
Python:   3.10
GPU:      Tesla T4 (disponible, no requerida)
ONNX:     /opt/models/bge-m3-onnx/
DB:       PostgreSQL 14+ (para decision_engine y futuro RAG)
Runtime:  ONNX Runtime CPU (sin PyTorch)
```

### 3.2 Desarrollo

```
OS:       Windows 11
Path:     C:\Users\GESTION\Documents\proyectos\cortex\
IDE:      VS Code
Python:   3.11/3.12
Tests:    pytest (unit sin ONNX, integration con ONNX en servidor)
```

### 3.3 Deployment

```
Cortex vive en el servidor: ~/cortex/
GoldenBridge vive en el servidor: /srv/GoldenBridge/
Modelo ONNX es compartido: /opt/models/bge-m3-onnx/
PostgreSQL es compartido: misma instancia para engine + futuro RAG
```

---

## 4. Cliente del contrato

En la fase actual hay dos clientes de Cortex:

1. **GoldenBridge** para el path de runtime conversacional.
2. **Release Coordinator** para el flujo de publish y validacion/activacion.

Nota de alineacion 2026-04-29:

- Esta especificacion historica describia un consumo solo via import interno.
- El flujo acordado de publish ahora usa Coordinator con API de Cortex.
- La fuente canónica de ese flujo es [CORTEX_FLUJO_COMPLETO.md](/c:/Users/GESTION/Documents/proyectos/cortex/docs/CORTEX_FLUJO_COMPLETO.md).

### 4.1 Punto de integración: Intent Router

**Dónde:** `GoldenBridge/src/main.py` (~5 líneas)
**Qué cambia:** Se instancia `IntentClassifierAdapter` en vez de `IntentRouter`
**Contrato:** `async classify_intent() → RouterResult`

### 4.2 Punto de integración: Decision Engine

**Dónde:** `GoldenBridge/src/server/websocket_server.py` (~15 líneas)
**Qué cambia:** Si `transition == "@decision_engine"`, llama al adapter
**Contrato:** `await decision_adapter.resolve() → AdapterResult`

### 4.3 Punto de integración: Release Coordinator (publish)

**Dónde:** `src/release_coordinator/*` y `src/cortex_runtime/*`  
**Qué hace:** orquesta publish contra Golden y valida/activa runtime en Cortex.  
**Contrato:** Lasik solo recibe exito final cuando Golden y Cortex responden OK.

### 4.4 Punto de integración: RAG (futuro)

**Dónde:** Dentro del adapter del Decision Engine
**Qué cambia:** Si engine retorna `llm_fallback` y RAG está habilitado, busca contexto documental
**Contrato:** Por definir

---

## 5. Contratos

### 5.1 RouterResult (contrato de GB — NO modificable)

```python
@dataclass
class RouterResult:
    intent: Optional[str] = None          # ∈ transitions.keys() del estado actual
    transition: Optional[str] = None      # ∈ transitions.values() del estado actual
    confidence: float = 0.0               # [0.0, 1.0]
    extracted: Optional[Dict[str, Any]] = None  # campos extraídos → session.variables
    latency_ms: float = 0.0
```

**Reglas:**
- `intent` debe existir en `transitions.keys()` del estado actual, o ser None
- `transition` debe existir en `transitions.values()`, o ser None
- `extracted` sin valores None; si vacío → None
- Si `transcript` vacío → retornar `RouterResult()` sin campos
- La instancia del adapter debe ser **truthy** (`if self.intent_router:` en GB)

### 5.2 classify_intent (firma exacta — NO modificable)

```python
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
```

**Parámetros que Cortex usa:**
- `transcript` → texto a clasificar
- `current_state` → estado actual (para logging)
- `transitions` → mapeo intent→state (para validar que el intent clasificado tiene transición válida)
- `extract_fields` → si presente, el clasificador NO puede manejar → fallback a LLM

**Parámetros que Cortex ignora (van al LLM legacy):**
- `state_objective`, `agent_last_message`, `system_prompt_modifier` → contexto para el prompt del LLM
- `intent_descriptions` → descripciones de intents para el LLM

### 5.3 ClassificationResult (contrato interno de Cortex)

```python
@dataclass(frozen=True)
class ClassificationResult:
    intent: str              # intent clasificado o "unknown"
    confidence: float        # probabilidad top1
    margin: float            # top1 - top2
    abstained: bool          # True si no pasó threshold/margin
    top2_intent: str         # segunda opción
    top2_confidence: float   # probabilidad top2
```

### 5.4 DecisionResult (contrato interno de Cortex)

```python
@dataclass
class DecisionResult:
    action: str                           # ej: "offer_minimum", "escalate"
    next_state: str | None                # estado destino
    variables: dict[str, Any]             # se copian a session.variables
    script_override: str | None           # fast path: TTS directo
    needs_llm: bool                       # True → LLM genera con strategy_prompt
    strategy_prompt: str | None           # instrucciones para el LLM
    filler_response: str | None           # TTS mientras LLM trabaja
    events: list[dict] | None            # CallEventNotification
    escalation: dict | None              # transferencia humana
    path: str                             # 'fast_path' | 'llm_fallback' | 'escalation'
    rule_id: str | None
    rule_version: int | None
    template_variant: int | None
    resolve_ms: float
```

### 5.5 AdapterResult (contrato del Decision Engine hacia GB)

```python
@dataclass
class AdapterResult:
    resolved: bool                        # True → decision tiene datos
    decision: dict[str, Any] | None       # DecisionResult formateado
    fallback_reason: str | None           # "timeout", error msg
    resolve_ms: float
```

---

## 6. Flujo de datos

### 6.1 Solo Intent Router (Integración 1)

```
Cliente: "lo pago el viernes"
    ↓
GoldenBridge STT → transcript
    ↓
classify_intent(transcript, state, transitions)
    ↓
IntentClassifierAdapter
    ├── mode=disabled → LLM legacy (100% GB actual)
    ├── mode=shadow   → LLM decide + clasificador loguea
    ├── mode=hybrid   → clasificador si no hay extract_fields, LLM si hay
    └── mode=sole     → clasificador primario, LLM fallback
    ↓
RouterResult(intent="promesa_pago", transition="CONFIRMAR_COMPROMISO", confidence=0.70)
    ↓
GB transiciona → LLM genera respuesta → TTS
```

### 6.2 Intent Router + Decision Engine (Integración 1 + 2)

```
Cliente: "lo pago el viernes"
    ↓
classify_intent() → intent="promesa_pago", transition="CONFIRMAR_COMPROMISO"
    ↓
GB transiciona a CONFIRMAR_COMPROMISO
    ↓
Si YAML define transition="@decision_engine":
    ↓
    DecisionEngineAdapter.resolve(
        intent="promesa_pago",
        session_variables={promesas_rotas: 3, dias_mora: 35}
    )
    ↓
    DecisionResult:
        action="ESCALAR"
        strategy_prompt="Menciona fechas 15-mar, 22-mar, 10-abr..."
        variables={fechas: "15-mar, 22-mar, 10-abr"}
    ↓
    session.variables ← variables + strategy_prompt
    ↓
    YAML: system_prompt_modifier: "{{strategy_prompt}}"
    ↓
    LLM genera con estrategia del engine → TTS
```

### 6.3 Intent Router + Decision Engine + RAG (futuro)

```
Cliente: "¿Cuál es la tasa de mi tarjeta platinum?"
    ↓
classify_intent() → intent="solicita_informacion"
    ↓
Decision Engine → no hay regla → action="llm_fallback"
    ↓
RAG: embed(query) → pgvector search → chunks relevantes
    ↓
strategy_prompt = "Contexto: TC Platinum tasa 18% anual..."
    ↓
LLM genera con contexto documental → TTS
```

---

## 7. Modos de operación del Intent Router

```
disabled → shadow → hybrid → sole
```

| Modo | Qué clasifica | Quién decide | Riesgo |
|---|---|---|---|
| disabled | LLM (100%) | LLM | Zero — igual que hoy |
| shadow | LLM + clasificador loguea | LLM | Zero — datos de comparación |
| hybrid | Clasificador sin extract_fields, LLM con extract_fields | Ambos según contexto | Bajo |
| sole | Clasificador primario, LLM fallback | Clasificador | Medio |

Cambio de modo: 1 línea en `config/default.yaml`, sin redeploy.

---

## 8. Métricas validadas

### Intent Router
| Métrica | Valor |
|---|---|
| Accuracy | 96.5% |
| Abstención | 5.5% |
| Macro F1 | 0.97 |
| Latencia | 65ms/predicción |
| Throughput | 18.6 pred/s |
| Determinismo | 100% |
| Capacidad | ~74 llamadas simultáneas |

### Decision Engine
| Métrica | Valor |
|---|---|
| Resolve time | <1ms |
| Tests | 24/24 pasan |
| Lookup | O(1) via KnowledgeStore |

### Stress Test
| Escenario | Throughput | P50 | P99 |
|---|---|---|---|
| 1 thread | 15.1 pred/s | 64ms | 79ms |
| 5 threads | 17.0 pred/s | 294ms | 445ms |
| 20 threads | 17.0 pred/s | 1164ms | 1456ms |
| Carga real (20 llamadas) | ~5 pred/s necesarios | — | Margen 3.7x |

---

## 9. Dependencias

### Runtime
```
scikit-learn>=1.3       # LogisticRegression, TF-IDF
numpy<2                 # Compatibilidad ONNX Runtime 1.17
scipy>=1.10             # Sparse matrices (hstack)
onnxruntime>=1.16       # BGE-M3 inference
transformers>=4.30      # Tokenizer (sin PyTorch)
joblib>=1.3             # Serialización de modelos
pandas>=2.0             # Lectura de CSV
asyncpg>=0.29           # PostgreSQL async (decision_engine)
structlog>=23.0         # Logging estructurado
```

### Sin PyTorch
ONNX Runtime corre el modelo BGE-M3 sin PyTorch. `transformers` solo se usa para el tokenizer.

---

## 10. Principios de diseño

1. **Cortex se adapta a GB, no al revés.** Los contratos de GB (RouterResult, classify_intent) son inmutables.
2. **Cada componente es standalone.** intent_router no importa de decision_engine. decision_engine no importa de intent_router. Solo el adapter de GB conoce ambos.
3. **Fail-safe.** Error en cualquier componente → fallback a LLM normal. GB nunca se rompe por Cortex.
4. **Determinístico.** Mismo input = mismo output. Auditable, reproducible, explicable.
5. **Hot-configurable.** Cambiar modo (disabled/shadow/hybrid/sole), thresholds, reglas → sin redeploy.
6. **Sin vendor lock-in.** BGE-M3 es open source. LogReg es scikit-learn. PostgreSQL es PostgreSQL. Todo reemplazable.
