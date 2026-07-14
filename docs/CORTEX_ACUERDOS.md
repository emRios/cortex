# CORTEX — Acuerdos de arquitectura canónicos

**Versión:** 2026-05-07  
**Propósito:** Documento único que recoge todos los acuerdos de arquitectura, contratos de integración y decisiones de diseño tomadas en sesiones anteriores. Cargarlo al inicio de cada sesión de trabajo.

---

## 1. Qué es Cortex

Cortex es la capa de inteligencia que GoldenBridge consume para tomar decisiones en llamadas de contact center de voz. GoldenBridge maneja el audio (STT, TTS, WebSocket, state machine). Cortex le dice qué hacer con lo que el cliente dijo.

**Principio fundamental:** Cortex se adapta a GoldenBridge, no al revés. Los contratos de GoldenBridge son inmutables.

---

## 2. Los tres planos — separación estricta

### Plano de publicación (release time)
Ocurre cuando alguien publica una campaña desde Lasik. No hay llamadas activas. Involucra: `release_coordinator`, `cortex_runtime`, `cortex_api`.

### Plano de carga (boot/reload time)
Ocurre al arrancar el servidor o activar una nueva versión. cortex_runtime lee las tablas de D2 y construye snapshots en memoria. El Decision Engine carga reglas a KnowledgeStore. **Después de este momento, PostgreSQL no participa en el turno conversacional.**

### Plano de turno (call time)
Ocurre durante cada turno de cada llamada. Todo opera sobre snapshots en memoria. **Cero queries a PostgreSQL.** La única escritura a DB es `decision_log` (auditoría async).

**INVARIANTE CRÍTICO (RUNTIME_TURN_PATH_BOUNDARY.md):** El path por turno no debe depender de lecturas de DB introducidas por el coordinador de release. Todo dato necesario para resolver un turno debe venir del snapshot en memoria o del contexto de sesión pineado al inicio de la llamada.

---

## 3. Punto único de integración con GoldenBridge — Adapter "fat"

### Decisión arquitectónica (2026-05-07)

GoldenBridge se integra con Cortex a través de **un único hook**: `classify_intent()`. El `IntentClassifierAdapter` es un adapter "fat" que orquesta internamente el clasificador, el Decision Engine y, en el futuro, RAG. **GB no conoce las tecnologías que viven detrás del adapter; solo conoce el contrato `RouterResult`.**

Razones del diseño:

1. **Open/Closed:** GB queda cerrado a modificación, abierto a extensión vía adapter.
2. **Encapsulación:** GB solo conoce `RouterResult`; no parsea `"@decision_engine"` ni reconoce el motor de reglas.
3. **Sin parseo de strings en runtime:** el adapter actúa por **inyección de dependencias**, no por inspección del contenido de `transitions`.
4. **Cuando se agregue RAG, solo cambia el adapter:** GB no se entera.

### Cambios en GoldenBridge — solo dos sitios

1. **`main.py` (instanciación):** GB construye `IntentClassifierAdapter` inyectándole clasificador + Decision Engine (+ RAG futuro).
2. **`websocket_server.py` línea ~2545 (call site):** se agregan **3 args nuevos opcionales** a la llamada existente de `classify_intent()` para pasar contexto de sesión.

`websocket_server.py` **NO requiere hooks nuevos** ni para Decision Engine ni para RAG futuro. **No existe el branch `if target_state == "@decision_engine"` en GB.**

### Contrato RouterResult (NO modificable, 5 campos)
```python
@dataclass
class RouterResult:
    intent: Optional[str] = None
    transition: Optional[str] = None
    confidence: float = 0.0
    extracted: Optional[Dict[str, Any]] = None
    latency_ms: float = 0.0
```

