# Auditoría GB ← Cortex `intent_router` / `RouterResult`

Repo: `/srv/GoldenBridge` · rama `api` · **solo lectura, nada modificado.**
Punto de consumo productivo: `src/server/websocket_server.py:3446-3589` (dentro de `_process_transcript`).
Fecha: 2026-07-14.

---

## P1 — FALLBACK POR CONFIDENCE — ✅ VERIFICADO

**Evidencia:** `src/server/websocket_server.py:3490-3516`

```python
min_confidence = 0.7
if sm.flow_config:
    min_confidence = sm.flow_config.intent_threshold
if router_result.confidence < min_confidence:
    logger.info("Router confidence below threshold, skipping transition", ...)
    from ..processors.intent_router import RouterResult
    router_result = RouterResult()  # Reset — let LLM handle it
```

Cuando `confidence < threshold`, GB **reemplaza el resultado por un `RouterResult()` vacío**
(`transition=None`, `extracted=None`, `confidence=0.0`). A partir de ahí: el bloque de `extracted`
(3524) se salta, el de `transition` (3541) se salta, y la auto-transición (3567) se salta. El flujo
cae al LLM grande normal (3594+). Es exactamente la opción (a) del acuerdo: **descarta y continúa
con el LLM**.

**Implicación para lite (confidence 0.0 / transition None):** un `RouterResult(confidence=0.0,
transition=None)` cumple `0.0 < 0.7` → se resetea → LLM toma el turno. Comportamiento seguro y ya
cubierto.

---

## P2 — QUÉ THRESHOLD SE USA — ✅ VERIFICADO (con matiz)

**Evidencia comparación:** `src/server/websocket_server.py:3491-3493` → usa
`sm.flow_config.intent_threshold` (default `0.7` si `flow_config` es None).
**Evidencia normalización:** `src/campaign/campaign_loader.py:119-127` y `parse_flow_config`
`585-590`:

```python
raw_threshold = config_dict.get("intent_threshold", 0.7)
if raw_threshold > 1:
    intent_threshold = raw_threshold / 100   # 70 → 0.7
else:
    intent_threshold = float(raw_threshold)
```

GB compara siempre contra la **fracción normalizada** `CampaignFlowConfig.intent_threshold` (0–1).
Precedencia: si existe el bloque `flow_config` (loader `110-114`), se usa
`flow_config.intent_threshold` y **el root `intent_threshold` se ignora**; solo cuando NO hay bloque
`flow_config` se lee el root (rama `else` `118-129`). El `70` se normaliza a `0.7` en cualquiera de
las dos rutas. Default `0.7` si falta.

**Matiz/riesgo:** si el YAML trae bloque `flow_config` **sin** `intent_threshold` pero sí
`intent_threshold: 70` en el root, gana el default `0.7` de `parse_flow_config`, no el root. El
engine tiene un segundo check en `state_machine_engine.py:420` (`evaluate_transitions`) pero esa
función NO está en el camino productivo del router; el WS server usa su propio `min_confidence`.

---

## P3 — GATING DE `extract_fields` — ❌ REFUTADO

**Evidencia:** `src/server/websocket_server.py:3454-3488`

```python
if current and current.transitions:
    extract_field_info = None
    if current.extract_fields and sm.extraction_config:
        ...  # construye el schema y lo pasa al router
    router_result = await self.intent_router.classify_intent(
        transcript=transcript, ...,
        extract_fields=extract_field_info, ...)
```

- **(a)** Con `extract_fields` presente, GB **llama igualmente a `classify_intent`** — no lo omite.
  Es más, le pasa los campos para que el clasificador extraiga.
- **(b)** Si el resultado trae `transition` válida con confidence alta, GB **transiciona directo**
  (`3541-3543 execute_transition`) **saltándose la extracción LLM**. No hay LLM obligatorio.
- **(c)** La lógica vive en `websocket_server.py:3454-3583`.

