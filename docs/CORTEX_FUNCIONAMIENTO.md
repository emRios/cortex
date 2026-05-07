# Cortex — Funcionamiento operativo

> **Alcance y fase actual** — IMPORTANTE
>
> Este documento describe el sistema Cortex **completo** (Fases 1+2+3 según `CORTEX_ACUERDOS.md` sec. 11). La implementación actual está en **Fase 1 (solo Intent Router con `IntentClassifierAdapter`)**.
>
> Las secciones que describen Decision Engine integrado en el turno, `cortex_runtime` activo, `release_coordinator` orquestando publicaciones y el flujo end-to-end con los seis módulos coordinados representan el **estado objetivo (Fase 2+)**, NO el estado actual del código.
>
> En caso de conflicto entre este documento y `CORTEX_ACUERDOS.md`, **prevalece Acuerdos** (sec. 18).

---

## 1. Qué es Cortex

Cortex es la capa de inteligencia que GoldenBridge consume para tomar decisiones en llamadas de contact center de voz. GoldenBridge maneja el audio (STT, TTS, WebSocket). Cortex le dice qué hacer con lo que el cliente dijo.

El sistema tiene 6 módulos organizados en tres planos funcionales que operan en momentos distintos y nunca se mezclan.

---

## 2. Los tres planos

### Plano de publicación (release time)

Se ejecuta cuando alguien edita una campaña en Lasik y la publica. No hay llamadas activas involucradas. El `release_coordinator` orquesta la publicación entre Lasik, GoldenBridge y Cortex. `cortex_runtime` valida y activa la versión nueva de la campaña. El resultado se persiste en PostgreSQL.

Módulos involucrados: `release_coordinator`, `cortex_runtime`, `cortex_api`.

### Plano de carga (boot/reload time)

Se ejecuta al arrancar el servidor o al activar una nueva versión de campaña. `cortex_runtime` lee las tablas de PostgreSQL y construye un snapshot en memoria (un diccionario de Python). El Decision Engine hace lo mismo con sus reglas via KnowledgeStore. Después de este momento, PostgreSQL no participa en el turno conversacional.

Módulos involucrados: `cortex_runtime`, `decision_engine` (KnowledgeStore).

### Plano de turno (call time)

Se ejecuta durante cada turno de cada llamada activa, muchas veces por segundo. Todo opera sobre los snapshots en memoria. El Intent Router clasifica texto en 65ms. El adapter consulta el snapshot para traducir intents. El Decision Engine evalúa reglas en <1ms. **Cero queries a PostgreSQL.**

Módulos involucrados: `intent_router`, `decision_engine`, y el adapter que los orquesta.

La única escritura a base de datos durante una llamada es el `decision_log` para auditoría de compliance, que es un INSERT asíncrono que no bloquea la respuesta al cliente.

---

## 3. Los seis módulos

### `intent_router` (358 líneas)

Clasificador de intents. Recibe texto crudo del STT y retorna un intent con confianza. Stack: TF-IDF word (1,2) + char (3,5) + BGE-M3 ONNX 1024 dimensiones → LogisticRegression → abstención (threshold=0.40, margin=0.20). En Fase 1 produce 7 intents (`ya_pague`, `promesa_pago`, `no_puedo_pagar`, `solicita_descuento`, `quiere_hablar_supervisor`, `saludo`, `unknown`); el objetivo de Acuerdos sec. 15 es 30 intents consolidados. Opera 100% en memoria. No conoce PostgreSQL, no conoce el Decision Engine, no conoce `cortex_runtime`. Su modelo (`logreg.joblib`, `tfidf.joblib`) se carga del disco al arrancar y el modelo ONNX de BGE-M3 se carga de `/opt/models/bge-m3-onnx/`. A partir de ese momento, cada predicción es cómputo puro de CPU sobre datos en RAM.

`IntentClassifierAdapter` — el adapter que GoldenBridge instancia — ejecuta tres validaciones de integridad durante el bootstrap (Plano de carga, `__init__`) antes de marcarse como listo: **(1) versión del bundle**: verifica que `metadata.json` declara una versión soportada (`SUPPORTED_BUNDLE_VERSIONS`); si no, levanta `UnsupportedBundleVersionError`. **(2) coherencia de clases**: verifica que `metadata["classes"]` coincide exactamente con `clf.classes_` del LogReg cargado; si difieren, levanta `BundleIntegrityError` con los conteos y la diferencia simétrica. **(3) compatibilidad de dimensión de embedding**: ejecuta una sonda ONNX con texto dummy y compara la dimensión producida contra la esperada por el LogReg; si difieren, levanta `EmbedderDimensionMismatchError` con dims, paths y acción correctiva. Las tres excepciones heredan de `AdapterBootstrapError`. Si cualquier validación falla, la excepción se propaga al arranque — GoldenBridge no inicia con un bundle incompatible. Estas validaciones se ejecutan exactamente una vez en bootstrap; durante el turno (Plano 3), cero validaciones adicionales.

#### Configuración por ambiente

Las rutas del adapter se resuelven con la siguiente precedencia (de mayor a menor):

| Parámetro | Fuente 1 (mayor precedencia) | Fuente 2 | Fuente 3 (fallback) |
|-----------|------------------------------|----------|---------------------|
| `bundle_dir` | Parámetro explícito en constructor | `CORTEX_BUNDLE_DIR` (variable de entorno) | Error `MissingBundleConfigurationError` |
| `onnx_dir` | Parámetro explícito en constructor | `CORTEX_ONNX_DIR` (variable de entorno) | `/opt/models/bge-m3-onnx` |

