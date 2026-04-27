# Prompt Contexto: Decision Engine v2 + GoldenBridge Integration

> Nota 2026-04-24: `integration.py` fue retirado como ruta soportada.
> GoldenBridge debe integrarse via `DecisionEngineAdapter` en `adapter.py`.

## Quién soy y qué estoy construyendo

Soy desarrollador de un sistema de agente de voz en tiempo real para campañas de cobranza/ventas. Estoy construyendo un **Decision Engine** con conocimiento centralizado que se integra con **GoldenBridge**, mi servidor de orquestación de voz.

El objetivo es que el 80-85% de los turnos conversacionales se resuelvan sin invocar al LLM, logrando respuestas en ~200ms en lugar de ~800ms. El LLM sigue ahí — solo se evita en los turnos predecibles.

---

## GoldenBridge: Qué ya existe

GoldenBridge es un servidor de agente de voz en tiempo real compatible con Deepgram Voice Agent API. Ya implementa:

- **Pipeline end-to-end:** audio → noise reduction → VAD (Silero) → STT streaming (Steno) → intent router → state machine → LLM (Qwen 3.5-27B) → TTS streaming (Ursula)
- **Campañas YAML:** state machine con estados, transiciones por intención, on_enter/on_exit actions, timeouts, extractores de datos
- **Optimizaciones:** barge-in, cancelación de TTS, streaming por cláusulas, greeting caching, fillers, warm-up
- **Operaciones:** API de campañas, validación de YAML, health checks, escalado, observabilidad
- **Patrón @decision_engine:** El YAML ya declara transiciones como `@decision_engine` — punto de inyección para nuestro engine

---

## Arquitectura decidida: Decision Engine es un filtro

```
Cliente habla → STT → IntentRouter clasifica → 
  ├─ Transición fija (ej: reclamo_fraude → ESCALAR_RECLAMO)
  │   └─ Estado destino fijo, flujo normal
  │
  └─ Transición @decision_engine
      └─ DecisionEngine.resolve() determina:
         ├─ next_state (dónde ir)
         ├─ script_override (qué decir) O strategy_prompt (para LLM)
         ├─ variables a setear
         ├─ events a disparar (CallEventNotification)
         └─ escalation si necesario
```

El Decision Engine NO reemplaza al LLM. Se pone ANTES como filtro. Si encuentra una regla, devuelve respuesta. Si no, pasa al LLM como funciona hoy.

---

## YAML real analizado: bam_mora30_decision_engine.yaml

Tu campaña real de cobranza mora 30 define:

- **Etapa 1 (Contacto):** transiciones fijas (confirma_titular → PRESENTACION, no_es_titular → CIERRE_NO_TITULAR)
- **Etapa 2 (Diagnóstico):** transiciones @decision_engine:
  - `acepta_pagar: "@decision_engine"` → engine decide si PAGO_TOTAL o ASEGURAR_FECHA_HORA según mora
  - `tiene_dificultad: "@decision_engine"` → engine decide si sondear RDM o ir a PAGO_MINIMO
  - `rechaza: "@decision_engine"` → engine decide estrategia por segmento (premium vs regular)
  - `pide_tiempo: "@decision_engine"` → engine decide si acepta o insiste según mora
- **Etapa 3 (Negociación):** cascada: PAGO_TOTAL → PAGO_MINIMO → NEGOCIACION_FRACCIONAMIENTO
- **Etapa 4 (Objeciones):** NEGOCIACION_OBJECIONES es un hub central que el engine puede alcanzar desde cualquier estado
- **Etapa 5-7:** Cierres terminales

El YAML también define `response_schema` esperado del engine:
```yaml
response_schema:
  next_state: string               # Estado destino (debe existir en flow)
  script_override: string          # Reemplaza script_base si presente
  strategy_prompt: string          # Inyectado al system prompt del LLM
  variables: object                # Se setean en session.variables
  events: array                    # CallEventNotification a disparar
  escalation: object               # Si requiere escalación humana
```

---

## Decision Engine v2: Los cuatro cambios implementados