El acuerdo *"extract_fields presente → clasificador no puede, LLM obligatorio"* **es falso en este
código**. El único bypass real del router es: **flex components** y **global nodes activos**
(`3432-3450`, razones `flex_zone_active` / `global_node_active`), no `extract_fields`. Dentro de flex
la extracción sí la hace el LLM (`state_machine_engine.py:890-940`).

---

## P4 — `transition=None` CON CONFIDENCE ALTA — ✅ VERIFICADO

**Evidencia:** `src/server/websocket_server.py:3541`, `3567-3582`

Con `intent` no nulo, `confidence ≥ threshold` y `transition=None`: no entra la rama de reset (P1),
así que el resultado se conserva. Luego:

- `if router_result.transition:` (3541) → **falso**, no transiciona.
- `if router_result.extracted and not router_result.transition:` (3567) → si hubo extracción **y** el
  estado tiene **exactamente una** transición de salida (`len == 1`), ejecuta esa única salida
  (auto-transición, `3574-3575`).
- Si no hay `extracted` o hay >1 salida: no pasa nada, cae al LLM en el estado actual.

Esto es precisamente lo que ocurre cuando el intent del router no matchea ninguna clave de
`transitions` (el parser anula `transition` en `intent_router.py:402-413`). **Seguro para lite**:
alta confianza + `transition=None` no rompe nada; a lo sumo dispara una auto-transición si coincide
extracción + salida única.

---

## P5 — INSTANCIACIÓN DEL ADAPTER — ✅ VERIFICADO / ⚠️ (d) REFUTADO

- **(a) Dónde:** `src/main.py:324` dentro de `create_processors`, gated por
  `config["router"]["enabled"]` (`315`).
- **(b) Alcance:** **UNA instancia global por proceso.** Se crea una vez en `create_processors`
  (retorno `main.py:364`, invocado en `444`), se inyecta una sola vez a
  `GoldenBridgeServer(intent_router=...)` (`main.py:588`) y se guarda como `self.intent_router`
  (`websocket_server.py:765`). **Compartida por todas las sesiones/campañas.** No hay instancia por
  campaña ni por llamada.
- **(c) Parámetros hoy** (`main.py:324-331`): `api_key` (`GOTENKS_API_KEY`), `base_url`
  (`llm.gotenks_url`), `model`, `temperature`, `max_tokens`, `timeout_secs`. **No** se le pasa
  `bundle_dir` ni `threshold` — el threshold se aplica por llamada en el sitio de consumo (P2), no en
  el adapter.
- **(d) Acceso al `flow` del YAML en bootstrap:** ❌ **NO.** En `create_processors` todavía no hay
  campaña cargada; el `flow` solo existe por-sesión vía `session.campaign.state_machine` en el
  momento de `classify_intent`. **Inyectar un mapa estado→arquetipo en construcción del adapter no es
  posible con el wiring actual** — habría que pasarlo por-llamada (como los demás args de
  `classify_intent`) o reconstruir el adapter por campaña.
- **(e) Reload en caliente:** ❌ No hay. El `IntentRouter` se construye solo al arrancar el proceso;
  no se encontró endpoint de reload ni recreación. Los YAML de campaña sí se recargan por-sesión con
  `loader.load`, pero el adapter singleton solo cambia reiniciando el proceso.

---

## P6 — SEMÁNTICA DE `extracted` — ✅ VERIFICADO (parcial en validación)

**Evidencia:** `src/server/websocket_server.py:3524-3538` + `state_machine_engine.py:1434-1475`

- **(a) Copia a `session.variables`:** **MERGE por clave**, no reemplazo:

```python
res = sm.handle_extract_data(router_result.extracted)
for k, v in router_result.extracted.items():
    if v is not None:
        session.variables[str(k)] = str(v)   # coerción a str, last-write-wins
```

  `handle_extract_data` guarda en `session_state.extracted_data[key] = value` (last-write-wins, con
  warning si sobrescribe; `1448-1461`).
- **(b) Validación de nombres/tipos:** ❌ **No valida.** `handle_extract_data` acepta cualquier
  `key`/`value` (solo descarta `None`); no compara contra los `fields` del YAML ni verifica tipos.
  Los nombres solo están acotados *implícitamente* porque el prompt pidió esos campos, pero la
  respuesta no se enforce.
