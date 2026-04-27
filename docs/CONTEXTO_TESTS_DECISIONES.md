# Contexto de Decisiones: Decision Engine v2 - Tests
**GoldenBridge / Guatemala**
**Fecha:** Abril 2026
**Propósito:** Llevar contexto de decisiones de diseño a Claude Code para continuar desarrollo de tests

---

## 1. ESTADO ACTUAL DEL PROYECTO

### Lo que ya existe y funciona:
- `engine.py` (480 líneas) — Core del motor, implementado y testeado
- `adapter.py` — Bridge canónico con GoldenBridge, async-safe y con fallback
- `test_engine.py` — 24 tests, todos pasan
- Schema PostgreSQL completo (`001_initial.sql`)
- Seed de campaña piloto BAM Mora 30 (`003_bam_mora30.sql`)

### Lo que NO se ha hecho aún:
- Integración con GoldenBridge (websocket_server.py) — es Fase 1 pendiente
- Deploy en producción
- Dashboard de analytics

---

## 2. ARQUITECTURA: DECISIONES CLAVE

### El flujo completo corregido:
```
STT → LLM → Engine → TTS → Audio
```
- **STT**: convierte audio del cliente en texto (corre en Modal)
- **LLM**: comprende el texto + genera respuesta en texto (corre en Modal)
- **Engine**: decide QUÉ hacer, calcula, valida reglas (Python + PostgreSQL, NO Modal)
- **TTS**: convierte texto en audio (corre en Modal)

**IMPORTANTE:** El LLM no genera audio. El TTS genera audio. El LLM solo genera texto.

### División de responsabilidades Engine vs LLM:
- **Engine decide QUÉ**: valida reglas, calcula montos, detecta patrones, define acción
- **LLM decide CÓMO**: convierte datos estructurados en conversación natural adaptada al cliente
- **TTS convierte**: texto → audio

### El Engine le entrega al LLM dos cosas:
1. **`variables`**: datos ya calculados con precisión (montos, tasas, fechas, patrones)
2. **`strategy_prompt`**: instrucciones de tono, estrategia y límites no negociables

### Por qué no se puede quitar el LLM:
- Sin LLM no hay quien entienda lo que dice el cliente en lenguaje natural (comprensión)
- Sin LLM no hay quien convierta `{monto: 4830, tasa: 18}` en una oración humana (generación)
- Sin LLM el sistema solo puede manejar el 15% Fast Path (respuestas robóticas)
- Quitarlo obligaría a escribir miles de frases pre-escritas imposibles de mantener

### Los tres modos de operación:
| Modo | % de turnos | Qué pasa |
|---|---|---|
| Fast Path | 15% | Engine responde directo → TTS. Sin LLM. |
| LLM Acotado | 80% | Engine da variables + strategy_prompt → LLM genera → TTS |
| LLM Libre | 5% | No hay regla aplicable, LLM maneja completamente |

---

## 3. ESTRATEGIA DE TESTS: DECISIONES CLAVE

### Contexto del problema:
Los modelos STT, LLM y TTS corren en **Modal** y son caros de ejecutar. Se necesita una estrategia de tests que valide el sistema sin levantar los modelos.

### Lo que ya está validado y NO necesita más pruebas:
- Calidad de voz del TTS ✅
- Precisión del STT con acento guatemalteco ✅
- Calidad de respuestas del LLM ✅

### Enfoque adoptado: probar el Engine aislado
El Engine es puro Python + PostgreSQL. No necesita Modal. Todo su valor de negocio es 100% testeable sin costo.

### Patrón de Fakes (Mocks) acordado:

```python
class FakeSTT:
    """Salta la transcripción, inyecta texto directamente"""
    def transcribe(self, audio) -> str:
        return "texto directo para prueba"

class FakeLLM:
    """Captura lo que recibe, devuelve respuesta fija"""
    def __init__(self):
        self.ultimo_strategy_prompt = None
        self.ultimas_variables = None
    
    def generate(self, strategy_prompt: str, variables: dict) -> str:
        self.ultimo_strategy_prompt = strategy_prompt
        self.ultimas_variables = variables
        return "respuesta fake para continuar flujo"

class FakeTTS:
    """Captura el texto que iba a ser leído, no genera audio"""
    def __init__(self):
        self.last_text = None
    
    def speak(self, text: str) -> bytes:
        self.last_text = text
        return b""
```