### 1. DecisionResult: Contrato alineado al YAML

```python
@dataclass
class DecisionResult:
    action: str
    next_state: str | None              # OBLIGATORIO en @decision_engine
    variables: dict[str, Any]           # Se setean en session.variables
    script_override: str | None         # Fast path: reemplaza script_base
    needs_llm: bool
    strategy_prompt: str | None         # LLM: se inyecta al system prompt
    filler_response: str | None         # TTS mientras LLM trabaja
    events: list[dict] | None           # CallEventNotification
    escalation: dict | None             # {reason, target_queue, priority}
    path: str                           # 'fast_path' | 'llm_fallback' | 'escalation'
    rule_id: str | None
    rule_version: int | None
    resolve_ms: float
```

### 2. Rule y ObjectionHandler: Nuevos campos

```python
@dataclass(frozen=True)
class Rule:
    rule_id: str
    campaign_id: str
    state: str
    intent: str
    conditions: dict[str, Any]
    action: str
    action_params: dict[str, Any]
    product_code: str | None
    priority: int
    version: int
    
    next_state: str | None              # ← NUEVO: estado destino
    templates: list[str]                # Fast path
    needs_llm: bool
    strategy_prompt: str | None         # ← NUEVO: reemplaza llm_context
    events: list[dict] | None           # ← NUEVO
    escalation: dict | None             # ← NUEVO
```

ObjectionHandler igual, más `needs_llm` (antes siempre fast_path).

### 3. _safe_compute(): Sin eval()

```python
def _safe_compute(expr: str, ctx: SessionContext) -> Any:
    """
    Evalúa expresiones aritméticas simples SIN eval().
    Soporta: números, nombres de campo, +, -, *, /
    Ejemplo: "outstanding_balance / 3" → 1000.0
    """
    tokens = expr.split()
    result = _resolve_token(tokens[0], ctx)
    
    i = 1
    while i < len(tokens) - 1:
        op_str = tokens[i]
        op_func = _ARITHMETIC_OPS.get(op_str)  # operator.add, operator.sub, etc.
        operand = _resolve_token(tokens[i + 1], ctx)
        result = op_func(result, operand)
        i += 2
    
    return round(result, 2) if isinstance(result, float) else result
```

Usa `operator` module, no `eval()`. Seguro contra inyección.

### 4. Schema PostgreSQL: Columnas nuevas

```sql
ALTER TABLE decision_rules ADD COLUMN next_state TEXT;
ALTER TABLE decision_rules ADD COLUMN strategy_prompt TEXT;
ALTER TABLE decision_rules ADD COLUMN events JSONB;
ALTER TABLE decision_rules ADD COLUMN escalation JSONB;

ALTER TABLE objection_handlers ADD COLUMN next_state TEXT;
ALTER TABLE objection_handlers ADD COLUMN strategy_prompt TEXT;
ALTER TABLE objection_handlers ADD COLUMN needs_llm BOOLEAN DEFAULT FALSE;
ALTER TABLE objection_handlers ADD COLUMN events JSONB;
```

---

## Flujo actual del resolve()

```python
def resolve(self, ctx: SessionContext) -> DecisionResult:
    # 1. Intentar match por (campaign, state, intent) con conditions
    result = self._try_rules(ctx)
    if result:
        return result
    
    # 2. Intentar objection handlers (independientes del state)
    result = self._try_objections(ctx)
    if result:
        return result
    
    # 3. No hay match → fallback a LLM con strategy_prompt genérico
    return DecisionResult(
        action="llm_fallback",
        next_state=None,
        needs_llm=True,
        strategy_prompt="No hay regla definida. Responde dentro de política...",
        ...
    )
```

---

## Integración con GoldenBridge

### En adapter.py

```python
adapter = DecisionEngineAdapter(engine)

result = await adapter.resolve(
    campaign_id=session.campaign_id,
    state=session.current_state,
    intent=intent,
    intent_confidence=confidence,
    session_variables=session.variables,
    session_id=session.session_id,
)
```

### En el servidor GoldenBridge (~línea 2342)

