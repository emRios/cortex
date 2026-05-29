# Decision Engine Integration Boundary

## Decision

`DecisionEngineAdapter` es la unica ruta canónica de integración hacia el
Decision Engine.

> **Nota (2026-05-07):** desde la decisión arquitectónica del adapter "fat"
> (`CORTEX_ACUERDOS.md` §3), el `DecisionEngineAdapter` es invocado por el
> `IntentClassifierAdapter`, **no directamente por GoldenBridge**. GB solo
> conoce el contrato `RouterResult` y nunca llama a `decision_adapter.resolve()`
> ni parsea `"@decision_engine"` en runtime. El contrato de `resolve()` no
> cambia.

## Alcance

Esta decisión aplica a:

- integración async con GoldenBridge;
- política de timeout y fallback;
- conversión de `session.variables` a `SessionContext`;
- formato del resultado consumido por GoldenBridge.

## Motivo

Existían dos rutas con comportamiento distinto:

- `adapter.py` con contrato fail-safe;
- `integration.py` con contrato sync, estado global y propagación de
  excepciones.

Eso introducía riesgo de:

- imports accidentales de la ruta equivocada;
- divergencia silenciosa de datos en `extra`;
- comportamiento distinto ante el mismo error operativo.

## Ruta soportada

La única integración soportada hacia el engine es la invocación de
`decision_adapter.resolve(...)`. Su caller canónico es el
`IntentClassifierAdapter`:

```python
result = await decision_adapter.resolve(
    campaign_id=campaign_id,
    state=current_state,
    intent=classification.intent,
    intent_confidence=classification.confidence,
    session_variables=session_variables or {},
    session_id=session_id,
)
```

Regla operativa:

- si `result.resolved` es `True`, el `IntentClassifierAdapter` empaqueta la
  decisión en `RouterResult` (`transition = next_state`, `extracted` con
  `strategy_prompt` + variables) y la entrega a GoldenBridge por el contrato
  `RouterResult`;
- si `result.resolved` es `False`, el `IntentClassifierAdapter` cae a la
  transición fija del YAML (`transitions[intent]`) y GB sigue su flujo normal.

## Bootstrap

El ciclo de vida del adapter debe inicializarse una vez por proceso:

```python
decision_adapter = DecisionEngineAdapter.from_db(db_conn)
```

Esto carga `KnowledgeStore`, crea `DecisionEngine` y expone el adapter como la
única puerta de entrada para GoldenBridge.

## Hot-reload

Para refrescar reglas en producción:

```python
health = await decision_adapter.reload(db_conn)
```

No se debe tocar `adapter._engine._store` desde GoldenBridge ni desde scripts de
operación. El contrato de reload es: si la carga falla, se conserva la versión
anterior; si pasa, el store hace swap atómico del conocimiento cargado.

## Invariantes

`DecisionEngineAdapter` debe seguir garantizando:

- nunca lanzar excepciones al caller de GoldenBridge;
- timeout explícito;
- logging del motivo de fallback;
- preservación de campos no estándar via `extra=dict(data)`;
- `result.decision["variables"]` siempre es un dict cuando `resolved=True`;
- contrato estable basado en `AdapterResult`.

## Ruta retirada

`integration.py` deja de ser una ruta válida de integración.

No debe existir código nuevo que:

- importe `resolve_turn`;
- dependa de `_engine` global;
- trate al engine como una API sync equivalente al adapter.

## Evolución futura

Si en el futuro hace falta más ciclo de vida, debe extenderse el adapter o un
módulo de factory que retorne `DecisionEngineAdapter`. No debe aparecer una
segunda función de resolve paralela.