`CORTEX_BUNDLE_DIR` es obligatoria si no se pasa `bundle_dir` explícito. Un string vacío se trata como no definida. `CORTEX_ONNX_DIR` es opcional; si no está definida, se usa el fallback retrocompatible.

**Ejemplo Docker (docker-compose o Dockerfile)**:
```yaml
environment:
  - CORTEX_BUNDLE_DIR=/srv/bundles/intent_v1
  - CORTEX_ONNX_DIR=/opt/models/bge-m3-onnx  # opcional si coincide con el fallback
```

**Ejemplo systemd**:
```ini
[Service]
Environment=CORTEX_BUNDLE_DIR=/srv/bundles/intent_v1
Environment=CORTEX_ONNX_DIR=/opt/models/bge-m3-onnx
```

Con las variables de entorno definidas, el adapter puede instanciarse sin parámetros: `IntentClassifierAdapter()`. Los callers que ya pasan `bundle_dir` explícito no necesitan cambiar su código.

### `decision_engine` (1,297 líneas)

Motor de reglas de negocio. Recibe un `engine_intent` (operativo) más el contexto del cliente (`dias_mora`, `saldo`, `promesas_rotas`) y evalúa reglas cargadas en el KnowledgeStore. Retorna acción, `strategy_prompt`, variables calculadas, eventos y escalación. Opera sobre un snapshot en memoria que cargó las reglas de `decision_rules` al arrancar. No conoce al Intent Router, no conoce `cortex_runtime`, no conoce los mappings. Solo sabe evaluar reglas.

### `cortex_runtime` (1,330 líneas)

Servicio de runtime de campañas. Maneja el ciclo de vida de versiones: `prepare` (validar YAML, extraer policies, extraer mappings, validar cruzado contra `decision_rules`), `activate` (swap atómico de versión), `rollback` (restaurar versión anterior), `set_traffic` (habilitar/deshabilitar tráfico). Al activar, carga las tablas de runtime a un snapshot en memoria que el adapter de turno usa. Es el puente entre el plano de publicación y el plano de turno.

### `release_coordinator` (967 líneas)

Orquestador de publicaciones. Coordina el flujo Lasik → GoldenBridge → Cortex Runtime con checkpoints, recovery de intentos incompletos, cancelación con cleanup, y rollback post-activación. Garantiza que un publish sea integral (ambos sistemas OK) o falle sin dejar estado inconsistente.

### `cortex_api` (110 líneas)

Aplicación FastAPI que expone `cortex_runtime` y `release_coordinator` como endpoints REST. Incluye health check. Es la puerta de entrada HTTP para operaciones de publicación.

### `rag` (stub vacío)

Retrieval Augmented Generation. Futuro. Se activará cuando 8-15% de turnos no matcheen reglas del engine y necesiten conocimiento documental.

---

## 4. Base de datos — Tablas por dominio

La base de datos tiene dos schemas (`001_initial.sql` y `002_runtime_release.sql`) con un total de 11 tablas distribuidas en tres dominios. Cada tabla pertenece a un solo dominio. Los dominios se conectan entre sí a través de strings compartidos (`campaign_id`, `state`, `intent`) que la validación cruzada verifica antes de activar una campaña.

### Dominio 1 — Lógica de negocio (Decision Engine) — 6 tablas

Estas tablas se crean y modifican manualmente mediante SQL directo o seeds. Sus datos representan la lógica de negocio: qué hacer cuando un cliente con ciertas características dice cierta cosa. Se crean ANTES de publicar una campaña. El Decision Engine las carga a su KnowledgeStore al arrancar y opera sobre ese snapshot durante las llamadas.

Módulos que las usan: `decision_engine` (lee al arrancar, escribe `decision_log` durante llamadas). `cortex_runtime` las lee durante la validación pre-activación para verificar que los mappings tengan reglas correspondientes.

| Tabla | Propósito |
|---|---|
| `campaigns` | Registro maestro. Una fila por campaña. Punto de integridad referencial. |
| `decision_rules` | Reglas de negocio. La tabla más crítica del sistema. |
| `decision_log` | Auditoría de cada decisión. Única tabla escrita durante llamadas. |
| `response_templates` | Variantes de respuesta para Fast Path (TTS sin LLM). |
| `objection_handlers` | Estrategias reutilizables para objeciones comunes. |
| `product_config` | Configuración financiera por producto: tasas, plazos, descuentos. |

**Nota sobre intents en `decision_rules`**: los intents almacenados aquí son **engine_intents** (operativos): `acepta_pagar`, `tiene_dificultad`, `ofrece_quita`. NO son los `router_intents` que el Intent Router produce. La traducción la hace el mapping del Dominio 2.

### Dominio 2 — Traducción y resolución (Runtime) — 4 tablas

Estas tablas se crean y modifican exclusivamente por `cortex_runtime` durante el flujo de publicación. **Nunca se editan manualmente.** Sus datos representan cómo llegar desde lo que el cliente dijo hasta la regla correcta del engine, versionado y validado. Se cargan a un snapshot en memoria que el adapter de turno consulta.

Módulos que las usan: `cortex_runtime` (escribe durante publicación, lee al cargar snapshot). Ni el Intent Router ni el Decision Engine las consultan directamente — operan sobre el snapshot en memoria.

| Tabla | Propósito |
|---|---|
| `runtime_version` | Unidad atómica de deployment. YAML + sha256 + status (draft/validated/active/retired). |
| `campaign_state_resolution_policy` | Mecanismo de resolución por estado: `router_mapping`, `llm_extractor`, `llm_decision`, `terminal`, `disabled`. |
| `campaign_intent_mapping` | Traducción `(state, router_intent) → engine_intent` contextualizada por estado. |
| `campaign_activation_registry` | Una fila por campaña indicando la versión activa. Se actualiza atómicamente. |

