# PROMPT DE CONTEXTO: Decision Engine v2 para GoldenBridge

**INSTRUCCIONES:** Este es un proyecto de arquitectura de software en desarrollo. Lee todo este contexto antes de responder cualquier pregunta o hacer cualquier tarea relacionada con el proyecto.

---

## 1. VISIÓN GENERAL DEL PROYECTO

### ¿Qué es?
Decision Engine v2 es un sistema de inteligencia de negocio determinística que **colabora** con LLMs (no los sustituye) en un sistema de contact center con IA de voz para GoldenBridge.

### Problema que resuelve:
Los LLMs solos tienen limitaciones críticas en operaciones de contact center:
- ❌ Cálculos matemáticos inconsistentes (tasas, cuotas, descuentos)
- ❌ No detectan patrones de comportamiento (ej: 3 promesas de pago rotas)
- ❌ No aplican reglas de negocio de forma confiable
- ❌ Prometen cosas que no pueden cumplir (aprobaciones sin validar)
- ❌ Difícil auditar decisiones para compliance
- ❌ Cambiar estrategias requiere redeploy completo (2-3 semanas)

### Solución:
Un motor de decisiones en PostgreSQL que:
- ✅ Valida reglas de negocio en tiempo real
- ✅ Realiza cálculos matemáticos exactos
- ✅ Detecta patrones automáticamente
- ✅ Provee audit trail completo
- ✅ Permite hot-reload de reglas (cambios en 1 día vs 3 semanas)

### Principio Fundamental:
**Engine + LLM = COLABORACIÓN, NO SUSTITUCIÓN**
- El Engine decide **QUÉ** hacer (valida, calcula, detecta patrones)
- El LLM decide **CÓMO** decirlo (genera texto conversacional, adapta tono)

### Flujo correcto completo:
```
STT → LLM → Engine → TTS → Audio al cliente
```
- **STT**: convierte audio del cliente en texto (corre en Modal)
- **LLM**: comprende el texto + genera respuesta en texto (corre en Modal)
- **Engine**: decide QUÉ hacer, calcula, valida reglas (Python + PostgreSQL, NO Modal)
- **TTS**: convierte texto en audio (corre en Modal)

**IMPORTANTE:** El LLM no genera audio. El TTS genera audio. El LLM solo genera texto.

---

## 2. ARQUITECTURA DEL SISTEMA

### Flujo de una llamada:

```
[Cliente]
    ↓
[Intent Router] → Detecta intención del cliente
    ↓
[Decision Engine] → Valida, Calcula, Decide QUÉ
    ↓
    ├─ Fast Path (15%) → TTS directo (respuestas robóticas)
    │   └─ Ejemplo: "Su saldo es Q.1,250"
    │
    └─ LLM Acotado (80%) → LLM + strategy_prompt
        └─ Engine pasa: variables calculadas + estrategia
        └─ LLM genera texto conversacional dentro de límites
    ↓
[TTS + Voz al Cliente]
```

### Tres modos de operación:

**1. Fast Path (15% de turnos):**
- Turnos 100% determinísticos
- Confirmaciones, lecturas de datos
- TTS directo, sin involucrar LLM
- Latencia mínima (<50ms)

**2. LLM Acotado (80% de turnos):**
- Conversación natural CON límites del Engine
- Engine pasa: `variables` + `strategy_prompt`
- LLM genera texto dentro de restricciones
- Adapta según cliente pero respeta reglas de negocio

**3. LLM Libre (5% de turnos):**
- Conversación completamente abierta
- No hay regla de negocio aplicable
- LLM maneja totalmente
- Ejemplo: cliente cuenta historia personal

---

## 3. COMPONENTES TÉCNICOS

### Stack tecnológico:
- **Backend:** Python 3.11+, asyncio
- **Base de datos:** PostgreSQL 14+
- **Librerías:** Decimal (precisión financiera), operator (safe_compute), asyncpg
- **Integración:** GoldenBridge (sistema existente, sin modificar)

### Arquitectura de capas:

```
┌─────────────────────────────────────┐
│   GoldenBridge (sin modificar)      │
│   • websocket_server.py             │
│   • Intent Router                   │
│   • LLM Provider                    │
└────────────┬────────────────────────┘
             │ (hook en @decision_engine)
┌────────────▼────────────────────────┐
│   DecisionEngineAdapter (nuevo)     │
│   • async→sync bridge               │
│   • timeout 2s con fallback         │
│   • opt-in via config               │
└────────────┬────────────────────────┘
             │
┌────────────▼────────────────────────┐
│   Decision Engine Core              │
│   • engine.py (resolve logic)       │
│   • KnowledgeStore (O(1) lookup)    │
│   • SafeCompute (no eval)           │
└────────────┬────────────────────────┘
             │
┌────────────▼────────────────────────┐
│   PostgreSQL Database               │
│   • decision_rules                  │
│   • response_templates              │
│   • objection_handlers              │
│   • decision_log (audit trail)      │
│   • product_config (NEW)            │
└─────────────────────────────────────┘
```

