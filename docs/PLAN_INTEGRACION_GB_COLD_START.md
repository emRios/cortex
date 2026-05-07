# Plan de integración Cortex ↔ GoldenBridge — Cold Start

**Fecha:** 2026-05-07  
**Prioridad declarada:** IntentClassifierAdapter conectado a GoldenBridge real  
**Estrategia:** modificar GoldenBridge ahora, no usar mocks  
**Meta:** una llamada real donde GB delegue clasificación a Cortex

---

## Filosofía del plan

**Cada fase es una capa de validación.** No se avanza a la siguiente sin verde explícito en gate. Si una fase falla, no se corrige "rápido" para avanzar — se corrige y se vuelve a validar.

**Riesgo controlado en cada paso.** El IntentClassifierAdapter activado en `shadow_mode` significa: el LLM legacy decide, el clasificador clasifica en paralelo y loguea. Cero riesgo de regresión en producción mientras validamos paridad.

**No se toca el Decision Engine en este plan.** Integración 2 (`@decision_engine` en GB) queda para una segunda iteración. El alcance es Integración 1 (clasificación).

---

## Pre-requisitos (verificar antes de empezar)

Estado del código según el zip que compartiste:

| Componente | Estado | Bloqueante? |
|---|---|---|
| `IntentClassifierAdapter` | Implementado, thin adapter, `__bool__=True` | OK |
| `GoldenCampaignClient` (4 endpoints reales) | Implementado | OK |
| Inferencia de policies desde YAML | Implementado en `_yaml_state_resolution_mode()` | OK |
| Validación router_intents contra `frozenset` | Implementado en `RuntimeService.__init__` | OK |
| Coordinator pasa `yaml_blob` desde filesystem de Golden | Implementado | OK |
| Modelo del clasificador entrenado en `MODEL_DIR` | Por verificar | **Sí** |
| Reglas D1 (`decision_rules`) cargadas para `bam_mora30` | No existe mecanismo | No para Track 1, **sí** para Track 2 |

**Acción inmediata antes de Fase 1:** confirmar que `MODEL_DIR` apunta a un bundle válido (logreg.joblib + tfidf.joblib + metadata.json + ONNX). Sin esto, `IntentClassifierAdapter.__init__` falla.

---

## Fase 1 — Smoke test del adapter en aislamiento (1 día)

**Objetivo:** confirmar que `IntentClassifierAdapter` funciona standalone antes de tocar GoldenBridge.

### Tareas

1. Activar entorno con el modelo entrenado disponible
2. Ejecutar tests unitarios existentes del adapter (`tests/test_intent_classifier_adapter.py` si existen)
3. Smoke manual: instanciar adapter, llamar `classify_intent()` con frases conocidas, verificar `RouterResult` válido

### Validaciones

- `IntentClassifierAdapter()` retorna sin excepciones
- `bool(adapter) is True`
- Frases conocidas producen los intents esperados
- Latencia < 200ms por clasificación
- `transcript=""` retorna `RouterResult()` con todos los campos default
- `extract_fields` no None retorna `extracted=None` y deja al LLM hacerlo

### Gate de salida

✅ El adapter clasifica correctamente sin GoldenBridge. Listo para integrar.

❌ Si falla: el problema está en el modelo, en el bundle, o en el código del adapter. **NO avanzar a Fase 2** hasta resolver.

---

## Fase 2 — Modificar GoldenBridge (1-2 días)

**Objetivo:** reemplazar el `IntentRouter` legacy por `IntentClassifierAdapter` en GoldenBridge, en `shadow_mode`.

### Cambios concretos

**Archivo 1: `src/main.py` de GoldenBridge (~10 líneas)**

Reemplazar la instanciación del IntentRouter:

