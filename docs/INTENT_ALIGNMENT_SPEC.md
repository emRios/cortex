# Intent Alignment Spec

## 1. Proposito

Definir la mecanica para alinear de forma deterministica los intents del
`Intent Router` con los intents operativos que consume el `Decision Engine`.

El problema actual es un desalineamiento de contrato:

- El Router produce intents canonicos de lenguaje, por ejemplo:
  `promesa_pago`, `no_puedo_pagar`, `solicita_descuento`.
- El Engine consume intents operativos dependientes del estado, por ejemplo:
  `acepta_pagar`, `tiene_dificultad`, `no_puede_total`.

Este documento define como resolver ese gap sin mover la logica de negocio al
dataset CSV y sin introducir una segunda fuente de verdad manual.

## 2. Objetivo

Garantizar que, para cada campana activa:

1. El transcript se clasifica a un `router_intent`.
2. El `router_intent` se traduce de forma deterministica a un `engine_intent`
   usando el YAML de campana y el estado actual.
3. El `engine_intent` derivado tiene reglas reales en la base de datos.
4. Si falta cualquiera de las piezas, la campana no se activa o mantiene la
   ultima version valida.

## 3. Fuentes de verdad

Las fuentes de verdad del sistema son:

- `campaign.yaml`: define estados, transiciones y metadata de la campana.
- Base de datos del Decision Engine: define reglas ejecutables por
  `(campaign_id, state, intent)`.
- Dataset CSV del Router: sirve solo para entrenamiento del clasificador.

El CSV no participa en runtime y no se usa como contrato entre Router y Engine.

## 4. Modelo conceptual

### 4.1 Router intent

Intent canonico de lenguaje producido por el clasificador.

Ejemplos:

- `promesa_pago`
- `no_puedo_pagar`
- `solicita_descuento`
- `quiere_hablar_supervisor`

### 4.2 Engine intent

Intent operativo que activa reglas del Decision Engine dentro de un estado de
campana.

Ejemplos:

- `acepta_pagar`
- `tiene_dificultad`
- `rechaza`
- `no_puede_total`

### 4.3 Mapping derivado

Estructura compilada en memoria con esta forma:

```python
{
    ("ESCUCHA_CLIENTE", "promesa_pago"): "acepta_pagar",
    ("ESCUCHA_CLIENTE", "no_puedo_pagar"): "tiene_dificultad",
    ("PAGO_TOTAL", "no_puedo_pagar"): "no_puede_total",
}
```

Esta tabla:

- no es una fuente de verdad persistente;
- se deriva del YAML de campana;
- se reconstruye en cada arranque o recarga;
- se usa solo para lookup rapido en runtime.

## 5. Regla principal

Para cada campana activa y para cada estado productivo del YAML:

```text
(state, router_intent) -> engine_intent
```

debe ser derivable sin ambiguedad.

Y para cada `engine_intent` derivado debe existir al menos una regla activa en
la base de datos para:

```text
(campaign_id, state, engine_intent)
```

Si esa condicion no se cumple, la campana es invalida.

## 6. Diseno de runtime

### 6.1 Flujo

```text
STT transcript
-> Intent Router
-> router_intent
-> campaign.yaml + current_state
-> mapping derivado
-> engine_intent
-> Decision Engine
-> rule match en DB
-> accion / next_state / variables
```

### 6.2 Ejemplo

Entrada:

```text
transcript = "lo pago manana"
campaign_id = "bam_mora30"
current_state = "ESCUCHA_CLIENTE"
```

Router:

```text
router_intent = "promesa_pago"
```

Mapping derivado desde YAML:

```text
("ESCUCHA_CLIENTE", "promesa_pago") -> "acepta_pagar"
```

Engine:

```text
campaign_id = "bam_mora30"
state = "ESCUCHA_CLIENTE"
intent = "acepta_pagar"
```

Resultado:

- el Engine matchea reglas correctas;
- el Router no necesita conocer estados internos del Engine;
- la logica de negocio queda fuera del CSV.

## 7. Restricciones de arquitectura

### 7.1 Lo que NO se debe hacer

- No usar el CSV como fuente de verdad de integracion.
- No codificar un YAML global gigante con mappings de todas las campanas.
- No permitir fallback silencioso si aparece un estado nuevo sin cobertura.
- No editar el mapping manualmente en memoria.

### 7.2 Lo que SI se debe hacer

- Derivar el mapping desde el YAML de campana.
- Validar ese mapping contra la DB antes de activar una campana.
- Recompilar el mapping en cada reinicio o hot reload.
- Mantener activa la ultima version valida si una edicion nueva falla.

## 8. Momentos de validacion

Existen tres momentos oficiales de validacion.