### Lo que se puede probar con Fakes (costo Modal = Q.0):
- Lógica del Engine (condiciones, cálculos, acciones)
- Detección de intents (con FakeSTT + texto directo)
- Contrato Engine → LLM (¿llegan las variables correctas? ¿el strategy_prompt tiene contenido?)
- Flujo completo de conversación (FakeSTT + FakeLLM + FakeTTS)
- Performance (1000 resolves < 1 segundo)
- Hot-reload de reglas

---

## 4. TRES CATEGORÍAS DE TESTS A IMPLEMENTAR

### Categoría 1: Determinismo
**Objetivo:** Verificar que mismo input → mismo output, siempre, sin excepción.

Tests a implementar:
- `test_mismo_input_mismo_output_100_veces` — 100 ejecuciones del mismo contexto
- `test_determinismo_bajo_carga_concurrente` — 20 threads simultáneos
- `test_orden_de_reglas_es_deterministico` — prioridad alta siempre gana
- `test_contexto_irrelevante_no_afecta_resultado` — campos extra no contaminan

### Categoría 2: Precisión Matemática
**Objetivo:** Verificar que los cálculos usan `Decimal`, no `float`, y que los resultados son exactos.

Tests a implementar:
- `test_calculo_cuota_exacto` — fórmula de amortización verificada con Decimal independiente
- `test_no_hay_error_de_flotante` — 1075.00, no 1074.9999999
- `test_calculo_mora_acumulada` — mora diaria × días = exacto
- `test_descuento_no_excede_maximo_permitido` — respeta `max_discount_pct` de `product_config`
- `test_ratio_endeudamiento_calculo_exacto` — (deuda + cuota) / ingreso = exacto
- `test_limite_exacto_aprobacion` — 34.99% aprobado, 35.00% aprobado, 35.01% rechazado

### Categoría 3: Regresión (Casos Dorados)
**Objetivo:** Proteger contra el error más común — alguien cambia una regla en BD y sin querer rompe otra cosa.

Casos dorados a proteger:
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

---

## 5. CONTRATO ENGINE → LLM (crítico para tests de integración futura)

El Engine siempre debe entregar al LLM:

### Para caso de crédito personal:
```python
variables_requeridas = [
    "monto_aprobable",
    "monto_solicitado",
    "cuota_mensual",
    "tasa_anual",
    "alternativas"
]
```

### Para caso de promesa rota:
```python
variables_requeridas = [
    "promesas_rotas",
    "fechas_incumplidas",  # lista con 3 fechas
    "patron_detectado",
    "accion"
]
```

### Invariantes del contrato:
- Si `fast_path == False` → `strategy_prompt` nunca puede ser `None` ni vacío
- Si `fast_path == True` → `script_override` siempre tiene texto
- `variables` nunca puede tener valores `None` (el LLM no sabe manejar eso)

---

## 6. FASE ACTUAL Y SIGUIENTE PASO

### Fase actual: Validar Engine aislado
- ✅ 24 tests base pasan
- 🔲 Implementar tests de determinismo
- 🔲 Implementar tests de precisión matemática
- 🔲 Implementar tests de regresión (casos dorados)
- 🔲 Crear archivo `test_determinism_precision.py`

### Siguiente fase: Integración con GoldenBridge
- Hook de 15 líneas en `websocket_server.py` (~línea 2270)
- Activar `DecisionEngineAdapter`
- Tests de integración con Fakes
- **NO se hace hasta que los tests del Engine estén completos**

---

## 7. ESTRUCTURA DE ARCHIVOS DEL PROYECTO

```
rule_engine/
├── src/
│   ├── engine.py           # Core implementado ✅
│   └── adapter.py         # Bridge canónico con GB ✅
├── db/
│   ├── schema/
│   │   └── 001_initial.sql ✅
│   └── seed/
│       └── 003_bam_mora30.sql ✅
├── tests/
│   ├── test_engine.py              # 24 tests existentes ✅
│   └── test_determinism_precision.py  # 🔲 Por crear
└── docs/
    ├── CONTEXTO_COMPLETO_DECISION_ENGINE_V2.md
    └── CONTEXTO_TESTS_DECISIONES.md  ← este archivo
```

---

## 8. CÓMO USAR ESTE DOCUMENTO EN CLAUDE CODE

Al iniciar sesión en Claude Code, ejecutar:

```
> Lee CONTEXTO_COMPLETO_DECISION_ENGINE_V2.md y CONTEXTO_TESTS_DECISIONES.md
> Estamos en la fase de tests del Engine aislado
> El siguiente paso es crear test_determinism_precision.py con las 3 categorías documentadas
```

Claude Code podrá leer los archivos existentes, crear los nuevos tests, ejecutarlos y ver los resultados directamente.
