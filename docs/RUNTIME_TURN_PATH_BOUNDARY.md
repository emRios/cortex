# Runtime Turn Path Boundary

## Estado

Spec recomendado para evitar desviaciones entre el contrato de runtime y el path
conversacional por turno.

## Proposito

Este documento define un boundary explicito entre:

- el plano de release y activacion;
- el plano de carga y recarga de runtime;
- el plano de resolucion por turno en una llamada activa.

La meta es evitar que datos o decisiones introducidas por el coordinador de
release terminen consultandose en cada turno, agregando latencia o rompiendo la
consistencia del snapshot conversacional.

## Problema que este spec previene

El proyecto ya introdujo entidades correctas para release:

- `runtime_version`
- `campaign_state_resolution_policy`
- `campaign_intent_mapping`
- `campaign_activation_registry`
- `campaign_activation_history`

El riesgo aparece cuando esas entidades se usan directamente en el turno
conversacional, por ejemplo:

- query a DB para resolver `(campaign_id, state, router_intent) -> engine_intent`
- query a DB para leer `ready_for_traffic`
- query a DB para leer `decision_rules_version`
- persistencia de policies que luego no gobiernan el turno real
- bootstrap parcial que carga reglas pero no carga el contrato runtime
- reload parcial que recarga reglas pero deja mappings y policies fuera del
  ciclo de refresh

Eso produce un runtime hibrido:

- reglas en memoria;
- route resolution en DB por turno.

Y tambien puede producir una falsa sensacion de integracion completa:

- hay tablas y validaciones en DB;
- pero el turno real no ejecuta la policy completa que esas tablas declaran.

Ese diseno queda fuera del contrato objetivo.

## Decision

El path por turno no debe depender de lecturas de DB introducidas por el
coordinador de release.

La resolucion por turno debe operar sobre un snapshot en memoria ya cargado y
estable.

## Regla principal

Todo dato necesario para resolver un turno debe venir de una de estas dos
fuentes:

1. snapshot runtime ya cargado en memoria;
2. contexto de sesion ya fijado al inicio de la llamada.

No debe resolverse contra DB en caliente durante cada turno.

## Boundary por plano

### 1. Plano de release

Responsable:

- `release_coordinator`
- `cortex_runtime`

Responsabilidades validas:

- preparar artifacts;
- validar YAML, policies, mappings y reglas;
- activar `runtime_version`;
- actualizar `campaign_activation_registry`;
- hacer rollback;
- marcar `ready_for_traffic`;
- publicar nuevas versiones del catalogo del Router.

Frecuencia:

- solo en publish, rollback, reload o recovery.

No pertenece a este plano:

- resolver intents de una llamada en curso;
- decidir rutas por estado en cada turno.

### 2. Plano de carga y recarga

Responsable:

- bootstrap del adapter;
- loader de runtime;
- mecanismo de reload.

Responsabilidades validas:

- leer runtime activo desde DB;
- leer policies;
- leer mappings;
- leer version de reglas;
- leer `ready_for_traffic`;
- construir snapshot en memoria;
- hacer swap atomico del snapshot.

Responsabilidades obligatorias:

- el bootstrap debe cargar tanto reglas como contrato runtime;
- el reload debe refrescar tanto reglas como contrato runtime;
- no se permite un loader que solo cargue `KnowledgeStore` y deje policies o
  mappings para resolverse en vivo por turno.

Frecuencia:

- al iniciar proceso;
- al activar un nuevo runtime;
- en reload explicito;
- opcionalmente al abrir una nueva sesion, si el costo ya fue absorbido fuera del
  turno.

### 3. Plano por turno

Responsable:

- `IntentClassifierAdapter.classify_intent()` (caller canónico desde
  GoldenBridge desde 2026-05-07; ver `CORTEX_ACUERDOS.md` §3)
- `DecisionEngineAdapter.resolve()` (invocado por el IntentClassifierAdapter)
- `DecisionEngine.resolve()`

Responsabilidades validas:

- leer el snapshot en memoria;
- leer el contexto pineado de sesion;
- traducir `router_intent -> engine_intent` sin DB;
- aplicar la policy del estado;
- ejecutar reglas ya cargadas en memoria;
- devolver `AdapterResult`.

Responsabilidades que no cumplen este boundary:

- usar solo el mapping y omitir la ejecucion real de `resolution_mode`;
- tratar una falta de mapping como sustituto universal de todos los modos del
  estado;
- descubrir en caliente si la llamada puede o no usar el runtime activo.

Frecuencia:

- una vez por turno.

Restriccion:

- este plano no debe hacer queries a tablas de runtime o release.

## Invariantes obligatorios