El **sha256** del `runtime_version` es un checksum de integridad que garantiza que el YAML que Cortex validó es exactamente el mismo que GoldenBridge materializó. Si difiere, el sha256 detecta la divergencia durante el `prepare`.

El mismo `solicita_descuento` del Router puede significar cosas distintas según el estado: en `ESCUCHA_CLIENTE` se traduce a `ofrece_quita` (primera negociación), en `NEGOCIACION_ESPECIAL` se traduce a `contraoferta` (segunda ronda). El Intent Router no sabe en qué estado está la conversación — solo clasifica texto. La tabla hace la traducción contextual.

### Dominio 3 — Publicación (Release Coordinator) — 1 tabla

Esta tabla se crea y modifica exclusivamente por `release_coordinator` durante el flujo de publicación. **Nunca se edita manualmente.** Sus datos representan el estado de cada intento de publicación para trazabilidad y recovery.

Módulos que la usan: `release_coordinator` (escribe y lee). Ningún otro módulo la consulta.

| Tabla | Propósito |
|---|---|
| `publish_attempt` | Registra cada intento con checkpoints granulares. Permite recovery ante crash. |

Progresión de checkpoints:

```
Éxito:  requested → golden_ok → runtime_preparing → runtime_prepared
        → runtime_activating → runtime_activated → artifact_syncing
        → artifact_synced → done
        (status: in_progress → published)

Error:  → rolling_back → rolled_back
        (status: in_progress → failed)
```

### Mapa de acceso por módulo

| Tabla (dominio) | `decision_engine` | `intent_router` | `cortex_runtime` | `release_coordinator` |
|---|---|---|---|---|
| `campaigns` (D1) | lee | — | lee | — |
| `decision_rules` (D1) | lee (snapshot) | — | lee (validación) | — |
| `decision_log` (D1) | escribe | — | — | — |
| `response_templates` (D1) | lee (snapshot) | — | — | — |
| `objection_handlers` (D1) | lee (snapshot) | — | — | — |
| `product_config` (D1) | lee (snapshot) | — | — | — |
| `runtime_version` (D2) | — | — | escribe/lee | — |
| `campaign_state_resolution_policy` (D2) | — | — | escribe/lee | — |
| `campaign_intent_mapping` (D2) | — | — | escribe/lee | — |
| `campaign_activation_registry` (D2) | — | — | escribe/lee | — |
| `publish_attempt` (D3) | — | — | — | escribe/lee |

El Intent Router no aparece en ninguna columna de lectura/escritura. Opera 100% en memoria sin dependencia de PostgreSQL.

---

## 5. El patrón de snapshot

Tanto el Decision Engine como `cortex_runtime` usan el mismo patrón: cargar datos de PostgreSQL a memoria una vez, y operar sobre esa copia durante las llamadas.

### KnowledgeStore (Decision Engine)

Al arrancar, el Decision Engine ejecuta un SELECT de todas las reglas activas, templates, objeciones y configuraciones de producto. Los organiza en un diccionario con lookup O(1) por `(campaign_id, state)`. Cada `engine.resolve()` busca en ese diccionario.

```python
# Carga al arrancar (una vez):
rules = SELECT * FROM decision_rules WHERE enabled = TRUE
products = SELECT * FROM product_config WHERE active = TRUE

knowledge_store = {
    ("bam_mora30", "ESCUCHA_CLIENTE"): [regla1, regla2, regla3, regla4],
    ("bam_mora30", "NEGOCIACION_ESPECIAL"): [regla5, regla6],
}

# Durante una llamada (miles de veces):
rules = knowledge_store[("bam_mora30", "ESCUCHA_CLIENTE")]
# → retorna [regla1, regla2, regla3, regla4] en 0.0001ms
```

### Snapshot de runtime (`cortex_runtime`)

Al activar una versión, `cortex_runtime` lee las policies, mappings y activation registry. Los organiza en un diccionario que el adapter de turno consume.

```python
# Carga al activar (una vez):
policies = SELECT * FROM campaign_state_resolution_policy WHERE runtime_version_id = active
mappings = SELECT * FROM campaign_intent_mapping WHERE runtime_version_id = active

snapshot = {
    "bam_mora30": {
        "version": 1,
        "policies": {
            "ESCUCHA_CLIENTE": "router_mapping",
            "CONFIRMAR_MONTO": "llm_extractor",
            "DESPEDIDA": "terminal",
        },
        "mappings": {
            ("ESCUCHA_CLIENTE", "promesa_pago"): "acepta_pagar",
            ("ESCUCHA_CLIENTE", "no_puedo_pagar"): "tiene_dificultad",
            ("ESCUCHA_CLIENTE", "solicita_descuento"): "ofrece_quita",
        }
    }
}

# Durante una llamada (miles de veces):
policy = snapshot["bam_mora30"]["policies"]["ESCUCHA_CLIENTE"]
# → retorna "router_mapping" en 0.0001ms
```

### Por qué snapshot en vez de queries

Un lookup en un diccionario de Python tarda entre 0.0001ms y 0.001ms. Es una operación de CPU pura: calcula el hash de la key, busca en la tabla hash, retorna el valor. No hay red, no hay disco, no hay protocolo de comunicación.

Un SELECT a PostgreSQL, incluso con el dato en cache y un índice perfecto, tarda entre 0.5ms y 5ms. Involucra: serializar la query, enviarla por TCP, parsear, buscar el plan de ejecución, consultar el índice, leer la página de datos, serializar el resultado, enviarlo de vuelta y deserializarlo.