```python
# ANTES
intent_router_instance = IntentRouter(
    api_key=gotenks_api_key,
    model=router_model,
    base_url=gotenks_url,
    temperature=router_config.get("temperature", 0.0),
    max_tokens=router_config.get("max_tokens", 150),
)

# DESPUÉS
classifier_config = config.get("intent_classifier", {})
if classifier_config.get("enabled", False):
    from intent_classifier_adapter import IntentClassifierAdapter
    # Rutas resueltas desde variables de entorno: CORTEX_BUNDLE_DIR y opcionalmente CORTEX_ONNX_DIR.
    # bundle_dir y onnx_dir pueden omitirse si las variables de entorno están definidas.
    intent_router_instance = IntentClassifierAdapter(
        threshold=classifier_config.get("threshold", 0.4),
        margin=classifier_config.get("margin", 0.2),
    )
else:
    intent_router_instance = IntentRouter(
        api_key=gotenks_api_key,
        model=router_model,
        base_url=gotenks_url,
        temperature=router_config.get("temperature", 0.0),
        max_tokens=router_config.get("max_tokens", 150),
    )
```

**Archivo 2: `config/default.yaml` de GoldenBridge (~4 líneas)**

```yaml
intent_classifier:
  enabled: false  # opt-in: arrancar en false, activar en staging
  threshold: 0.4
  margin: 0.2
  # Rutas configuradas por variables de entorno (no en config.yaml):
  #   CORTEX_BUNDLE_DIR=/srv/bundles/intent_v1
  #   CORTEX_ONNX_DIR=/opt/models/bge-m3-onnx  (opcional — tiene fallback)
```

**Archivo 3: `websocket_server.py` de GoldenBridge — 0 líneas**

No tocar. El adapter mantiene la misma signature `classify_intent()`. GB no se entera del cambio.

### Validaciones

- GB arranca con `intent_classifier.enabled: false` → comportamiento idéntico al actual (zero regression)
- GB arranca con `intent_classifier.enabled: true` → adapter se carga, modelo se inicializa, no hay errores en startup
- El log de GB muestra `model_load_success` con `intent_count=N` correcto

### Gate de salida

✅ GB arranca con el adapter cargado. `bool(self.intent_router) is True`. Una llamada de prueba transcripta correctamente clasifica.

❌ Si falla: probablemente el path del bundle, dependencias, o `MODEL_DIR` mal configurado. **NO avanzar a Fase 3** hasta que GB arranque limpio.

---

## Fase 3 — Shadow mode (3-5 días, depende del tráfico)

**Objetivo:** medir paridad entre el clasificador y el LLM legacy en llamadas reales SIN cambiar el comportamiento del sistema.

### Cómo se implementa shadow mode

El `IntentClassifierAdapter` actual NO tiene shadow mode interno. La lógica shadow vive en GoldenBridge — específicamente en cómo se decide qué resultado usar.

Hay dos opciones:

**Opción A: Adapter dual en GB**

```python
# En main.py de GB
legacy_router = IntentRouter(...)
classifier_adapter = IntentClassifierAdapter(...)

if classifier_config.get("shadow_mode", False):
    intent_router_instance = ShadowModeWrapper(
        primary=legacy_router,
        shadow=classifier_adapter,
    )
else:
    intent_router_instance = classifier_adapter  # producción
```

Donde `ShadowModeWrapper.classify_intent()` llama a ambos en paralelo, retorna el del primary, loguea ambos resultados con un correlation_id.

**Opción B: Activar el clasificador como single mode pero loguear comparación**

Más simple: solo el clasificador decide, pero cuando hay incertidumbre (abstention) cae al LLM. Loguear todo.

**Recomendación:** Opción A para esta fase. Da datos de paridad real sin riesgo.

### Tareas

1. Implementar `ShadowModeWrapper` (~30 líneas, queda en GB no en Cortex)
2. Activar en staging con tráfico real
3. Loguear cada turno: `transcript`, `legacy_intent`, `legacy_confidence`, `classifier_intent`, `classifier_confidence`, `classifier_abstained`, `match`
4. Acumular ≥1000 turnos
5. Análisis offline: matriz de confusión, % match, casos donde el clasificador acierta y el LLM falla, casos opuestos

### Validaciones

- Acuerdo ≥ 80% entre clasificador y LLM en turnos no abstenidos
- En casos de desacuerdo, revisar manualmente cuál tiene razón (muestra de 50)
- Latencia del clasificador consistente con Fase 1 (sin degradación bajo carga)
- Rate de abstención del clasificador en datos reales coincide con el de evaluación offline

### Gate de salida

✅ Métricas de paridad documentadas. Decisión informada de pasar a producción.