### Principios de diseño:
- **No invasivo:** GoldenBridge funciona igual sin el engine activado
- **Fail-safe:** Error en engine → fallback automático a LLM normal
- **Async-safe:** `run_in_executor()` evita bloqueo de event loop
- **Hot-reload:** Cambios en DB sin redeploy

---

## 4. SCHEMA DE BASE DE DATOS (PostgreSQL)

### Tabla principal: `decision_rules`

```sql
CREATE TABLE decision_rules (
    rule_id SERIAL PRIMARY KEY,
    campaign_id VARCHAR(50) NOT NULL,
    state VARCHAR(50) NOT NULL,
    intent VARCHAR(50),
    conditions JSONB NOT NULL,
    action VARCHAR(100) NOT NULL,
    next_state VARCHAR(50),
    strategy_prompt TEXT,
    variables JSONB,
    events JSONB,
    escalation JSONB,
    priority INTEGER DEFAULT 100,
    active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_rules_campaign_state ON decision_rules(campaign_id, state, active);
CREATE INDEX idx_rules_priority ON decision_rules(priority DESC);
```

**Campos clave:**
- `conditions`: Reglas en JSON (ej: `{"promesas_rotas": {"op": ">=", "value": 3}}`)
- `action`: Qué hacer (ESCALAR_SUPERVISOR, OFRECER_DESCUENTO, etc)
- `strategy_prompt`: Estrategia para el LLM (cómo presentar la decisión)
- `variables`: Datos calculados que se pasan al LLM
- `priority`: Orden de evaluación (mayor = primero)

### Tabla de templates: `response_templates`

```sql
CREATE TABLE response_templates (
    template_id SERIAL PRIMARY KEY,
    rule_id INTEGER REFERENCES decision_rules(rule_id),
    variant_name VARCHAR(50),
    template_text TEXT NOT NULL,
    weight INTEGER DEFAULT 1,
    active BOOLEAN DEFAULT TRUE
);
```

### Tabla de objeciones: `objection_handlers`

```sql
CREATE TABLE objection_handlers (
    handler_id SERIAL PRIMARY KEY,
    objection_type VARCHAR(50) NOT NULL,
    intent_detected VARCHAR(50),
    response_strategy TEXT,
    next_state VARCHAR(50),
    needs_llm BOOLEAN DEFAULT TRUE,
    context_required JSONB,
    active BOOLEAN DEFAULT TRUE
);
```

### Tabla de audit: `decision_log`

```sql
CREATE TABLE decision_log (
    log_id SERIAL PRIMARY KEY,
    session_id VARCHAR(100) NOT NULL,
    rule_id INTEGER,
    state VARCHAR(50),
    intent VARCHAR(50),
    conditions_met JSONB,
    action_taken VARCHAR(100),
    path_taken VARCHAR(20), -- 'fast_path' | 'llm_fallback' | 'escalation'
    resolve_ms INTEGER,
    created_at TIMESTAMP DEFAULT NOW()
);

CREATE INDEX idx_log_session ON decision_log(session_id, created_at);
CREATE INDEX idx_log_performance ON decision_log(resolve_ms);
```

### Nueva tabla: `product_config`

```sql
CREATE TABLE product_config (
    product_id VARCHAR(50) PRIMARY KEY,
    product_name VARCHAR(100),
    mora_rate DECIMAL(5,2),
    escalation_days INTEGER,
    grace_period INTEGER,
    max_discount_pct DECIMAL(5,2),
    config_json JSONB,
    active BOOLEAN DEFAULT TRUE,
    version INTEGER DEFAULT 1,
    updated_at TIMESTAMP DEFAULT NOW()
);

INSERT INTO product_config VALUES
('TC-CLASICA', 'Tarjeta Clásica', 4.50, 30, 5, 15.0,
 '{"min_payment_pct": 5, "interest_daily": 0.15}', TRUE, 1, NOW()),
('TC-PLATINUM', 'Tarjeta Platinum', 2.80, 45, 10, 25.0,
 '{"min_payment_pct": 3, "interest_daily": 0.093}', TRUE, 1, NOW());
```