### Firma classify_intent — extendida con 3 params opcionales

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
    # NUEVOS — opcionales, default vacío. Permiten al adapter invocar
    # internamente al Decision Engine sin romper compatibilidad.
    session_id: str = "",
    session_variables: Optional[Dict[str, Any]] = None,
    campaign_id: str = "",
) -> RouterResult
```

GB pasa los 3 args nuevos en `websocket_server.py` (~línea 2545):

```python
session_id=session.session_id,
session_variables=session.variables,
campaign_id=session.campaign_id,
```

El `IntentRouter` legacy de GB debe absorber los 3 params con defaults para no romper la compatibilidad mientras coexistan ambas rutas.

### Reglas de consumo en GoldenBridge
- Si `confidence < intent_threshold` (default 0.7) → GB descarta, flujo normal LLM.
- Si transcript vacío → adapter retorna `RouterResult()` vacío.
- `extracted` se copia a `session.variables` → disponible como `{{var}}` en YAML.
- El adapter debe ser truthy (`if self.intent_router:`).
- `extract_fields` presente → clasificador no puede, LLM obligatorio.
- Cuando el adapter resolvió vía Decision Engine, `transition` viene con el **estado destino real** (no con el marcador `"@decision_engine"`) y `extracted` contiene `strategy_prompt` + variables. GB transiciona normal.

### El recorrido de `@decision_engine`

| Paso | Dónde | Quién procesa |
|---|---|---|
| 1. Autor escribe YAML con `"@decision_engine"` en transitions | proyecto Lasik | Persona |
| 2. Publish: cortex_runtime parsea el YAML una vez | `cortex_runtime/service.py` `_yaml_state_resolution_mode()` | Cortex |
| 3. Se escribe `"router_mapping"` en `campaign_state_resolution_policy` | DB de Cortex | Cortex |
| 4. Activate carga snapshot con `mode_by_state["X"] = "router_mapping"` | `decision_engine/adapter.py` | Cortex |
| 5. GB carga YAML; transitions siguen con `"@decision_engine"` | GoldenBridge | GB |
| 6. GB llama `classify_intent()` pasando transitions tal cual + 3 args de sesión | `websocket_server.py` ~2545 | GB |
| 7. **Adapter ignora el contenido de transitions y usa el engine inyectado** | `intent_classifier_adapter.py` | Cortex |
| 8. Engine consulta el snapshot (`mode_by_state` ya traducido) | `decision_engine/adapter.py` | Cortex |
| 9. Adapter retorna `RouterResult` con `transition` real | `intent_classifier_adapter.py` | Cortex |
| 10. GB transiciona normal | GoldenBridge | GB |

**El string `"@decision_engine"` nunca se parsea en runtime.** Su semántica se extrae en publish y vive como `resolution_mode = "router_mapping"` en el snapshot.

### Constructor del adapter

```python
class IntentClassifierAdapter:
    def __init__(
        self,
        classifier: IntentClassifier,
        decision_engine: Optional[DecisionEngineAdapter] = None,
        rag: Optional[RAGRetriever] = None,
    ):
        self._classifier = classifier
        self._decision_engine = decision_engine
        self._rag = rag
```

Clasificador es obligatorio. Decision Engine y RAG son **opt-in por inyección**. El adapter decide qué tecnología usar según qué dependencias tenga inyectadas; **no parsea strings de transitions en runtime**.

### Flujo dentro del adapter

```python
async def classify_intent(
    self, transcript, current_state, transitions, ...,
    session_id, session_variables, campaign_id,
):
    if not transcript:
        return RouterResult()

    # 1. Clasifica siempre
    classification = self._classifier.predict(transcript)

    # 2. Si hay Decision Engine inyectado, intenta resolver
    if self._decision_engine and campaign_id:
        decision = await self._decision_engine.resolve(
            campaign_id=campaign_id,
            state=current_state,
            intent=classification.intent,
            intent_confidence=classification.confidence,
            session_variables=session_variables or {},
            session_id=session_id,
        )
        if decision.resolved:
            return self._pack_with_decision(classification, decision)

    # 3. Si hay RAG inyectado (futuro)
    if self._rag:
        ...

    # 4. Retorna clasificación pura con transition fija del YAML
    return RouterResult(
        intent=classification.intent,
        transition=transitions.get(classification.intent),
        confidence=classification.confidence,
        extracted=None,
        latency_ms=...,
    )