### 8.1 Carga de campana nueva

La validacion es bloqueante.

Checks minimos:

- el YAML parsea correctamente;
- `campaign_id` existe;
- todos los estados requeridos son validos;
- el mapping `(state, router_intent) -> engine_intent` se puede derivar;
- no hay estados sin cobertura;
- no hay intents ambiguos;
- cada `engine_intent` derivado existe en reglas activas de DB.

Si falla:

- la campana no se activa;
- se genera un `ValidationReport`.

### 8.2 Edicion de campana existente

La validacion tambien es bloqueante y se ejecuta contra la nueva version.

Checks adicionales:

- estados agregados respecto a la version anterior;
- estados eliminados;
- cambios en mappings derivados;
- reglas DB que quedaron huerfanas;
- compatibilidad de activacion atomica.

Si falla:

- la nueva version no reemplaza a la activa;
- se conserva la ultima version valida.

### 8.3 Reinicio de aplicacion

La validacion reconstruye todo desde disco.

Checks:

- todos los YAML de `/campaigns` se pueden parsear;
- todos los mappings se pueden recompilar;
- todas las campanas activas siguen alineadas con la DB actual.

Si una campana falla:

- la aplicacion sigue arrancando;
- la campana invalida queda deshabilitada;
- se reporta el error.

## 9. ValidationReport

La salida del validador debe ser estructurada y persistible.

Formato minimo sugerido:

```json
{
  "campaign_id": "bam_mora30",
  "status": "invalid",
  "version": "2026-04-24T10:15:00Z",
  "errors": [
    {
      "code": "state_without_mapping",
      "state": "VALIDAR_PAGO",
      "message": "El estado existe en campaign.yaml pero no genera engine intents"
    },
    {
      "code": "mapped_intent_without_rule",
      "state": "ESCUCHA_CLIENTE",
      "router_intent": "promesa_pago",
      "engine_intent": "acepta_pagar",
      "message": "No existe decision_rule activa para el intent derivado"
    }
  ]
}
```

Codigos minimos:

- `yaml_parse_error`
- `campaign_id_missing`
- `state_without_mapping`
- `ambiguous_mapping`
- `mapped_intent_without_rule`
- `orphan_rule`
- `unknown_router_intent`

## 10. Carga en memoria

El mapping compilado en memoria se destruye en cada reinicio del proceso.

Eso es aceptable porque:

- no es la fuente de verdad;
- se puede reconstruir desde el YAML de campana;
- se revalida al arrancar.

La persistencia real debe vivir en:

- archivos de campana;
- tablas de reglas del Engine;
- opcionalmente una tabla de registro de activacion.

## 11. Registro de activacion

Se recomienda persistir el estado de validacion de cada campana.

Tabla sugerida:

```text
campaign_registry
- campaign_id
- version
- checksum
- source_path
- validation_status
- validation_report
- activated_at
- last_valid_version
```

Uso:

- saber que version quedo activa;
- soportar rollback;
- reconstruir contexto operativo despues de reinicio.

## 12. Algoritmo de activacion

### 12.1 Nueva campana

```text
read yaml
-> derive mapping
-> validate against DB
-> if valid: activate
-> else: reject
```

### 12.2 Edicion

```text
read new yaml
-> derive mapping
-> validate against DB
-> if valid: swap atomico
-> else: keep previous active version
```

### 12.3 Reinicio

```text
for each campaign yaml:
    read
    derive mapping
    validate against DB
    if valid: load in memory
    else: mark invalid and continue
```

## 13. Criterio formal de alineacion

Se considera resuelto el misalignment entre Router y Engine si y solo si:

1. El Router produce un `router_intent` perteneciente al catalogo soportado.
2. El YAML de campana permite derivar exactamente un `engine_intent` para el
   `state` actual y ese `router_intent`.
3. Existe al menos una `decision_rule` activa en DB para ese
   `(campaign_id, state, engine_intent)`.
4. Ninguna campana activa puede entrar a runtime sin pasar esa validacion.

## 14. Alcance

Este spec resuelve el contrato entre componentes.

No resuelve por si solo:

- errores de etiquetado del dataset;
- baja calidad del clasificador;
- semantica deficiente en YAML de campana;
- ausencia de reglas de negocio bien disenadas.

## 15. Decision final

La decision de arquitectura es:

- `campaign.yaml` es la fuente de verdad de estados y semantica de campana;
- el mapping Router -> Engine se deriva del YAML, no del CSV;
- el mapping compilado vive en memoria solo como cache de runtime;
- toda activacion depende de validacion contra la base de datos;
- en caso de error se prefiere rechazar o conservar la ultima version valida
  antes que operar con fallback silencioso.