- **(c) Cuándo corre:** solo en el **camino del router** (dentro del bloque `3446-3589`), disparado
  por `if router_result.extracted:` — independiente de que haya transición. El camino LLM tiene su
  propia extracción (vía tool `_extract_data` → mismo `handle_extract_data`).

---

## P7 — VALIDATE DE YAML (interruptor `cortex_runtime`) — ✅ VERIFICADO (favorable)

- **(a) Rechazo de claves root desconocidas:** ❌ No rechaza. `validate_campaign`
  (`campaign_validator.py:40-68`) solo inspecciona secciones conocidas (`flow`, `flow_config`,
  `extraction`, etc.); **no hay whitelist de claves root**. Una clave root nueva `cortex_runtime` se
  **ignora** (ni error ni warning). El endpoint `POST /campaigns/{name}/validate`
  (`api/campaigns.py:287-314`) solo reporta lo que devuelve `validate_campaign`.
- **(b) Materialización:** ✅ Se conserva tal cual. `GET /campaigns/{name}`
  (`api/campaigns.py:169-183`) devuelve el YAML crudo (`yaml.safe_load`). En escritura,
  `CampaignPayload` tiene `class Config: extra = "allow"` (`api/campaigns.py:86-87`) y
  `_build_campaign_dict` hace `model_dump(exclude_none=True)` (`121-124`), así que las claves extra
  sobreviven y `yaml.dump` (`214-221`) las persiste.
- **(c) Schema:** No hay jsonschema/pydantic estricto para el YAML de campaña. El loader
  (`campaign_loader.py`) es dict-based sin `extra="forbid"`. El único modelo Pydantic es
  `CampaignPayload` de la API (`api/campaigns.py:72-87`), y es **permisivo** (`extra="allow"`).

**Conclusión:** agregar `cortex_runtime.intent_backend: lite` al root es seguro — pasa validación y se
conserva en disco.

---

## P8 — FIRMA REAL DE LA LLAMADA — ✅ VERIFICADO

**Evidencia:** `src/server/websocket_server.py:3478-3488`

```python
router_result = await self.intent_router.classify_intent(
    transcript=transcript,
    current_state=current.name,
    transitions=current.transitions,
    state_objective=current.objetivo or "",
    agent_last_message=self._get_last_agent_message(session),
    system_prompt_modifier=current.system_prompt_modifier or "",
    extract_fields=extract_field_info,
    intent_descriptions=current.intent_descriptions,
    globals=eligible_globals or None,
)
```

- **No son 13 params: son 9** (todos por keyword). La firma real está en `intent_router.py:129-140`:
  `transcript, current_state, transitions, state_objective, agent_last_message,
  system_prompt_modifier, extract_fields, intent_descriptions, globals`.
- El parámetro **`globals` NO es el dict de variables de campaña** — es la lista de nodos globales
  elegibles `[(name, trigger_when), ...]` construida en `3472-3475` desde
  `sm._active_global_nodes()`, usada como tier secundario.
- **`transcript`:** es el **texto consolidado del turno**, no el último fragmento STT ni un acumulado
  entre turnos. Viene de `_process_transcript(transcript=...)` (`3301-3308`), que a su vez recibe el
  resultado de `stt_processor.send_finalize(...)` (`3096`) — la transcripción **finalizada de la
  utterance del turno actual** (con fallback per-utterance en `3109` si Finalize vuelve vacío). Ya
  pasó por la ventana de gracia post-TTS (`3316-3327`).

---

## Tabla resumen