Con 20 llamadas simultáneas a ~5 predicciones por segundo, cada milisegundo cuenta. Además, con queries concurrentes, las conexiones compiten por el pool de asyncpg (típicamente 10-20 conexiones). El snapshot elimina esa contención: 50 threads pueden leer el mismo diccionario simultáneamente sin competencia. El GIL de Python protege las lecturas de diccionario de forma nativa.

| Operación | Snapshot | PostgreSQL |
|---|---|---|
| Policy lookup | 0.0001ms | 0.5-2ms + espera de pool |
| Mapping lookup | 0.0001ms | 0.5-2ms + espera de pool |
| Reglas lookup | 0.0001ms | 0.5-2ms + espera de pool |
| Total por turno | ~0ms | 1.5-6ms + contención |

### Cuándo se recarga el snapshot

El snapshot se recarga en dos situaciones: cuando el servidor arranca (lee las versiones activas de todas las campañas) y cuando se activa una nueva versión (`cortex_runtime` reemplaza el snapshot de esa campaña por el nuevo). Las llamadas en curso siguen con el snapshot anterior hasta que terminen. Las llamadas nuevas usan el snapshot nuevo.

---

## 6. Ciclo de vida operacional — Caso `bam_mora30`

Esta sección recorre el sistema cronológicamente, desde la base de datos vacía hasta llamadas en producción.

### 6.1 Día 0 — Setup inicial

La base de datos está vacía. Se ejecutan las migraciones para crear las tablas.

El DBA o el developer ejecuta `db/schema/001_initial.sql`, que crea las 6 tablas del Dominio D1 (`campaigns`, `decision_rules`, `decision_log`, `response_templates`, `objection_handlers`, `product_config`). Después ejecuta `db/schema/002_runtime_release.sql`, que crea las 5 tablas de los Dominios D2 y D3 (`runtime_version`, `campaign_state_resolution_policy`, `campaign_intent_mapping`, `campaign_activation_registry`, `publish_attempt`).

En paralelo, el Intent Router ya está entrenado y desplegado. Su modelo (`logreg.joblib`, `tfidf.joblib`) está en disco; el modelo ONNX en `/opt/models/bge-m3-onnx/`. El Intent Router no tiene relación con la base de datos: opera 100% en memoria.

**Estado del sistema**: todas las tablas vacías, Intent Router funcional, Decision Engine sin reglas, ninguna campaña activa, ninguna llamada posible.

### 6.2 Día 1 — Creación manual de la campaña (D1)

Antes de publicar una campaña, un developer/analista carga manualmente las reglas de negocio en el Dominio D1. **Esto se hace fuera del flujo de publicación.**

#### Registrar la campaña

```sql
-- Componente: manual | Dominio: D1 | Tabla: campaigns
INSERT INTO campaigns (campaign_id, name)
VALUES ('bam_mora30', 'BAM Mora 30 días');
```

#### Configurar productos financieros

```sql
-- Componente: manual | Dominio: D1 | Tabla: product_config
INSERT INTO product_config (product_id, product_name, mora_rate, escalation_days, max_discount_pct)
VALUES
  ('TC-CLASICA',  'Tarjeta Clásica',  4.50, 30, 15.0),
  ('TC-PLATINUM', 'Tarjeta Platinum', 2.80, 45, 25.0);
```

#### Crear reglas de negocio

Cada regla define una combinación `estado + intent + condiciones → acción`. El developer/analista las inserta en `decision_rules`.

```sql
-- Componente: manual (seed 003_bam_mora30.sql) | Dominio: D1 | Tabla: decision_rules

-- Regla 1: cliente con 3+ promesas rotas que promete pagar → escalar
INSERT INTO decision_rules (campaign_id, state, intent, conditions, action,
    strategy_prompt, escalation, priority, enabled)
VALUES ('bam_mora30', 'ESCUCHA_CLIENTE', 'acepta_pagar',
    '{"promesas_rotas": {"op": ">=", "value": 3}}',
    'ESCALAR_SUPERVISOR',
    'Menciona fechas 15-mar, 22-mar, 10-abr. Presenta escalación como ayuda.',
    '{"tipo": "supervisor", "prioridad": "alta"}',
    900, TRUE);

-- Regla 2: cliente que promete pagar por primera vez → confirmar fecha
INSERT INTO decision_rules (campaign_id, state, intent, conditions, action,
    strategy_prompt, priority, enabled)
VALUES ('bam_mora30', 'ESCUCHA_CLIENTE', 'acepta_pagar',
    '{"promesas_rotas": {"op": "<", "value": 3}}',
    'CONFIRMAR_FECHA',
    'Solicita fecha y hora específica. No aceptes "mañana" sin hora.',
    500, TRUE);

-- Regla 3: cliente que dice que no puede pagar → explorar dificultad
INSERT INTO decision_rules (campaign_id, state, intent, conditions, action,
    strategy_prompt, priority, enabled)
VALUES ('bam_mora30', 'ESCUCHA_CLIENTE', 'tiene_dificultad',
    '{}',
    'EXPLORAR_DIFICULTAD',
    'Pregunta con empatía cuál es la dificultad. Ofrece opciones de pago parcial.',
    500, TRUE);

-- Regla 4: cliente que pide descuento, mora temprana, segmento premium → ofrecer
INSERT INTO decision_rules (campaign_id, state, intent, conditions, action,
    strategy_prompt, variables, priority, enabled)
VALUES ('bam_mora30', 'ESCUCHA_CLIENTE', 'ofrece_quita',
    '{"dias_mora": {"op": "<=", "value": 15}, "segmento": {"op": "in", "value": ["A","B"]}}',
    'OFRECER_DESCUENTO',
    'Ofrece 50% descuento en intereses. Enfatiza buen historial.',
    '{"descuento_pct": 50, "total": "compute: saldo_capital + (interes_moratorio * 0.5)"}',
    800, TRUE);
```