```

### Empaquetado cuando engine resolvió

```python
def _pack_with_decision(self, classification, decision) -> RouterResult:
    return RouterResult(
        intent=classification.intent,
        transition=decision.decision["next_state"],   # estado real, no marcador
        confidence=classification.confidence,
        extracted={
            "strategy_prompt": decision.decision.get("strategy_prompt", ""),
            **decision.decision.get("variables", {}),
        },
        latency_ms=...,
    )
```

GB recibe `transition` con el estado destino real y `extracted` con `strategy_prompt` + variables. Todo viaja por el contrato existente. El estado destino del YAML consume `{{strategy_prompt}}` directamente en su `system_prompt_modifier`:

```yaml
CONFIRMAR_COMPROMISO:
  system_prompt_modifier: >
    {{strategy_prompt}}
  objective: Confirmar compromiso de pago
```

---

## 4. El mapping Router→Engine

### El problema
El Intent Router produce intents canónicos de lenguaje: `promesa_pago`, `no_puedo_pagar`. El Decision Engine consume intents operativos dependientes del estado: `acepta_pagar`, `tiene_dificultad`, `no_puede_total`. Son vocabularios distintos.

### La solución (INTENT_ALIGNMENT_SPEC.md)
El mapping `(state, router_intent) → engine_intent` se deriva del YAML de campaña. **El YAML es la fuente de verdad, no el CSV de entrenamiento.**

```python
{
    ("ESCUCHA_CLIENTE", "promesa_pago"): "acepta_pagar",
    ("ESCUCHA_CLIENTE", "no_puedo_pagar"): "tiene_dificultad",
    ("PAGO_TOTAL", "no_puedo_pagar"): "no_puede_total",
    ("NEGOCIACION_ESPECIAL", "solicita_descuento"): "contraoferta",
}
```

El mapping compilado vive en memoria como cache de runtime. Se destruye en cada reinicio. Se revalida al activar una campaña.

### Regla de validación (bloqueante al publicar)
Para cada `(state, router_intent) → engine_intent` del mapping, debe existir al menos una `decision_rule` activa en DB para `(campaign_id, state, engine_intent)`. Si no existe → campaña no se activa → `mapped_intent_without_rule`.

### Donde vive en código
En `campaign_intent_mapping` (D2). cortex_runtime la escribe durante `prepare()`. El adapter la carga al snapshot en memoria durante boot/reload.

---

## 5. Cómo cortex_runtime infiere las policies por estado

cortex_runtime.prepare() infiere `resolution_mode` directamente del YAML, **sin necesitar un campo especial ni un payload externo**:

| Condición en el YAML | resolution_mode |
|---|---|
| `is_terminal: true` | `terminal` |
| Tiene `extract_fields` | `llm_extractor` |
| Al menos una transición es `@decision_engine` | `router_mapping` |
| Ninguna de las anteriores | `llm_decision` |

Implementación en `_extract_policies()`:

```python
def _extract_policies(descriptor, states, yaml_blob):
    yaml_data = yaml.safe_load(yaml_blob)
    flow = yaml_data.get("flow", {})
    policies = []
    for state in states:
        name = state["state"]
        if state.get("is_terminal"):
            mode = "terminal"
        else:
            state_def = flow.get(name, {})
            has_decision_engine = any(
                v == "@decision_engine"
                for v in state_def.get("transitions", {}).values()
            )
            if state_def.get("extract_fields"):
                mode = "llm_extractor"
            elif has_decision_engine:
                mode = "router_mapping"
            else:
                mode = "llm_decision"
        policies.append({"state": name, "resolution_mode": mode})
    return policies