---

## 5. IMPLEMENTACIÓN PYTHON

### Estructura del proyecto:

```
rule_engine/
├── src/
│   ├── engine.py           # Core: DecisionEngine, KnowledgeStore
│   └── adapter.py          # Bridge canónico con GoldenBridge
├── db/
│   ├── schema/
│   │   └── 001_initial.sql
│   └── seed/
│       └── 003_bam_mora30.sql
├── tests/
│   ├── test_engine.py                 # 24 tests (todos pasan)
│   └── test_determinism_precision.py  # Por crear
├── docs/
│   ├── YAML_CONTRACT.md
│   └── DATAFLOW.md
└── examples/
```

### Clases principales (`engine.py`):

```python
from dataclasses import dataclass
from typing import Optional, Dict, List, Any
from decimal import Decimal
import operator

@dataclass
class DecisionResult:
    next_state: Optional[str]
    script_override: Optional[str]      # Para Fast Path
    strategy_prompt: Optional[str]      # Para LLM Acotado
    variables: Dict[str, Any]           # Datos calculados
    events: List[str]
    escalation: Optional[Dict[str, Any]]
    fast_path: bool = False

class KnowledgeStore:
    def __init__(self, db_connection):
        self.rules: Dict[str, List[Rule]] = {}
        self.templates: Dict[int, List[str]] = {}
        self.objections: Dict[str, ObjectionHandler] = {}
        self.products: Dict[str, Dict] = {}
        self._load_from_db(db_connection)

class DecisionEngine:
    def resolve(self, campaign_id: str, state: str,
                context: Dict[str, Any]) -> DecisionResult:
        ...

    def _evaluate_conditions(self, conditions: Dict, context: Dict) -> bool:
        ...

    def _safe_compute(self, expression: str, context: Dict) -> Any:
        # NO usa eval() - usa operator module
        ...
```

---

## 6. CASOS DE USO REALES

### Caso 1: Promesa Rota (3ra vez)

Engine detecta patrón → pasa al LLM:
```python
variables = {
    "promesas_rotas": 3,
    "fechas_incumplidas": ["15-mar", "22-mar", "10-abr"],
    "patron": "excusa_repetitiva"
}
strategy_prompt = """
Cliente con 3 promesas rotas. Menciona fechas específicas sin acusar.
Presenta escalación como AYUDA. No aceptes más promesas vagas.
LÍMITE: NO cierres sin transferir a supervisor.
"""
```

### Caso 2: Crédito Personal - Monto Ajustado

Engine calcula con Decimal exacto → pasa al LLM:
```python
variables = {
    "monto_aprobable": 4830,      # Calculado con fórmula de amortización
    "monto_solicitado": 50000,
    "tasa_real": 18.0,            # Por score 680
    "cuota_mensual": 175,
    "alternativas": ["liquidar_auto_12_meses", "agregar_co_deudor"]
}
strategy_prompt = """
Presenta Q.4,830 como BUENA NOTICIA, no como rechazo.
Explica diferencia SOLO si pregunta. Tono consultivo.
EVITA: 'no califica', 'lástima', 'desafortunadamente'
"""
```

### Caso 3: Recomendación de Tarjeta

Engine filtra elegibles → pasa al LLM:
```python
# Ingreso Q.4,000 → solo La Torre califica
variables = {
    "tarjeta_recomendada": "La_Torre",
    "tarjetas_no_elegibles": ["CashBack", "CashBack_Gasolina"],  # LLM NO menciona esto
}
strategy_prompt = """
NO menciones que no califica para otras.
Si pregunta por CashBack: 'La Torre le da más beneficio según su perfil'
"""
```

---

## 7. ESTRATEGIA DE TESTS (decisiones de esta sesión)

### Contexto:
STT, LLM y TTS corren en **Modal** (caro). El Engine es Python + PostgreSQL puro.
**Todo el valor de negocio del Engine es 100% testeable sin Modal.**

### Lo que ya está validado (no necesita más pruebas):
- ✅ Calidad de voz del TTS
- ✅ Precisión del STT con acento guatemalteco
- ✅ Calidad de respuestas del LLM

### Patrón de Fakes acordado:

```python
class FakeLLM:
    def __init__(self):
        self.ultimo_strategy_prompt = None
        self.ultimas_variables = None

    def generate(self, strategy_prompt: str, variables: dict) -> str:
        self.ultimo_strategy_prompt = strategy_prompt
        self.ultimas_variables = variables
        return "respuesta fake"

class FakeTTS:
    def __init__(self):
        self.last_text = None

    def speak(self, text: str) -> bytes:
        self.last_text = text
        return b""
```