Los intents en estas reglas son **engine_intents** (operativos): `acepta_pagar`, `tiene_dificultad`, `ofrece_quita`. La traducción desde los `router_intents` se definirá en el mapping del paso 6.3.

#### Crear objeciones reutilizables

```sql
-- Componente: manual | Dominio: D1 | Tabla: objection_handlers
INSERT INTO objection_handlers (objection_type, intent_detected, response_strategy, needs_llm)
VALUES
  ('ya_pague', 'ya_pague', 'Solicitar comprobante o referencia. No contradecir.', TRUE),
  ('no_puedo', 'no_puedo_pagar', 'Explorar situación con empatía. Ofrecer plan parcial.', TRUE);
```

**Estado del sistema**: la campaña existe en `campaigns`, tiene 4 reglas en `decision_rules`, 2 productos en `product_config`, 2 objeciones en `objection_handlers`. Pero la campaña todavía no está publicada: no hay runtime version, no hay mappings, no hay policies. El Decision Engine puede cargar las reglas a su KnowledgeStore, pero sin mappings, el adapter no sabría cómo conectar el Router con el Engine. **Las llamadas no pueden funcionar aún.**

### 6.3 Día 2 — Publicación de la campaña

Alguien en Lasik presiona "Publicar". Esto dispara el flujo que involucra tres sistemas: Lasik, GoldenBridge y Cortex.

#### Paso 1 — Lasik llama al Coordinator

```sql
-- Componente: release_coordinator | Dominio: D3 | Tabla: publish_attempt
INSERT INTO publish_attempt (release_id, campaign_id, status, checkpoint)
VALUES ('rel-bam30-v1', 'bam_mora30', 'in_progress', 'requested');
```

#### Paso 2 — Coordinator envía YAML a GoldenBridge

GoldenBridge escribe el YAML a su filesystem y responde 200 OK.

```sql
UPDATE publish_attempt SET checkpoint = 'golden_ok'
WHERE release_id = 'rel-bam30-v1';
```

Ninguna tabla de Cortex se toca en este paso. GoldenBridge opera de forma independiente.

#### Paso 3 — Coordinator llama a `cortex_runtime.prepare()`

`cortex_runtime` extrae estados, transitions y políticas del YAML, y las escribe en D2.

```sql
-- Componente: cortex_runtime | Dominio: D2

INSERT INTO runtime_version (release_id, campaign_id, yaml_sha256, yaml_blob, status)
VALUES ('rel-bam30-v1', 'bam_mora30', 'a1b2c3...', '<yaml completo>', 'draft');

INSERT INTO campaign_state_resolution_policy (runtime_version_id, state, resolution_mode) VALUES
  (1, 'ESCUCHA_CLIENTE',  'router_mapping'),
  (1, 'CONFIRMAR_MONTO',  'llm_extractor'),
  (1, 'DESPEDIDA',        'terminal');

INSERT INTO campaign_intent_mapping (runtime_version_id, state, router_intent, engine_intent) VALUES
  (1, 'ESCUCHA_CLIENTE', 'promesa_pago',       'acepta_pagar'),
  (1, 'ESCUCHA_CLIENTE', 'no_puedo_pagar',     'tiene_dificultad'),
  (1, 'ESCUCHA_CLIENTE', 'solicita_descuento', 'ofrece_quita');
```

#### Paso 4 — Validación cruzada D2 → D1

Antes de marcar la versión como válida, `cortex_runtime` verifica que cada mapping tenga regla correspondiente en `decision_rules`. **Es un read-only de D1.**

```sql
-- Para cada mapping, verifica:
SELECT 1 FROM decision_rules
WHERE campaign_id = 'bam_mora30' AND state = 'ESCUCHA_CLIENTE'
  AND intent = 'acepta_pagar' AND enabled = TRUE;
-- → existe (reglas 1 y 2 del paso 6.2) → OK

-- Idem para 'tiene_dificultad' (regla 3) y 'ofrece_quita' (regla 4) → OK
```

La validación cruzada también verifica: que exista exactamente un estado inicial en el YAML, que no haya estados inalcanzables, que los estados con policy `router_mapping` tengan al menos un mapping, que los estados con policy `terminal` sean realmente terminales del YAML, y que el sha256 coincida.

```sql
UPDATE runtime_version
SET status = 'validated', validation_passed = TRUE, validated_at = now()
WHERE runtime_version_id = 1;
```

#### Paso 5 — Activación atómica

```sql
-- Componente: cortex_runtime | Dominio: D2
UPDATE runtime_version SET status = 'active', activated_at = now()
WHERE runtime_version_id = 1;

INSERT INTO campaign_activation_registry
    (campaign_id, active_runtime_version_id, ready_for_traffic, activated_by)
VALUES ('bam_mora30', 1, TRUE, 'coordinator');
```

#### Paso 6 — `cortex_runtime` carga el snapshot a memoria

Inmediatamente después de activar, `cortex_runtime` lee D2 y construye el diccionario en RAM (ver sec. 5). En paralelo, el Decision Engine carga su KnowledgeStore con las reglas, productos y objeciones de D1.

#### Paso 7 — Coordinator cierra el publish