```

**No se necesita sección `cortex:` en el YAML. No se toca Golden ni Lasik.**

---

## 6. Flujo de publicación acordado

```
1. Lasik → POST /publish al Coordinator
2. Coordinator crea publish_attempt (status=requested)
3. Coordinator → GET /campaigns/{name} (verificar existencia)
4. Coordinator → POST /campaigns o PUT /campaigns/{name}
5. Coordinator → POST /campaigns/{name}/validate
6. Golden responde OK → YAML materializado
7. Coordinator actualiza checkpoint (golden_ok)
8. Coordinator → cortex_runtime.prepare() + activate()
9. Cortex responde OK
10. Coordinator responde OK final a Lasik
11. Lasik marca campaign.status = "active"
```

### Reglas de falla acordadas
- **Golden OK + Cortex FAIL:** Coordinator responde error a Lasik. Lasik no activa. Rollback solo en Cortex. YAML en Golden puede quedar materializado. **Riesgo aceptado explícitamente**, mitigado por: (1) bloqueo de activación en Lasik, (2) trazabilidad en Coordinator, (3) compensación de estado solo en Cortex.
- **Lasik solo activa** si el Coordinator confirma OK de ambos sistemas. Golden OK solo no es suficiente.

### Endpoints de Golden que usa el Coordinator (GB_CONTRACT.md)
- `GET /campaigns/{name}` — verificar existencia
- `POST /campaigns` — crear campaña
- `PUT /campaigns/{name}` — actualizar campaña
- `POST /campaigns/{name}/validate` — validar estructura

**NO se usa en esta fase:** `prepare`, `sync_active`, `abort_prepare`, `rollback_artifact`.

### Campos mínimos de `publish_attempt`

| Campo | Propósito |
|---|---|
| `release_id` | Identificador del intento |
| `campaign_id` | Campaña asociada |
| `status` | Estado global del intento |
| `checkpoint` | Punto de progreso actual |
| `golden_http_status` | Código HTTP de respuesta de Golden |
| `cortex_http_status` | Código HTTP de respuesta de Cortex |
| `last_error_code` | Código del último error |
| `last_error_message` | Mensaje del último error |
| `updated_at` | Timestamp de última actualización |

Checkpoints en orden: `requested → golden_in_progress → golden_ok → cortex_in_progress → completed/failed`

### Escenarios sin estrategia final (pendientes)

| Escenario | Estado |
|---|---|
| Coordinator cae entre Golden OK y la llamada a Cortex | Pendiente — estrategia de recovery |
| Estrategia de error del Coordinator hacia Lasik (compatibilidad + observabilidad) | Pendiente |
| Timeout total del publish (Golden + Cortex combinados) | Pendiente |

### clients.py — estado actual vs acordado
**Hecho.** `clients.py` ya usa el contrato real de Golden: `GoldenCampaignClient` (GET/POST/PUT `/campaigns` + `/validate`) y `AdminProjectionClient`. `ArtifactServiceClient` y los métodos `prepare()`, `sync_active()`, `abort_prepare()`, `rollback_artifact()` ya no existen.

*Evidencia (2026-06-02): 0 matches de `prepare/sync_active/abort_prepare/rollback_artifact/ArtifactServiceClient` en `release_coordinator/clients.py`.*

---

## 7. Base de datos — dominios y tablas

### Dominio 1: Lógica de negocio (Decision Engine) — 6 tablas — schema 001
Se crean y modifican manualmente. **Deben existir antes de publicar una campaña.**

| Tabla | Propósito |
|---|---|
| `campaigns` | Registro maestro de campañas (FK anchor) |
| `decision_rules` | Reglas: condiciones + acciones + strategy_prompt |
| `decision_log` | Auditoría de decisiones (único write durante llamada, async) |
| `response_templates` | Variantes Fast Path por regla |
| `objection_handlers` | Estrategias reutilizables cross-campaña |
| `product_config` | Configuración financiera por producto |

### Dominio 2: Traducción y resolución (Runtime) — 4 tablas — schema 002
Las escribe y lee `cortex_runtime`. Se cargan al snapshot en memoria. **Nunca se consultan durante un turno conversacional.**

| Tabla | Propósito |
|---|---|
| `runtime_version` | Versión deployable de una campaña (sha256, status: draft→validated→active→retired) |
| `campaign_state_resolution_policy` | Cómo resolver cada estado (router_mapping/llm_extractor/llm_decision/terminal) |
| `campaign_intent_mapping` | Mapping (state, router_intent) → engine_intent |
| `campaign_activation_registry` | Cuál runtime_version está activa por campaña ahora |

### Dominio 3: Publicación (Release Coordinator) — 1 tabla — schema 002

| Tabla | Propósito |
|---|---|
| `publish_attempt` | Estado del pipeline de publicación con checkpoints para recovery |

### Tablas eliminadas (prescindibles — decisión tomada)
`campaign_yaml_version`, `campaign_state_catalog`, `router_catalog_version`, `router_intent_catalog`, `campaign_activation_history`. **Hecho** en código/schema: ya no se referencian. Prompt en `docs/PROMPT_ELIMINAR_TABLAS_PRESCINDIBLES.md`.

*Evidencia (2026-06-02): 0 matches de las 5 tablas en `db/`. Caveat: verificado sobre los archivos de schema, no sobre la DB en vivo — resta confirmar el `DROP` si quedó alguna instancia corriendo.*

---

## 8. Snapshot en memoria — estructura requerida

```python
@dataclass(frozen=True)
class RuntimeSnapshot:
    campaign_id: str
    runtime_version_id: int
    decision_rules_version: int
    ready_for_traffic: bool
    mode_by_state: dict[str, str]                        # state → resolution_mode
    mapping_by_state: dict[tuple[str, str], str]         # (state, router_intent) → engine_intent