| Pregunta | Veredicto |
|---|---|
| P1 — Fallback por confidence < threshold | ✅ VERIFICADO (resetea a `RouterResult()` → LLM) |
| P2 — Qué threshold se usa | ✅ VERIFICADO (`flow_config.intent_threshold` normalizado 0–1; default 0.7) |
| P3 — Gating de `extract_fields` | ❌ REFUTADO (llama al router igual; puede transicionar sin LLM) |
| P4 — `transition=None` con confidence alta | ✅ VERIFICADO (no transiciona; auto-transición solo si extracted + salida única) |
| P5a-c,e — Instanciación / singleton / params / reload | ✅ VERIFICADO (1 global, sin bundle_dir/threshold, sin reload) |
| P5d — `flow` disponible en bootstrap | ❌ REFUTADO (no hay flow en construcción del adapter) |
| P6 — Semántica de `extracted` | ✅ VERIFICADO (merge+str, sin validación nombres/tipos, solo camino router) |
| P7 — Validate ignora claves root desconocidas | ✅ VERIFICADO (favorable: ignora y conserva) |
| P8 — Firma real | ✅ VERIFICADO (9 params keyword; transcript = turno finalizado) |

---

## Riesgos para encender la estrategia "lite"

1. **P3 es el riesgo mayor.** El acuerdo asume que en estados con `extract_fields` el LLM es
   obligatorio, pero GB **transiciona directo con el router** si `confidence ≥ threshold` y hay
   `transition` válida (`3541`). Si lite devuelve alta confianza + transición en un estado de
   extracción, **GB se salta la extracción del LLM**. Lite debe garantizar que también extrae bien, o
   devolver `transition=None`/confidence baja en esos estados para forzar el fallback.

2. **Auto-transición silenciosa (P4).** `extracted` presente + `transition=None` + estado con **una
   sola salida** ⇒ GB avanza solo (`3567-3575`). Un lite que extraiga "de más" en estados de salida
   única puede provocar avances no deseados. Nota de protección: confidence 0.0 SÍ está protegido
   porque el reset por threshold (P1, `3516`) vacía `extracted` antes de llegar a este bloque. El
   riesgo real es **confidence ≥ threshold + extracted + transition=None + salida única**.

3. **Sin validación de `extracted` (P6b).** Si lite emite nombres de campo nuevos o tipos raros, GB
   los guarda igual (last-write-wins) y los inyecta a `session.variables` como string. Riesgo de
   contaminar `{{var}}` de plantillas. Convendría un whitelist contra `extraction_config.fields`.

4. **Mapa estado→arquetipo (P5d).** Cortex quiere inyectar el mapa desde el `flow`, pero el adapter
   es **singleton sin acceso al flow en bootstrap** y **sin reload**. Opciones: (a) pasar el mapa
   por-llamada como nuevo arg de `classify_intent` (requiere cambiar firma en `intent_router.py:129`
   y el call site `3478`), o (b) reconstruir el adapter por campaña (hoy no existe ese ciclo de
   vida). No se puede resolver solo del lado Cortex.

5. **Precedencia de threshold (P2).** Si una campaña define `intent_threshold: 70` en root pero
   también un bloque `flow_config` sin `intent_threshold`, el efectivo será `0.7` (default de
   `parse_flow_config`), no el root. Auditar los YAML de piloto para que el threshold esté en
   `flow_config`.

6. **Interacción con timeout.** `classify_intent` ya devuelve `RouterResult()` vacío en timeout
   (`intent_router.py:203-214`) — mismo camino seguro que lite ambiguo. Bajo concurrencia (P99 8.5s
   documentado) lite competirá por el mismo backend Gotenks/Qwen; si lite es más lento, más turnos
   caerán al LLM por timeout.

---

## Tests existentes que cubran P1–P4

**NO ENCONTRADO** cobertura del camino de consumo del WS server. `test/test_global_node.py:23`
importa `IntentRouter`/`RouterResult` pero solo ejercita `sm.execute_transition(...)` directamente
(mecánica de stack/global), **no** el branch de threshold ni el reset a `RouterResult()` vacío de
`websocket_server.py:3490-3516`. Los tests de threshold existentes (`test_strict_enforcement.py`,
`test_flex_mode.py:45`, `test_terminal_on_exit.py:50`) solo fijan `intent_threshold` en config; no
validan la comparación de P1/P2 ni P3/P4. **El comportamiento crítico para lite no tiene test — se
recomienda añadirlo antes del piloto.**