### Invariante 1

Una llamada activa debe quedar pineada a un runtime estable.

Eso significa que durante una sesion no puede mezclarse:

- YAML de una version;
- mappings de otra version;
- `decision_rules_version` de otra version distinta.

### Invariante 2

`ready_for_traffic` es un gate de activacion, no una consulta por turno.

Debe evaluarse antes de que una sesion empiece a usar un runtime, no cada vez que
el cliente habla.

### Invariante 3

`decision_rules_version` debe formar parte del snapshot cargado o del contexto
pineado de sesion.

No debe descubrirse en DB por cada turno.

### Invariante 4

La traduccion `(campaign_id, state, router_intent) -> engine_intent` debe vivir
en memoria durante el turno.

### Invariante 5

La policy por estado (`router_mapping`, `llm_extractor`, `llm_decision`,
`terminal`, `disabled`) debe resolverse sin DB en el path de turno.

### Invariante 6

El bootstrap del adapter debe cargar el contrato runtime completo, no solo las
reglas del engine.

### Invariante 7

El reload del adapter debe refrescar el contrato runtime completo, no solo las
reglas del engine.

### Invariante 8

Una policy persistida en DB debe tener efecto observable en el comportamiento del
turno.

No es valido:

- validar `campaign_state_resolution_policy` en publish;
- persistirla en DB;
- y luego ignorarla en `resolve()`.

## Estructuras en memoria requeridas

El snapshot runtime debe exponer al menos:

```python
mode_by_state: dict[str, str]
mapping_by_state: dict[tuple[str, str], str]
terminal_states: set[str]
decision_rules_version: int
runtime_version_id: int
ready_for_traffic: bool
```

Y debe representar una unidad coherente:

```python
RuntimeSnapshot(
    runtime_version_id=...,
    decision_rules_version=...,
    ready_for_traffic=...,
    mode_by_state=...,
    mapping_by_state=...,
)
```

Si hay multiples campanas cargadas simultaneamente:

```python
runtime_by_campaign: dict[str, RuntimeSnapshot]
```

Y si la sesion queda pineada explicitamente:

```python
session_runtime_ref: {
    "campaign_id": str,
    "runtime_version_id": int,
    "decision_rules_version": int,
}
```

## Operaciones prohibidas en el turno

Quedan explicitamente prohibidas dentro de `resolve()` o su path inmediato:

- query a `campaign_activation_registry`;
- query a `runtime_version`;
- query a `campaign_state_resolution_policy`;
- query a `campaign_intent_mapping`;
- query para leer `ready_for_traffic`;
- query para descubrir `decision_rules_version`;
- query para decidir si un estado es `router_mapping`, `llm_extractor`,
  `llm_decision` o `terminal`.

Tambien queda prohibido cualquier equivalente indirecto:

- resolver route via repository por turno;
- reconstruir snapshot runtime por turno;
- recalcular mappings por turno;
- descubrir `resolution_mode` por ausencia o presencia de mapping;
- depender de que `reload()` actualice solo reglas mientras mappings/policies se
  leen por DB en caliente.

## Costos aceptables por turno

Son aceptables:

- lookup en diccionario Python;
- acceso a `KnowledgeStore` ya cargado;
- validacion de timeout;
- `run_in_executor` solo para el engine sync, mientras siga siendo sync.

No es aceptable agregar un segundo hop al thread pool para leer route resolution
desde DB si eso pudo resolverse en carga o reload.

Tampoco es aceptable agregar costo por turno para suplir una carencia del
bootstrap o del reload.

## Politica de sesion

### Opcion recomendada

Pinear la sesion a un `runtime_version_id` cuando la llamada inicia.

Consecuencia:

- todos los turnos de esa llamada usan el mismo snapshot;
- un publish nuevo afecta llamadas nuevas, no llamadas en curso.

### Opcion minima aceptable

Si no se pinea explicitamente la sesion, al menos el proceso debe usar un
snapshot runtime en memoria que no cambie durante el turno, y el cambio de
runtime debe ocurrir solo por swap atomico entre llamadas o puntos controlados.

### Opcion no aceptable

Resolver el runtime activo desde DB en cada turno de una llamada activa.

## Modos por estado

El adapter debe soportar el modo del estado sin consultar DB:

```python
mode = mode_by_state[state]

if mode == "router_mapping":
    engine_intent = mapping_by_state[(state, router_intent)]
    return engine.resolve(...)

if mode == "llm_extractor":
    return AdapterResult(resolved=False, fallback_reason="llm_extractor_required")

if mode == "llm_decision":
    return AdapterResult(resolved=False, fallback_reason="llm_decision_required")

if mode == "terminal":
    return AdapterResult(resolved=False, fallback_reason="terminal_state")

if mode == "disabled":
    return AdapterResult(resolved=False, fallback_reason="state_disabled")
```