```

El `DecisionEngineAdapter` ya implementa esto con pinning de sesión: una llamada activa queda fija a una runtime_version y no cambia aunque se active una versión nueva durante la llamada.

---

## 9. Validación de router_intents (reemplaza router_catalog_version)

Al eliminar `router_catalog_version`, la validación de que un router_intent existe en el modelo se hace contra `classifier.classes_` en código:

```python
# En cortex_api/app.py, al boot: se extrae del bundle montado y se inyecta:
valid_router_intents = set(classifier.clf.classes_)
runtime_service = RuntimeService(repository, valid_router_intents=valid_router_intents)

# En _validate(), para cada mapping:
if mapping["router_intent"] not in self._valid_router_intents:
    errors.append({"code": "unknown_router_intent", ...})
```

El caller (`cortex_api` al arrancar) pasa la lista. cortex_runtime no la hardcodea; la captura **una vez al boot** como `frozenset`.

**Hecho.** La validación usa `classifier.clf.classes_` del bundle montado. `router_catalog_version` no existe en `src/`.

**Precisión:** este `frozenset` de intents válidos es una estructura **distinta** del `RuntimeSnapshot` del turno (`mode_by_state` / `mapping_by_state`, §8). No confundir ambos "snapshots": uno es el set de intents válidos para validar en *publish*; el otro es el estado de resolución por *turno*.

*Evidencia (2026-06-02): `app.py:33` `set(classifier.clf.classes_)`; constructor `service.py:16`; `frozenset` en `:23`; uso `:338`. `router_catalog_version` = 0 matches en `src/`.*

---

## 10. Carga de reglas de Decision Engine (D1)

**Pendiente definir e implementar.** El gap operativo actual es que no hay mecanismo automatizado para cargar las reglas de `decision_rules` cuando se crea o actualiza una campaña.

**Opción acordada para implementar:** Un YAML de reglas por campaña + script de importación:

```bash
python scripts/load_rules.py --yaml rules/bam_mora30_rules.yaml
```

Esto se ejecuta manualmente antes de publicar la campaña en Lasik. cortex_runtime valida durante `prepare()` que las reglas existan — si no existen, el publish falla con `mapped_intent_without_rule`.

**Formato del YAML de reglas (por definir):**
```yaml
campaign_id: bam_mora30
rules:
  - state: ESCUCHA_CLIENTE
    intent: acepta_pagar
    conditions:
      promesas_rotas:
        op: ">="
        value: 3
    action: ESCALAR_SUPERVISOR
    strategy_prompt: "Menciona fechas específicas. Presenta escalación como ayuda."
    priority: 900