```python
# Hoy: intent → siempre LLM → TTS

# Después:
transition_target = campaign.get_transition(current_state, intent)

if transition_target == "@decision_engine":
    result = await decision_adapter.resolve(...)
    if not result.resolved:
        # fallback seguro al flujo LLM normal
        return
    decision = result.decision
    
    # Setear variables
    if decision["variables"]:
        session.variables.update(decision["variables"])
    
    # Disparar eventos
    if decision["events"]:
        for event in decision["events"]:
            await fire_event(event)
    
    # Escalación
    if decision["escalation"]:
        await transfer_to_human(decision["escalation"])
        return
    
    # Transicionar
    await session.state_machine.transition_to(decision["next_state"])
    
    # Fast path o LLM acotado
    if not decision["needs_llm"]:
        await tts.stream(decision["script_override"])
    else:
        if decision["filler_text"]:
            await tts.stream(decision["filler_text"])
        
        response = await llm.generate(
            system_prompt=build_prompt(
                base=campaign.prompt,
                strategy=decision["strategy_prompt"],  # ← Inyectado aquí
            ),
            user_message=transcript,
        )
        await tts.stream(response)
```

---

## Seed: BAM Mora 30 alineado con el YAML real

El seed (002_seed_bam_mora30.sql) define:

- Producto BAM con tasas y max_plan_months
- Campaña bam_mora30
- Reglas para cada transición @decision_engine:
  - `acepta_pagar`: 2 reglas por mora (low ≤15 → PAGO_TOTAL, high >15 → ASEGURAR_FECHA_HORA)
  - `tiene_dificultad`: primera vez → SOLICITAR_RDM, repeat → PAGO_MINIMO
  - `rechaza`: 2 reglas por segmento (A/B con strategy_prompt empático, C/D con direct_offer)
  - `pide_tiempo`: push vs grant según mora
  - Y más para PAGO_TOTAL, PAGO_MINIMO, NEGOCIACION_FRACCIONAMIENTO, etc.
- Objeciones (cant_pay, rechaza, etc.) con next_state y strategy_prompt

Cada regla tiene 2-3 template variantes para naturalidad en TTS.

---

## Status: 24 tests verdes

Tests cubren:
- Evaluación de condiciones (operadores, AND, empty)
- Safe compute sin eval() (división, multiplicación, division by zero, inyección)
- Rendering de templates (variables, params, missing vars)
- Resolve fast path con next_state obligatorio
- Resolve LLM acotado con strategy_prompt
- Resolve con events retornados
- Resolve con escalation
- Objection handlers (fast path y needs_llm)
- Fallback a LLM cuando no hay regla
- Prioridad entre reglas
- Velocidad (1000 resolves en <1ms)

---

## Archivos actuales en `/home/claude/rule_engine/`

```
rule_engine/
├── engine.py                    # Core: KnowledgeStore, DecisionEngine, v2
├── 001_schema.sql               # PostgreSQL schema v2
├── 002_seed_bam_mora30.sql      # Seed real alineado con bam_mora30.yaml
├── adapter.py                   # Punto de integración GoldenBridge
├── test_engine.py               # 24 tests
└── (pendiente: conftest.py, requirements.txt, README.md)
```

---

## Roadmap completo: De aquí en adelante

### Fase 1 (actual)
- ✅ Decision Engine MVP con v2
- ✅ Schema PostgreSQL actualizado
- ✅ Seed BAM mora30 real
- ✅ 24 tests verdes
- ⏳ Integración real con GoldenBridge (en otro chat de código)
- ⏳ Deploy PostgreSQL + load test

### Fase 2 (próximo)
- Multi-campaña (agregar más campañas además de bam_mora30)
- Hot-reload de reglas sin redeploy
- Conocimiento compartido entre campañas (productos, reglas genéricas)
- Trace detallado por turno (qué regla, qué template, fast_path %)
- Dashboard de cobertura (% fast path, LLM, escalation por día/campaña)

### Fase 3
- LLM como fallback inteligente (no "suelto", acotado por reglas cercanas)
- Optimizaciones TTFT: max_tokens por estado, prefix caching, modelo pequeño para estados simples