```sql
UPDATE publish_attempt
SET status = 'published', checkpoint = 'done', completed_at = now()
WHERE release_id = 'rel-bam30-v1';
```

**Estado del sistema**: la campaña está publicada. D1 tiene reglas, D2 tiene runtime con policies y mappings, D3 registra el publish exitoso. Ambos snapshots están en memoria. Las llamadas pueden empezar.

### 6.4 Día 2, 3pm — Una llamada en producción

Un cliente llama. GoldenBridge atiende, el STT convierte la voz a texto: **"lo pago el viernes"**. Estado actual: `ESCUCHA_CLIENTE`.

> **En todo este flujo, NINGUNA tabla de ningún dominio se consulta. Todo opera sobre los snapshots en memoria.**

#### Paso 1 — GoldenBridge llama al adapter

```python
result = await adapter.classify_intent(
    transcript="lo pago el viernes",
    current_state="ESCUCHA_CLIENTE",
    transitions={"acepta_pagar": "CONFIRMAR_COMPROMISO", ...}
)
```

#### Paso 2 — Adapter consulta policy en snapshot D2

```python
policy = snapshot["bam_mora30"]["policies"]["ESCUCHA_CLIENTE"]
# → "router_mapping" → usar el clasificador híbrido
```

#### Paso 3 — Intent Router clasifica

El tokenizer convierte el texto en números. Esos entran al modelo ONNX que produce un vector de 1024 dimensiones. Se concatena con TF-IDF y entra a LogisticRegression. Abstención verifica threshold y margin.

```python
classification = intent_classifier.predict("lo pago el viernes")
# intent="promesa_pago", confidence=0.70, abstained=False
```

Latencia: 65ms de cómputo CPU puro. El Intent Router no sabe que PostgreSQL existe.

#### Paso 4 — Adapter traduce intent en snapshot D2

```python
engine_intent = snapshot["bam_mora30"]["mappings"][("ESCUCHA_CLIENTE", "promesa_pago")]
# → "acepta_pagar"
```

#### Paso 5 — Decision Engine evalúa reglas

```python
decision = engine.resolve(
    campaign_id="bam_mora30",
    state="ESCUCHA_CLIENTE",
    context={"intent": "acepta_pagar", "promesas_rotas": 3, "dias_mora": 35}
)
```

El Engine busca en su KnowledgeStore (snapshot D1 en memoria). Encuentra dos reglas para `(bam_mora30, ESCUCHA_CLIENTE, acepta_pagar)`. La regla 1 (prioridad 900) matchea porque `promesas_rotas >= 3` es verdadero. Tarda <1ms. Retorna:

```python
# action = "ESCALAR_SUPERVISOR"
# strategy_prompt = "Menciona fechas 15-mar, 22-mar, 10-abr..."
# escalation = {"tipo": "supervisor", "prioridad": "alta"}
# next_state = "TRANSFERIR_SUPERVISOR"
```

#### Paso 6 — Adapter empaqueta y retorna a GoldenBridge

```python
return RouterResult(
    intent="acepta_pagar",
    transition="TRANSFERIR_SUPERVISOR",
    confidence=0.70,
    extracted={
        "strategy_prompt": "Menciona fechas 15-mar, 22-mar, 10-abr...",
        "de_action": "ESCALAR_SUPERVISOR",
    }
)
```

GoldenBridge transiciona al estado `TRANSFERIR_SUPERVISOR`. El LLM genera la respuesta usando el `strategy_prompt`. El TTS la convierte a voz. El cliente escucha algo como: *"Señor López, veo que coordinamos pagos el 15 de marzo, 22 de marzo y 10 de abril. Para encontrar la mejor solución, voy a conectarlo con un especialista."*

#### Paso 7 — Auditoría (único acceso a DB durante la llamada)

```sql
-- Componente: decision_engine | Dominio: D1 | Tabla: decision_log
INSERT INTO decision_log (session_id, rule_id, state, intent, action_taken, path_taken, resolve_ms)
VALUES ('call-abc-123', 1, 'ESCUCHA_CLIENTE', 'acepta_pagar', 'ESCALAR_SUPERVISOR', 'escalation', 0.8);
```

Es un INSERT asíncrono que no bloquea la respuesta al cliente.

#### Resumen de accesos durante un turno

| Paso | Componente | Lee de | Escribe en |
|---|---|---|---|
| 2. Policy | adapter | snapshot D2 (RAM) | — |
| 3. Clasificar | Intent Router | modelo en RAM | — |
| 4. Traducir | adapter | snapshot D2 (RAM) | — |
| 5. Evaluar | Decision Engine | KnowledgeStore D1 (RAM) | — |
| 7. Auditoría | Decision Engine | — | `decision_log` (PostgreSQL, async) |

### 6.5 Día 10 — Actualización: agregar `NEGOCIACION_ESPECIAL`

El equipo agrega un estado nuevo. Clientes que ya pasaron por la primera negociación y vuelven a pedir descuento: el `solicita_descuento` del Router debe traducirse a `contraoferta` en este estado, no a `ofrece_quita`.

**Orden estricto: primero las reglas (D1), después el publish (D2/D3).**

#### Paso 1 — Insertar reglas nuevas en D1 (manual)