```

---

## 11. Fases de integración con GoldenBridge

En todas las fases GB se toca **solo una vez** (instanciación en `main.py` + 3 args en el call site de `websocket_server.py` línea ~2545). Lo que cambia entre fases es **qué dependencias se inyectan al adapter**.

### Fase 1 (próxima): Solo clasificador
```python
adapter = IntentClassifierAdapter(classifier=classifier)
```
- El adapter solo clasifica y retorna `RouterResult` con `transition = transitions[intent]`.
- El LLM de GB sigue como fallback cuando `confidence < threshold`.
- Sin Decision Engine, sin RAG.
- Cambio en GoldenBridge: instanciar `IntentClassifierAdapter` en lugar de `IntentRouter` legacy (~10 líneas en `main.py`) + agregar 3 args en el call site (~3 líneas en `websocket_server.py`).

### Fase 2: Clasificador + Decision Engine
```python
adapter = IntentClassifierAdapter(
    classifier=classifier,
    decision_engine=decision_engine_adapter,
)
```
- **No se modifica `websocket_server.py` adicionalmente.** GB solo recibió 3 args nuevos en Fase 1.
- El adapter, por tener `decision_engine` inyectado, intenta resolver internamente cuando recibe `campaign_id`. Si el engine resuelve, retorna `RouterResult` con `transition = next_state` real y `extracted = {strategy_prompt, ...vars}`.
- Si el engine no resuelve (`fallback_reason`), el adapter cae a la transición fija del YAML.

### Fase 3: Clasificador + Decision Engine + RAG
```python
adapter = IntentClassifierAdapter(
    classifier=classifier,
    decision_engine=decision_engine_adapter,
    rag=rag_retriever,
)
```
- **GB sigue sin tocarse.** El adapter, por tener `rag` inyectado, lo usa para enriquecer la decisión cuando aplique.

### Transporte de snapshots a GB (decisión abierta, con costo)

El engine corre in-process en GB y necesita reglas/snapshots en memoria al arranque. Pasar a Fase 2 **no es** cambiar `decision_engine=None`: requiere decidir el transporte y, según la opción, construir código nuevo.

- **A · `from_db(db_conn)`** — GB lee la Postgres de Cortex directamente. Existe (`adapter.py:210`), pero **viola** el boundary de `DECISION_ENGINE_INTEGRATION_BOUNDARY.md`.
- **B · HTTP a `cortex_api`** — respeta el boundary, pero **el endpoint de snapshots NO existe** (`cortex_api` solo expone `/health` + routers runtime/release). Es **código nuevo**, no un parámetro.

*Evidencia (2026-06-02): `main.py:307` `decision_engine=None`; `cortex_api/app.py:73-78` sin endpoint de snapshots.*

---

## 12. Módulos existentes y estado

| Módulo | Ubicación | Estado | Tests |
|---|---|---|---|
| Intent Router | `src/intent_router/` | Completo | 30 pass |
| Decision Engine | `src/decision_engine/` | Completo | 145 pass |
| DecisionEngineAdapter | `src/decision_engine/adapter.py` | Completo | 45 pass |
| cortex_runtime | `src/cortex_runtime/` | Completo | 17 pass |
| release_coordinator | `src/release_coordinator/` | Completo (clients ya alineado, ver §6) | 15 pass |
| cortex_api | `src/cortex_api/` | Completo | — |
| IntentClassifierAdapter (fat) | `src/intent_classifier_adapter.py` | **Completo** — orquesta clasificador + engine + rag por inyección per §3 (v1.4.0) | tests existentes pasan |
| RAG | `src/rag/` | Stub vacío | — |

---

## 13. Pendientes ordenados por prioridad

> Estado verificado contra código en disco el **2026-06-02**. ✅ hecho · 🟡 parcial · ⬜ pendiente.

### P0 — Bloquea integración
1. ✅ **Hecho.** Reescribir `ArtifactServiceClient` en `release_coordinator/clients.py` → ya usa `GoldenCampaignClient` + `AdminProjectionClient` con el contrato real (ver §6).
2. ✅ **Hecho.** Refactor de `IntentClassifierAdapter` de thin a fat → acepta `decision_engine` y `rag` opcionales; GB lo instancia en `main.py:302-309`.
3. ✅ **Hecho.** `IntentRouter` legacy de GB absorbe los 3 params nuevos → `intent_router.py:140` ("Spec-005 — kwargs absorbidos").
4. ✅ **Hecho.** `websocket_server.py` pasa los 3 args nuevos (`~2719`) **sin** branch `@decision_engine` (numstat `10 0`, solo adiciones).
5. ✅ **Resuelto.** Cómo llega el YAML a `prepare()`: **filesystem compartido**. El coordinator lee `GOLDEN_CAMPAIGNS_DIR/{name}.yaml` (`_load_materialized_yaml`) y llama `prepare()` con `descriptor={}` (`release_coordinator/service.py:273`).
6. ✅ **Hecho.** Inferencia de policies desde el YAML → `_yaml_state_resolution_mode` (`service.py:652-679`) infiere `router_mapping`/`terminal`/`llm_extractor`/`llm_decision` desde `@decision_engine`/`is_terminal`/`extract_fields`. Es el **lector de `@decision_engine`** descrito en §3.

### P1 — Necesario antes de primera llamada real
7. ⬜ **Pendiente.** Carga de reglas D1 — `load_rules.py` **no existe** (confirmado: glob vacío). Bloquea el e2e con engine (M2), no el deploy del clasificador (M1).
8. ⬜ **Pendiente / reformular.** Reentrenar a 30 intents consolidados. El bundle vigente (`v2`) tiene **34 clases**, no 30 (ver §15). Decidir si 34 es definitivo o se llega a 30.
9. ✅ **Hecho.** 5 tablas prescindibles → ya no se referencian en `db/` (ver §7).
10. ✅ **Hecho.** Validación de router_intents migrada de DB a código (`classifier.clf.classes_`) (ver §9).

### P2 — Mejoras operativas
11. ⬜ **No verificado.** Alinear checkpoints de `publish_attempt`: `requested → golden_in_progress → golden_ok → cortex_in_progress → completed/failed`. (Sin evidencia recolectada — se deja como está.)
12. 🟡 **Parcial.** Conectar `DecisionEngineAdapter` al runtime activo: `from_db()` y `DatabaseRuntimeSnapshotLoader` **existen** (cargan `campaign_activation_registry` + policies + mappings). Falta el **wiring en GB** (hoy pasa `decision_engine=None`, `main.py:307`) y decidir el transporte de snapshots (ver §11).
13. ⬜ **No verificado.** Endpoint `/releases` responde 202 background. (Sin evidencia recolectada — se deja como está.)
14. ✅ **Hecho.** Cortex está en Git (branch `005-adapter-hibrido-orquestacion` con historial).

---

## 14. Mappings de las 3 campañas activas

Los mappings completos `(estado, router_intent) → engine_intent` para las campañas reales están en:
- `docs/MAPPINGS_BAM_MORA30.md` — cobranza bam_mora30

Pendiente generar para:
- `ficohsa_goat` — ventas Ficohsa (perfil + comercios → LLM, estructura genérica → clasificador)
- `ficohsa_shejo` — ventas Ficohsa versión alternativa

---

## 15. Intents del clasificador — bundle v2 con 34 clases

La consolidación apuntó a ~30, pero el reentrenamiento produjo el bundle **v2 con 34 clases** (`models/intent_router_v2`, serializado en sklearn 1.7.2), que es el **artefacto operativo** y el alineado con `MAPPINGS_BAM_MORA30.md` (0 router_intents muertos). El objetivo "exactamente 30" sigue abierto como decisión (§13 P1.8), pero el artefacto vigente es de 34.

*Evidencia (2026-06-02): `metadata.json` + `len(classifier.clf.classes_)` = 34; los 22 router_intents del mapping bam_mora30 ∈ `classes_`. La lista de abajo (30) es el objetivo histórico, no el bundle real.*

### Los 30 intents (objetivo histórico de consolidación)

```
Cobranza (9):
  acepta_pagar, no_puede_pagar, ya_pague, tiene_dificultad,
  explica_situacion, propone_monto, solicita_fraccionar,
  reclamo_fraude, no_reconoce_producto