La decision de modo debe estar resuelta en memoria, no en SQL.

Y debe ser efectiva de verdad en el runtime:

- `router_mapping` usa `mapping_by_state`;
- `llm_extractor` devuelve razon explicita de extractor requerido;
- `llm_decision` devuelve razon explicita de decision LLM requerida;
- `terminal` devuelve razon explicita de estado terminal;
- `disabled` devuelve razon explicita de estado deshabilitado.

No es valido reducir todos los modos a:

- hay mapping -> continuar;
- no hay mapping -> `runtime_mapping_not_found`.

## Bootstrap y reload

### Bootstrap valido

El bootstrap canonico del adapter debe:

1. cargar reglas a memoria;
2. cargar runtime activo a memoria;
3. cargar `mode_by_state`;
4. cargar `mapping_by_state`;
5. fijar `decision_rules_version`;
6. fijar `ready_for_traffic`;
7. construir un snapshot unico y coherente.

### Reload valido

El reload canonico del adapter debe refrescar la misma unidad completa:

1. reglas;
2. runtime activo;
3. policies;
4. mappings;
5. metadata de version;
6. gate de trafico.

### Bootstrap o reload no validos

No cumplen este spec:

- bootstrap que solo carga `KnowledgeStore`;
- reload que solo recarga reglas;
- bootstrap o reload que dejan `runtime_version`, `decision_rules_version`,
  `ready_for_traffic` o `resolution_mode` para resolverse por DB en el turno.

## Riesgos que este spec busca bloquear

### Riesgo 1: latencia incremental por turno

Cada query agregada al turno multiplica:

- latencia base;
- uso de pool;
- sensibilidad a lock o backlog de DB.

### Riesgo 2: inconsistencia de snapshot

Una llamada puede arrancar con YAML viejo y luego usar mappings o reglas nuevas
si el runtime se consulta en vivo por turno.

### Riesgo 3: acoplamiento indebido

El coordinador de release termina influyendo en el path conversacional caliente,
cuando su responsabilidad debia cerrarse en activacion/reload.

### Riesgo 4: drift operativo

Un cambio aparentemente inocente en tablas de runtime puede degradar todas las
llamadas si el turno depende de DB.

### Riesgo 5: policy fantasma

El sistema parece soportar `llm_extractor`, `llm_decision`, `terminal` o
`disabled`, pero el adapter en realidad solo implementa `router_mapping`.

### Riesgo 6: lifecycle inconsistente

Si bootstrap y reload no cargan el mismo contrato completo, el comportamiento del
turno depende de atajos accidentales y no de un snapshot formal.

## Regla de revision para cambios futuros

Todo cambio que toque estas piezas:

- `release_coordinator`
- `cortex_runtime`
- `DecisionEngineAdapter`
- runtime snapshot loader

debe responder explicitamente estas preguntas:

1. `Este dato nuevo se usa en publish/reload o termino entrando al turno?`
2. `Puede quedar precargado en memoria?`
3. `Puede quedar pineado en sesion?`
4. `Introduce una query nueva por turno?`
5. `Introduce un hop nuevo al thread pool por turno?`
6. `Puede mezclar versiones distintas dentro de una llamada activa?`
7. `El bootstrap y el reload cargan este dato o lo dejan para consulta viva?`
8. `La policy persistida cambia el comportamiento real del turno o solo existe en DB?`

Si alguna respuesta critica es "si", el cambio no cumple este boundary.

## Criterio de cumplimiento

La implementacion cumple este spec solo si:

- el turno no consulta tablas de runtime o release;
- el adapter resuelve policy y mapping desde memoria;
- `decision_rules_version` llega desde snapshot o sesion pineada;
- `ready_for_traffic` no se consulta en cada turno;
- bootstrap y reload cargan el contrato runtime completo;
- `campaign_state_resolution_policy` tiene efecto real en `resolve()`;
- una llamada activa no mezcla snapshots de distintas versiones.

## Relacion con otros documentos

Este spec complementa:

- `docs/FINAL_RUNTIME_DB_CONTRACT_PROPOSAL.md`
- `docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md`
- `docs/CORTEX_FLUJO_COMPLETO.md`

Regla de precedencia:

- si `CORTEX_FLUJO_COMPLETO.md` documenta queries por turno a tablas de runtime,
  este documento prevalece como boundary operativo;
- si un flujo futuro necesita DB por turno, debe justificarse como excepcion
  formal y no como detalle incidental de implementacion.