```sql
INSERT INTO decision_rules (campaign_id, state, intent, conditions, action,
    strategy_prompt, priority, enabled)
VALUES ('bam_mora30', 'NEGOCIACION_ESPECIAL', 'contraoferta',
    '{"intentos_negociacion": {"op": ">=", "value": 2}}',
    'OFERTA_FINAL',
    'Presenta oferta final de descuento. Si rechaza, escalar.',
    800, TRUE);

INSERT INTO decision_rules (campaign_id, state, intent, conditions, action,
    strategy_prompt, priority, enabled)
VALUES ('bam_mora30', 'NEGOCIACION_ESPECIAL', 'tiene_dificultad',
    '{}',
    'DERIVAR_ASESOR',
    'Ofrece derivar a asesor financiero para plan personalizado.',
    500, TRUE);
```

#### Paso 2 — Publicar versión 2

Lasik envía el YAML actualizado al coordinator (paso idéntico a 6.3). `cortex_runtime.prepare()` escribe la versión 2 con policies y mappings nuevos:

```sql
INSERT INTO campaign_state_resolution_policy (runtime_version_id, state, resolution_mode) VALUES
  (2, 'ESCUCHA_CLIENTE',      'router_mapping'),
  (2, 'CONFIRMAR_MONTO',      'llm_extractor'),
  (2, 'NEGOCIACION_ESPECIAL', 'router_mapping'),
  (2, 'DESPEDIDA',            'terminal');

INSERT INTO campaign_intent_mapping (runtime_version_id, state, router_intent, engine_intent) VALUES
  (2, 'ESCUCHA_CLIENTE',      'promesa_pago',       'acepta_pagar'),
  (2, 'ESCUCHA_CLIENTE',      'no_puedo_pagar',     'tiene_dificultad'),
  (2, 'ESCUCHA_CLIENTE',      'solicita_descuento', 'ofrece_quita'),
  (2, 'NEGOCIACION_ESPECIAL', 'solicita_descuento', 'contraoferta'),
  (2, 'NEGOCIACION_ESPECIAL', 'no_puedo_pagar',     'tiene_dificultad');
```

Nótese que `solicita_descuento` aparece dos veces con traducciones distintas: en `ESCUCHA_CLIENTE` → `ofrece_quita`, en `NEGOCIACION_ESPECIAL` → `contraoferta`. El Router produce el mismo `router_intent` en ambos casos; el mapping contextualiza.

#### Paso 3 — Validación y activación atómica

`cortex_runtime` valida que existan reglas para `(NEGOCIACION_ESPECIAL, contraoferta)` y `(NEGOCIACION_ESPECIAL, tiene_dificultad)`. Existen (las insertamos en el paso 1). Validación pasa.

```sql
UPDATE runtime_version SET status = 'active', activated_at = now()
WHERE runtime_version_id = 2;

UPDATE runtime_version SET status = 'retired'
WHERE runtime_version_id = 1;

UPDATE campaign_activation_registry
SET active_runtime_version_id = 2, activated_at = now()
WHERE campaign_id = 'bam_mora30';
```

`cortex_runtime` recarga el snapshot. **Las llamadas en curso siguen con la v1 hasta que terminen. Las llamadas nuevas usan la v2.**

Si las reglas no se hubieran insertado antes del publish, la validación habría fallado y la v1 seguiría activa sin afectar las llamadas (ver Escenario de error 1).

### 6.6 Día 15 — Múltiples campañas

El equipo crea una segunda campaña `cobranza_q2`. El proceso es idéntico al de `bam_mora30`: insertar campaña, reglas, productos en D1; publicar via coordinator que escribe D2 y D3.

Cada campaña tiene su propio runtime_version, sus propios mappings y sus propias reglas. Los snapshots en memoria contienen ambas:

```python
snapshot = {
    "bam_mora30": {
        "version": 2,
        "policies": { ... },
        "mappings": { ... }
    },
    "cobranza_q2": {
        "version": 1,
        "policies": { ... },
        "mappings": { ... }
    }
}
```

Ambas campañas comparten el mismo Intent Router (mismo modelo, mismos intents). Lo que difiere es cómo se traducen y qué reglas aplican: el clasificador responde `promesa_pago` para ambas, pero `bam_mora30` lo traduce a `acepta_pagar` mientras `cobranza_q2` lo traduce a `compromiso_pago_parcial` con reglas completamente distintas.

---

## 7. Escenarios de error

### 7.1 Publish sin reglas — `mapped_intent_without_rule`

El equipo agrega un estado `RECLAMO` al YAML con mapping `(RECLAMO, quiere_hablar_supervisor) → reclamo_formal`, pero **olvida insertar la regla** para `(bam_mora30, RECLAMO, reclamo_formal)` en `decision_rules`.

#### Qué pasa durante el `prepare`

```sql
SELECT 1 FROM decision_rules
WHERE campaign_id = 'bam_mora30' AND state = 'RECLAMO'
  AND intent = 'reclamo_formal' AND enabled = TRUE;
-- Resultado: NO existe → error de validación
```

`cortex_runtime` genera el reporte:

```json
{
    "status": "invalid",
    "errors": [{
        "code": "mapped_intent_without_rule",
        "state": "RECLAMO",
        "router_intent": "quiere_hablar_supervisor",
        "engine_intent": "reclamo_formal",
        "message": "No existe decision_rule activa para (RECLAMO, reclamo_formal)"
    }]
}
```

```sql
UPDATE runtime_version
SET status = 'invalid', validation_passed = FALSE,
    validation_report = '{"status": "invalid", "errors": [...]}'
WHERE runtime_version_id = 3;
```

La activación no se ejecuta. La versión anterior sigue activa. El coordinator reporta el error a Lasik. **Las llamadas no se afectan.**

#### Cómo se resuelve

El developer inserta la regla faltante en D1 y Lasik vuelve a publicar.

### 7.2 GoldenBridge OK, Cortex falla

