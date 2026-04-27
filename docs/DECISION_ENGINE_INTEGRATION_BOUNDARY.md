# Decision Engine Integration Boundary

## Decision

`DecisionEngineAdapter` es la unica ruta canónica de integración entre
GoldenBridge y el Decision Engine.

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

La única integración soportada hacia GoldenBridge es:

```python
result = await decision_adapter.resolve(
    campaign_id=session.campaign_id,
    state=session.current_state,
    intent=detected_intent,
    intent_confidence=confidence,
    session_variables=session.variables,
    session_id=session.session_id,
)
```

Regla operativa:

- si `result.resolved` es `True`, GoldenBridge aplica `result.decision`;
- si `result.resolved` es `False`, GoldenBridge continúa con su flujo LLM normal.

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