### Fase 4
- RAG: Solo cuando haya turnos que ni engine ni LLM acotado pueden resolver
- Señal: Turnos frecuentes que escalan a humano pero respuesta estaba en documentos
- Vector store: pgvector en PostgreSQL
- Pipeline de ingestión: Documentos → chunks → embedding → indexación automática

### Fase 5+
- Feedback loop: Turnos LLM → Decision tables cuando aparecen patrones
- Speculative router
- A/B testing de templates
- Análisis de efectividad por estado/intención/segmento

---

## Decisiones arquitectónicas clave

1. **@decision_engine es el punto de inyección** — El YAML no cambia. Solo detectamos cuando una transición apunta al engine.

2. **next_state es obligatorio para @decision_engine** — El engine decide a dónde ir, no el YAML.

3. **strategy_prompt es el grounding para el LLM** — No es "hazlo como quieras". Es "Cliente premium rechaza, usa tono empático, máximo 2 oraciones".

4. **Sin eval(), parser aritmético seguro** — `outstanding_balance / 3` es seguro. `drop table users` no se ejecuta.

5. **SessionContext tipado, conversión en adapter.py** — Los strings de GoldenBridge se convierten a tipos correctos al construir el contexto.

6. **Objection handlers independientes del state** — Pueden ocurrir en cualquier estado. El engine los evalúa después de las reglas normales.

7. **PostgreSQL es la fuente de verdad** — Las reglas viven en la DB, se cargan en memoria al arrancar, pueden recargarse sin redeploy.

---

## Próximos pasos concretos

### Si vas a integrar con GoldenBridge:
1. Copiar `engine.py`, `adapter.py` al repo de GoldenBridge
2. En `websocket_server.py` línea ~2342, detectar `transition_target == "@decision_engine"`
3. Llamar a `DecisionEngineAdapter.resolve()` desde el hook `@decision_engine`
4. Consumir el resultado según el flujo de arriba
5. Tests de integración async para validar que no bloquea el event loop

### Si vas a seguir modelando reglas:
1. Agregar más campañas al seed (campañas de ventas, cobranza mora 60+, etc.)
2. Modelar objeciones complejas que necesitan LLM (strategy_prompt)
3. Modelar escalaciones con metadata (target_queue, priority)
4. Validar que el % fast_path llega al 80%

### Si vas a optimizar latencia:
1. Medir TTFT actual con Qwen 27B en los estados que necesitan LLM
2. Experimentar con max_tokens, prefix caching, modelo más pequeño
3. Comparar cost/latency: ¿vale la pena un modelo pequeño para estados simples?

---

## Stack técnico

- **Lenguaje:** Python 3.10+
- **DB:** PostgreSQL 13+
- **LLM actual:** Qwen 3.5-27B (via Modal/Gotenks)
- **STT:** Steno por WSS
- **TTS:** Ursula por WebSocket
- **Vector store (futuro):** pgvector

---

## Información de contacto con el código

Todos los archivos están en `/home/claude/rule_engine/`:
- **engine.py** (480 líneas): Core completo, listo para producción
- **001_schema.sql** (160 líneas): Schema v2
- **002_seed_bam_mora30.sql** (280 líneas): 30+ reglas reales
- **adapter.py**: Punto de integración canónico
- **test_engine.py** (350 líneas): 24 tests

Pueden copiar directamente a `C:\Users\GESTION\Documents\proyectos\desicion engine\rule engine`.

---

## Qué no está (y no es necesario ahora)

- Tests de integración async con GoldenBridge (depende de que GoldenBridge esté disponible)
- RAG / vector search (Fase 4)
- Speculative router (Fase 5+)
- Panel de edición de reglas (puede hacerse después)
- Métricas en tiempo real (decisiones_por_segundo, % fast_path vivo)
- Logging estructurado con JSON (puede agregarse)

---

## Pregunta para el próximo chat

¿Cuál es tu siguiente punto? ¿Integración con GoldenBridge, más campañas, o optimización de latencia?