### Tres categorías de tests a implementar:

**1. Determinismo** — mismo input → mismo output, siempre
- 100 ejecuciones del mismo contexto
- 20 threads concurrentes
- Prioridad de reglas estable
- Campos irrelevantes no contaminan resultado

**2. Precisión Matemática** — Decimal, no float, nunca
- Fórmula de amortización exacta
- Cero error de flotante (1075.00, no 1074.9999999)
- Límites exactos: 34.99% aprobado / 35.00% aprobado / 35.01% rechazado
- Descuentos no exceden `max_discount_pct` de `product_config`

**3. Regresión (Casos Dorados)** — cambios en BD no rompen lo que funciona
```python
CASOS_DORADOS = [
    ("3 promesas rotas → siempre escala",
     "bam_mora30", "ESCUCHA_CLIENTE",
     {"promesas_rotas": 3, "dias_mora": 35},
     "ESCALAR_SUPERVISOR"),

    ("Mora temprana segmento A → descuento",
     "bam_mora30", "NEGOCIACION",
     {"dias_mora": 10, "segmento": "A"},
     "OFRECER_DESCUENTO"),

    ("Score 680 → tasa 18%",
     "ventas", "OFERTA_CREDITO",
     {"score": 680, "ingreso": 8500},
     "OFRECER_CREDITO_AJUSTADO"),

    ("Ingreso 4000 → solo La Torre",
     "ficohsa", "RECOMENDAR_TARJETA",
     {"ingreso": 4000},
     "RECOMENDAR_LA_TORRE"),
]
```

### Contrato Engine → LLM (invariantes):
- Si `fast_path == False` → `strategy_prompt` nunca puede ser `None` ni vacío
- Si `fast_path == True` → `script_override` siempre tiene texto
- `variables` nunca puede tener valores `None`

---

## 8. FASE ACTUAL Y PRÓXIMOS PASOS

### Fase actual: Validar Engine aislado
- ✅ 24 tests base pasan
- 🔲 Crear `test_determinism_precision.py` (siguiente paso inmediato)

### NO se ha hecho aún:
- Integración con GoldenBridge (websocket_server.py) — es Fase 1 pendiente
- Deploy en producción

### Orden correcto:
```
1. Tests Engine aislado   ← ESTAMOS AQUÍ
2. Integración Adapter
3. Tests con GoldenBridge
4. Staging → Producción
```

---

## 9. INTEGRACIÓN CON GOLDENBRIDGE (diseñada, pendiente)

### Hook en websocket_server.py (~línea 2270, 15 líneas):

```python
if router_result.transition == "@decision_engine" and hasattr(self, 'decision_adapter'):
    try:
        decision_result = await self.decision_adapter.resolve_transition(
            campaign_id=self.campaign_id,
            state=current_state,
            variables=session.variables
        )
        if decision_result:
            await self._handle_decision_engine_result(decision_result)
            return
    except Exception as e:
        logger.error(f"Decision engine error: {e}")
        # Fallback a LLM normal
```

### DecisionEngineAdapter:
- async→sync bridge con `run_in_executor()`
- Timeout 2s con fallback automático a LLM
- Opt-in: `decision_engine.enabled: false` = desactivado

---

## 10. NOTAS TÉCNICAS CRÍTICAS

### SafeCompute — NO usar eval():
```python
# MAL: result = eval(expression)  ← inyección de código
# BIEN: usar operator module con parser manual
```

### Decimal para finanzas — NO usar float:
```python
# MAL: saldo = 1250.50 * 0.045  ← errores de redondeo
# BIEN: Decimal('1250.50') * Decimal('0.045')
```

### Async-Sync Bridge:
```python
result = await asyncio.get_event_loop().run_in_executor(
    thread_pool, sync_function, args
)
```

---

## 11. UBICACIÓN DE ARCHIVOS

```
C:\Users\GESTION\Documents\proyectos\desicion engine\rule engine
```

**Usuario:** Gestión en GoldenBridge, Guatemala

---

## CÓMO USAR ESTE CONTEXTO EN CLAUDE CODE / CLAUDE DESKTOP

Al iniciar nueva sesión:
```
Lee CONTEXTO_COMPLETO_DECISION_ENGINE_V2.md y CONTEXTO_TESTS_DECISIONES.md.
Estamos en la fase de tests del Engine aislado.
Siguiente paso: crear test_determinism_precision.py con 3 categorías:
determinismo, precisión matemática y regresión (casos dorados).
```