Identidad y disponibilidad (3):
  confirma_identidad, no_es_titular, no_puede_hablar

Ventas — perfil (4):
  perfil_cashback, perfil_gasolina, perfil_viajero, perfil_mixto

Logística (4):
  prefiere_correo, prefiere_whatsapp, prefiere_llamada, acepta_transferencia

Transversales (10):
  acepta, rechaza, confirma, niega, corrige,
  da_dato, no_da_dato, objecion, solicita_info, reagendar, unknown
```

### Intents que maneja el LLM (no el clasificador)
- Intents técnicos de flujo: `inicio`, `cliente_habla`, `avanzar`, `confirmado`, `incorrecto`, `terminar llamada`
- Intents de comercios específicos de Ficohsa: `la_torre`, `compras_comercios`, `restaurantes_super`, `otros_comercios`
- Estados con `extract_fields` (fecha, monto, teléfono, horario)
- Preguntas cerradas de selección de perfil

---

## 16. Servidor de producción

```
Host:    eraxiom@16.58.43.143 (Ubuntu 22.04)
Python:  3.10
ONNX:    /opt/models/bge-m3-onnx/
Modelo:  ~/intent_router/models/intent_router_v1/
DB:      PostgreSQL en decision_engine_db (puerto 5432, user de_user, db decision_engine)
Cortex:  ~/intent_router/ (rename pendiente a ~/cortex/)
GB:      /srv/GoldenBridge/
```

Conexión a DB de Cortex:
```bash
docker exec -it decision_engine_db psql -U de_user -d decision_engine
```

---

## 17. Documentos canónicos del proyecto

| Documento | Propósito |
|---|---|
| Este archivo | Acuerdos maestros — cargar al inicio de cada sesión |
| `RUNTIME_TURN_PATH_BOUNDARY.md` | 8 invariantes del turno conversacional sin DB |
| `INTENT_ALIGNMENT_SPEC.md` | Contrato Router→Engine, mapping desde YAML |
| `GB_CONTRACT.md` | Endpoints de Golden que el Coordinator usa |
| `DECISION_ENGINE_INTEGRATION_BOUNDARY.md` | DecisionEngineAdapter como única ruta |
| `CORTEX_MODELO_FUNCIONAL.md` | Explicación completa del sistema con ejemplos |
| `CORTEX_EJEMPLO_END_TO_END.md` | Flujo día 0 hasta producción con SQL |
| `MAPPINGS_BAM_MORA30.md` | Mappings y SQL de bam_mora30 |
| `PROMPT_INTEGRACION_GB.md` | Prompt para implementar IntentClassifierAdapter — **OBSOLETO** (refleja diseño thin previo); el diseño vigente es el adapter "fat" descrito en §3 |
| `PROMPT_DATASET_30_INTENTS.md` | Prompt para generar dataset de 30 intents |
| `PROMPT_ELIMINAR_TABLAS_PRESCINDIBLES.md` | Prompt para eliminar 5 tablas |

---

## 18. Cómo usar este documento

Al iniciar una sesión nueva:

```
Lee docs/CORTEX_ACUERDOS.md. Es el documento maestro de arquitectura.
No generes código a menos que diga "implementa", "crea", "modifica" o equivalente.
Una pregunta es solo una pregunta.
No expliques dominio bancario/financiero.
```

Si algo en esta sesión contradice este documento, el documento tiene precedencia. Si se toma una nueva decisión que actualiza un acuerdo, actualizar este archivo.

---

## 19. TD operativo — entrada de YAML materializado a Cortex

**Decisión vigente:** el Coordinator lee el YAML materializado desde filesystem compartido vía `GOLDEN_CAMPAIGNS_DIR` y lo entrega a `cortex_runtime.prepare()` como `yaml_blob`.

**Acoplamiento operativo aceptado:** el deploy de Cortex debe tener acceso de lectura al mismo directorio donde Golden materializa campañas (`${GOLDEN_CAMPAIGNS_DIR}/{campaign_name}.yaml`). Si el directorio no está montado, no existe, o el archivo no está disponible tras `golden_ok`, el publish no puede avanzar a `runtime_preparing`.

**Ticket de deuda:** migrar `_load_materialized_yaml()` a lectura HTTP solo cuando Golden extienda `GB_CONTRACT.md` con un endpoint que devuelva el YAML materializado. El `GET /campaigns/{name}` actual sigue siendo únicamente una sonda de existencia `200/404`; no debe asumirse que retorna el YAML.