El YAML se materializó en GoldenBridge pero `cortex_runtime` rechaza la validación (estado sin transitions, mapping incompleto, sha256 divergente, etc.).

```sql
UPDATE publish_attempt
SET checkpoint = 'rolling_back',
    last_error_code = 'CORTEX_VALIDATION_FAILED',
    last_error_message = 'Estado RECLAMO sin transitions definidas'
WHERE release_id = 'rel-bam30-v3';
```

El coordinator ejecuta compensación: descarta la versión draft en Cortex y opcionalmente llama a GoldenBridge para revertir. La versión anterior de runtime sigue activa. Lasik recibe el error y no activa la campaña.

```sql
UPDATE publish_attempt
SET status = 'failed', checkpoint = 'rolled_back', completed_at = now()
WHERE release_id = 'rel-bam30-v3';
```

#### Riesgo aceptado explícitamente

YAML puede quedar **materializado en Golden con publish fallido y campaña no activada en Lasik**. Mitigaciones acordadas:

- bloqueo de activación en Lasik;
- trazabilidad en Coordinator (`publish_attempt`);
- compensación de estado solo en Cortex.

Las llamadas nunca se vieron afectadas: el snapshot en memoria no cambió.

### 7.3 Coordinator se cae a mitad del publish

El coordinator envió el YAML a GoldenBridge exitosamente, guardó `checkpoint=golden_ok`, y se reinicia antes de llamar a `cortex_runtime.prepare()`.

#### Qué pasa al reiniciar

```sql
SELECT * FROM publish_attempt WHERE status = 'in_progress';
-- Encuentra: release_id='rel-bam30-v3', checkpoint='golden_ok'
```

El coordinator sabe que GoldenBridge ya tiene el YAML. Resume desde `cortex_runtime.prepare()` y continúa el flujo. Si `cortex_runtime` ya había preparado la versión (idempotencia), retorna el mismo resultado sin duplicar datos.

Sin la tabla `publish_attempt`, el coordinator no podría distinguir "GoldenBridge ya tiene el YAML" de "GoldenBridge no fue contactado". Tendría que repetir todo o requerir intervención manual.

### 7.4 Router retorna intent desconocido

El clasificador retorna un intent que el mapping no tiene para ese estado (ej. `saludo` en `NEGOCIACION_ESPECIAL` donde solo hay mappings para `solicita_descuento` y `no_puedo_pagar`).

El adapter no encuentra la key en el snapshot, retorna un resultado sin transición, y GoldenBridge cae a su flujo LLM normal como fallback.

### 7.5 ONNX no disponible al arrancar

Si el archivo del modelo ONNX no existe en `/opt/models/bge-m3-onnx/` cuando el Intent Router intenta cargarlo, el clasificador falla al instanciarse. El adapter detecta que no hay clasificador disponible y delega todo al LLM legacy. El sistema funciona como si el clasificador no existiera — más lento (400-600ms vs 65ms) y no determinístico, pero funcional.

---

## 8. Métricas validadas

### Intent Router

| Métrica | Valor |
|---|---|
| Accuracy | 96.5% |
| Abstención | 5.5% |
| Macro F1 | 0.97 |
| Latencia | 65ms por predicción |
| Throughput | 18.6 predicciones/segundo |
| Determinismo | 100% (mismo input = mismo output siempre) |
| Capacidad estimada | ~74 llamadas simultáneas |

### Decision Engine

| Métrica | Valor |
|---|---|
| Resolve time | <1ms |
| Lookup | O(1) via KnowledgeStore |
| Tests | 24 pasan |

### Concurrencia (stress test, 20 llamadas)

- Carga real estimada: 20 llamadas × 1 turno cada 4 segundos = **5 predicciones/segundo**.
- Throughput disponible: **18.6 predicciones/segundo**.
- Margen: **3.7x** (soporta hasta ~74 llamadas antes de saturarse).
- Cuello de botella: tokenización + embedding ONNX en CPU (65ms). No es el snapshot ni la base de datos.

### Comparación con LLM actual

| Aspecto | LLM (Qwen 9B) | Clasificador híbrido |
|---|---|---|
| Latencia | 400-600ms | 65ms |
| Determinismo | No garantizado | 100% |
| Sabe decir "no sé" | No | Sí (abstención) |
| Costo por predicción | API call a Modal | Zero (local) |
| Accuracy estimada | ~80% | 96.5% |

---

## 9. Resumen — Ciclos de vida por dominio

**Dominio D1 (reglas)** se crea y modifica de forma manual mediante SQL directo o seeds, **fuera del ciclo de publicación**. Sus datos representan la lógica de negocio y cambian cuando el analista o el developer ajusta condiciones, acciones o estrategias. Las reglas deben existir antes de que una campaña se publique.

**Dominio D2 (runtime)** se crea y modifica exclusivamente a través de `cortex_runtime` durante el flujo de publicación. **Nunca se editan manualmente.** Sus datos representan la traducción entre el lenguaje del Router y la lógica del Engine, versionada y validada. Se cargan a memoria como snapshot para uso en runtime.

**Dominio D3 (publicación)** se crea y modifica exclusivamente a través de `release_coordinator` durante el flujo de publicación. **Nunca se edita manualmente.** Sus datos representan el estado de cada intento y permiten recovery ante interrupciones.

Los tres dominios se conectan a través de strings compartidos (`campaign_id`, `state`, `engine_intent`) que la validación cruzada de `cortex_runtime` verifica antes de activar una campaña. Las llamadas operan sobre los snapshots de D1 y D2 en memoria. La única escritura a base de datos durante una llamada es el `decision_log` (D1) para auditoría.