❌ Si paridad < 70% o el clasificador falla en patrones críticos: el modelo necesita reentreno. Volver a Fase 0 con el dataset corregido.

---

## Fase 4 — Producción staged (1 semana)

**Objetivo:** activar el clasificador en producción con rollback inmediato disponible.

### Estrategia de despliegue

**Día 1:** 5% del tráfico al clasificador (resto al LLM)  
**Día 3:** 25%  
**Día 5:** 50%  
**Día 7:** 100%

Implementación: feature flag por session_id (hash determinístico). El mismo cliente siempre tiene la misma experiencia.

### Métricas a vigilar (alertas configuradas)

- **Latencia P99** del clasificador < 150ms
- **Rate de abstención** estable (no debería dispararse de pronto)
- **Errores en `classify_intent()`** = 0
- **Métricas de negocio**: % de transiciones correctas, % de turnos que cayeron al LLM (extract_fields o abstención)

### Plan de rollback

Si cualquier métrica se sale de banda durante 5 minutos consecutivos:

1. Cambiar `intent_classifier.enabled: false` en config
2. Reiniciar GB (no hay hot-reload del adapter en este alcance)
3. GB vuelve a usar el `IntentRouter` legacy automáticamente
4. Tiempo de rollback: < 2 minutos

### Gate de salida

✅ 100% del tráfico en el clasificador por 48h sin alertas. Latencia, accuracy y costos en línea con expectativa.

---

## Riesgos identificados y mitigaciones

| Riesgo | Probabilidad | Impacto | Mitigación |
|---|---|---|---|
| Modelo no entrenado o bundle corrupto | Media | Bloquea Fase 2 | Smoke test en Fase 1 antes de tocar GB |
| Drift entre dataset sintético y STT real | Alta | Baja accuracy en producción | Shadow mode (Fase 3) detecta antes de impacto |
| Latencia P99 alta bajo carga | Media | UX degradada | Medir bajo carga real en Fase 3 |
| Cambio en `RouterResult` rompe GB | Baja | Crítico | `RouterResult` es `frozen=True` con 5 campos exactos |
| Adapter no truthy | Baja | GB hace fallthrough | `__bool__` retorna True explícitamente |
| Modelo falta en startup | Media | GB no arranca | Config `enabled: false` por defecto, opt-in explícito |

---

## Lo que NO está en este plan

**Decision Engine (Integración 2).** Hook de `@decision_engine` en `websocket_server.py` queda fuera. Se aborda después que el clasificador esté estable en producción.

**Carga de reglas D1.** No es necesario para Integración 1. Solo se requiere cuando arranque la Integración 2.

**Reentreno con dataset de 30 intents.** Asume que el modelo actual es suficiente. Si Fase 3 muestra que no, se introduce el reentreno como Fase 3.5.

**Publish flow desde Lasik.** Independiente del clasificador. Lo que hay implementado funciona; este plan no lo toca.

**Modificaciones al Decision Engine, cortex_runtime, release_coordinator.** Son piezas estables; no se tocan.

---

## Cronograma estimado

| Fase | Duración | Dependencias |
|---|---|---|
| Fase 1 — Smoke test aislado | 1 día | Modelo entrenado disponible |
| Fase 2 — Modificar GB | 1-2 días | Fase 1 OK |
| Fase 3 — Shadow mode | 3-5 días | Fase 2 OK + tráfico de staging |
| Fase 4 — Producción staged | 7 días | Fase 3 con paridad ≥80% |

**Total: 12-15 días** para tener clasificador en producción con confianza.

---

## Decisiones que necesito tomadas antes de arrancar

1. **¿Tenemos modelo entrenado disponible?** Si no, antes de Fase 1 hay que reentrenar (1 día más).
2. **¿Hay ambiente de staging con tráfico real?** Si no, Fase 3 no se puede ejecutar como está descrita.
3. **¿Quién tiene acceso para modificar `main.py` y `config/default.yaml` de GoldenBridge?** Si no soy yo, hay que coordinar con ese equipo.
4. **¿Implemento `ShadowModeWrapper` en GB o usamos Opción B (más simple)?**

Una vez confirmado lo de arriba, arrancamos con Fase 1.
