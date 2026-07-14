# Auditoría adversarial: integración de Intent Router Lite

## Veredicto general: APROBAR CON CAMBIOS

El clasificador lite es compatible con los requisitos de latencia, determinismo y cero DB por turno. Sin embargo, la integración propuesta necesita cambios antes de aprobarse: un adapter hermano duplicaría la frontera canónica, la selección global por campaña puede ignorar policies por estado y la Fase 2 no cumple todavía el contrato real de extracción de ADMOSA.

La dirección recomendada es conservar `IntentClassifierAdapter` como único adapter público e introducir una Strategy interna heavy/lite. El backend, el arquetipo y la policy deben materializarse en bootstrap y formar parte del snapshot pineado a la sesión.

## Hallazgos

### 1. Bloqueante — La selección campaign-wide puede ignorar la policy por estado

**Evidencia**

Los estados con `extract_fields` se convierten en `llm_extractor` durante `prepare()`:

`src/cortex_runtime/service.py:672`

```python
if state_body.get("extract_fields"):
    return "llm_extractor"
```

El Invariante 5 de `docs/RUNTIME_TURN_PATH_BOUNDARY.md:196` exige que la policy por estado (`router_mapping`, `llm_extractor`, `llm_decision`, `terminal`, `disabled`) se resuelva sin DB durante el turno.

El Invariante 8, en `docs/RUNTIME_TURN_PATH_BOUNDARY.md:211`, exige que una policy persistida tenga efecto observable.

ADMOSA tiene numerosos estados con `extract_fields`, por ejemplo en `data/test_admosa_taller_encuesta_v3.yaml:171`:

```yaml
PREGUNTA_1:
  transitions:
    respuesta_negativa: P2_TRAS_P1_NEGATIVO
    respuesta_positiva: P2_TRAS_P1_POSITIVO
  extract_fields:
    - t1_calificacion_tiempo_espera_recepcion
```

**Riesgo**

Un flag global:

```yaml
intent_backend: lite
```

no determina si lite puede resolver cada estado. Si el adapter lite produce una transición en un estado `llm_extractor`, podría evitar la extracción LLM requerida por la policy.

**Corrección propuesta**

Materializar tres valores por estado:

```python
@dataclass(frozen=True)
class StateRuntimeConfig:
    backend: str
    archetype: str | None
    resolution_mode: str
```

Por ejemplo:

```python
state_runtime = {
    "SALUDO": StateRuntimeConfig(
        backend="lite",
        archetype="identidad",
        resolution_mode="lite_classifier",
    ),
    "PREGUNTA_1": StateRuntimeConfig(
        backend="lite",
        archetype="escala",
        resolution_mode="llm_extractor",
    ),
}
```

Durante la Fase 1, `llm_extractor` debe conservar el camino LLM:

```python
state_config = snapshot.state_config(
    session_id=session_id,
    campaign_id=campaign_id,
    state=current_state,
)

if state_config.resolution_mode == "llm_extractor":
    return RouterResult()
```

Esto debe ajustarse al mecanismo exacto con el que GB interpreta un resultado vacío. Lo importante es que lite no resuelva unilateralmente una transición que contradiga la policy.

### 2. Bloqueante — Un adapter hermano duplica la frontera canónica

**Evidencia**

`docs/CORTEX_ACUERDOS.md:31` define un único hook `classify_intent()` y un adapter “fat”. También establece, en la línea 37, que las tecnologías internas se seleccionan mediante inyección y no inspeccionando `transitions`.

`docs/RUNTIME_TURN_PATH_BOUNDARY.md:132` identifica explícitamente esta ruta como canónica:

```text
IntentClassifierAdapter.classify_intent()
    └── DecisionEngineAdapter.resolve()
```

**Diagnóstico de patrón**

- Patrón principal: Strategy.
- Estado: latente.
- Confianza: alta.
- Antipatrón evitado: frontera de integración duplicada.

Heavy y lite representan algoritmos intercambiables seleccionados externamente. No es State porque el clasificador no controla ni muta el estado conversacional.

Un `LiteIntentAdapter` hermano obligaría a duplicar:

- La firma `classify_intent`.
- El threshold.
- El fallback.
- El empaquetado de `RouterResult`.
- La integración con Decision Engine.
- Logging y métricas.
- Tratamiento de `extract_fields`.
- Evoluciones futuras de RAG.

**Corrección propuesta**

Conservar `IntentClassifierAdapter` como única frontera pública e introducir un contrato interno para las estrategias.

#### Contrato interno

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Protocol


@dataclass(frozen=True)
class ClassificationContext:
    transcript: str
    campaign_id: str
    current_state: str

    # Valores materializados en prepare/bootstrap.
    backend: str
    archetype: Optional[str]
    resolution_mode: str


@dataclass(frozen=True)
class Classification:
    intent: Optional[str]

    # Clave que debe buscarse en el dict transitions del estado.
    router_intent: Optional[str]

    confidence: float
    extracted: Optional[dict[str, Any]] = None


class ClassificationStrategy(Protocol):
    def classify(
        self,
        context: ClassificationContext,
    ) -> Classification:
        ...
```

Este contrato interno separa explícitamente:

- `intent`: interpretación semántica.
- `router_intent`: clave del FSM.
- `RouterResult.transition`: estado destino.

#### Estrategia heavy

```python
class HeavyClassificationStrategy:
    def __init__(self, classifier) -> None:
        self._classifier = classifier

    def classify(
        self,
        context: ClassificationContext,
    ) -> Classification:
        result = self._classifier.predict(context.transcript)

        return Classification(
            intent=result.intent,
            router_intent=result.intent,
            confidence=result.confidence,
            extracted=None,
        )
```

En el clasificador actual, el label se usa directamente como clave del YAML, por lo que inicialmente `router_intent = result.intent`.

#### Estrategia lite

```python
from intent_router_lite.classifier import Archetype, LiteClassifier


class LiteClassificationStrategy:
    def __init__(self, classifier: LiteClassifier) -> None:
        self._classifier = classifier

    def classify(
        self,
        context: ClassificationContext,
    ) -> Classification:
        if context.archetype is None:
            return Classification(
                intent=None,
                router_intent=None,
                confidence=0.0,
            )

        result = self._classifier.predict(
            context.transcript,
            Archetype(context.archetype),
        )

        return Classification(
            intent=result.intent,
            router_intent=result.transition,
            confidence=result.confidence,
            extracted=None,  # Fase 1
        )
```

Aquí `LiteResult.transition` se traduce a `router_intent` porque actualmente contiene una clave como `respuesta_positiva`, no un estado destino. Conviene renombrar ese campo dentro del módulo lite.

#### Selector de estrategias

```python
class ClassificationStrategySelector:
    def __init__(
        self,
        *,
        heavy: ClassificationStrategy | None = None,
        lite: ClassificationStrategy | None = None,
    ) -> None:
        self._strategies: dict[str, ClassificationStrategy] = {}

        if heavy is not None:
            self._strategies["heavy"] = heavy

        if lite is not None:
            self._strategies["lite"] = lite

    def get(self, backend: str) -> ClassificationStrategy:
        try:
            return self._strategies[backend]
        except KeyError as exc:
            raise ValueError(
                f"Unsupported or unavailable intent backend: {backend!r}"
            ) from exc
```

Permitir `heavy=None` es importante para que un proceso exclusivamente lite no tenga que construir el clasificador pesado.

### 3. Bloqueante — `infer_archetype(transitions, ...)` contradice el acuerdo de no inspeccionar transiciones

**Evidencia**

`docs/CORTEX_ACUERDOS.md:41` establece que el adapter actúa por inyección de dependencias, no por inspección del contenido de `transitions`.

La propuesta ejecutaría por turno:

```python
infer_archetype(transitions, extract_fields)
```

El método lite infiere el arquetipo comparando claves de transición en `src/intent_router_lite/classifier.py:159`.

**Riesgo**

Aunque esto no consulta DB ni parsea `@decision_engine`, introduce lógica implícita basada en strings del YAML dentro del turno:

- Colisiones entre firmas.
- Estados con transiciones incompletas.
- Cambios de vocabulario que alteran silenciosamente el arquetipo.
- Inferencia distinta entre versiones.
- Dificultad para validar compatibilidad durante publish.

**Corrección propuesta**

Inferir y validar el arquetipo en `prepare()`:

```python
def build_state_runtime_config(
    *,
    state_name: str,
    state_body: dict,
    campaign_backend: str,
) -> StateRuntimeConfig:
    transitions = state_body.get("transitions") or {}
    extract_fields = state_body.get("extract_fields") or []

    archetype = infer_archetype(
        transition_keys=transitions.keys(),
        field_names=extract_fields,
    )

    if campaign_backend == "lite" and archetype is None:
        raise RuntimeValidationError({
            "status": "invalid",
            "errors": [{
                "code": "lite_archetype_not_resolved",
                "state": state_name,
            }],
            "warnings": [],
        })

    return StateRuntimeConfig(
        backend=campaign_backend,
        archetype=archetype.value if archetype else None,
        resolution_mode=resolve_mode(state_body),
    )
```

Por turno, el adapter solo lee `state_config.archetype`; no vuelve a inspeccionar el YAML.

### 4. Mayor — `intent` y clave de transición representan vocabularios diferentes

**Evidencia**

El adapter actual ejecuta `transitions.get(cls_result.intent)` en `src/intent_classifier_adapter.py:426`.

Lite, en el arquetipo escala, puede producir:

```python
LiteResult(
    intent="muy_bueno",
    transition="respuesta_positiva",
)
```

Pero el YAML usa:

```yaml
transitions:
  respuesta_negativa: P2_TRAS_P1_NEGATIVO
  respuesta_positiva: P2_TRAS_P1_POSITIVO
```

**Conclusión**

Esto sería incorrecto:

```python
transitions.get(lite_result.intent)
```

porque buscaría `transitions.get("muy_bueno")`.

Esto es correcto:

```python
transitions.get(lite_result.transition)
```

porque buscaría `transitions.get("respuesta_positiva")`.

Sin embargo, el nombre `LiteResult.transition` es engañoso: todavía no contiene un estado destino, sino la clave que permite obtenerlo.

**Corrección propuesta**

Renombrar el campo interno:

```python
@dataclass(frozen=True)
class LiteResult:
    intent: str | None = None
    router_intent: str | None = None
    confidence: float = 0.0
    extracted: dict[str, Any] | None = None
    latency_ms: float = 0.0
```

Entonces el empaquetado queda inequívoco:

```python
target_state = (
    transitions.get(classification.router_intent)
    if classification.router_intent
    else None
)

return RouterResult(
    intent=classification.intent,
    transition=target_state,
    confidence=classification.confidence,
    extracted=None,
    latency_ms=latency_ms,
)
```

La semántica sería:

```text
intent
  = significado detallado
  = "muy_bueno"

router_intent
  = clave del FSM
  = "respuesta_positiva"

transition
  = estado destino
  = "P2_TRAS_P1_POSITIVO"
```

### 5. Mayor — El fallback por confidence está documentado, pero falta verificar el código productivo de GB

**Evidencia**

`docs/CORTEX_ACUERDOS.md:93` afirma que si `confidence < intent_threshold`, GB descarta el resultado y continúa por el flujo normal LLM.

El adapter actual también aplica un threshold interno en `src/intent_classifier_adapter.py:375`:

```python
if cls_result.confidence < self._threshold:
    return RouterResult(
        intent=cls_result.intent,
        transition=None,
        confidence=cls_result.confidence,
        extracted=None,
        latency_ms=latency_ms,
    )
```

**Conclusión**

El supuesto tiene respaldo documental dentro de Cortex, pero no está comprobado contra el caller productivo de GoldenBridge desde este repositorio. `docs/GB_CONTRACT.md` tampoco define el fallback conversacional; su alcance es el contrato operativo de publicación y validación.

**Si GB no implementa el fallback**

Un resultado como este podría causar un re-prompt LLM, permanencia silenciosa en el mismo estado, espera hasta timeout, error al transicionar a `None` o descarte sin respuesta:

```python
RouterResult(
    intent="ambigua",
    transition=None,
    confidence=0.0,
    extracted=None,
)
```

**Corrección propuesta**

Agregar un test contractual en el checkout/version exacta de GB:

```python
async def test_low_confidence_falls_back_to_llm():
    router = StubRouter(
        RouterResult(
            intent="ambigua",
            transition=None,
            confidence=0.0,
            extracted=None,
            latency_ms=0.1,
        )
    )

    processor = build_processor(
        intent_router=router,
        intent_threshold=0.7,
    )

    result = await processor.process_turn("no sé")

    assert result.used_llm is True
    assert result.transition_was_applied is False
```

No liberar lite basándose únicamente en el comentario o documento.

### 6. Mayor — El flag YAML no rompe claramente Cortex, pero tampoco queda materializado

**Evidencia**

`src/cortex_runtime/service.py:53` obtiene el descriptor desde el YAML y después extrae únicamente estados, transiciones, policies y mappings.

El descriptor producido en `src/cortex_runtime/service.py:522` no conserva `intent_backend`.

**Conclusión**

En Cortex, una clave root desconocida probablemente será ignorada, no rechazada. Eso evita un error inmediato, pero significa que la selección no queda disponible como metadata estructurada del runtime.

Respecto de Golden, `GB_CONTRACT.md` solo indica que existe validación estructural. No contiene el schema ni especifica si se permiten propiedades desconocidas.

**Corrección propuesta**

Usar una configuración reconocida y validada por `cortex_runtime`, idealmente namespaced:

```yaml
cortex_runtime:
  intent_backend: lite
```

Si se requiere control por estado:

```yaml
cortex_runtime:
  intent_backend: lite

  state_backends:
    SALUDO:
      backend: lite
      archetype: identidad

    PREGUNTA_1:
      backend: lite
      archetype: escala
```

El parser debe conservarla:

```python
def _extract_intent_runtime(
    document: dict[str, Any],
) -> dict[str, Any]:
    runtime = document.get("cortex_runtime") or {}

    return {
        "intent_backend": runtime.get(
            "intent_backend",
            "heavy",
        ),
        "state_backends": runtime.get(
            "state_backends",
            {},
        ),
    }
```

Y `prepare()` debe validarla:

```python
intent_runtime = _extract_intent_runtime(document)

if intent_runtime["intent_backend"] not in {"heavy", "lite"}:
    errors.append({
        "code": "unsupported_intent_backend",
        "backend": intent_runtime["intent_backend"],
    })
```

Antes de adoptar incluso este contenedor debe confirmarse que Golden permite y preserva la clave `cortex_runtime`.

### 7. Mayor — Un dispatcher mutable por `campaign_id` puede mezclar versiones durante una llamada

**Evidencia**

El Invariante 1 de `docs/RUNTIME_TURN_PATH_BOUNDARY.md:167` exige que una llamada activa quede pineada a un runtime estable. No puede mezclar YAML, mappings o reglas de distintas versiones.

El adapter ya recibe `session_id` y `campaign_id` para soportar pinning en `src/intent_classifier_adapter.py:326`.

**Riesgo**

Con un dispatcher global puede ocurrir:

```text
Turno 1:
campaign ADMOSA → heavy

Reload:
campaign ADMOSA → lite

Turno 2 de la misma llamada:
campaign ADMOSA → lite
```

Aunque no haya race de memoria, se mezcló configuración dentro de una sesión. También existen riesgos si el mapa se modifica in-place mientras otros threads lo consultan.

**Corrección propuesta**

El backend debe resolverse desde un snapshot pineado por sesión:

```python
class RuntimeSnapshotProvider:
    def get_for_turn(
        self,
        *,
        session_id: str,
        campaign_id: str,
    ) -> RuntimeSnapshot:
        if session_id:
            return self._session_snapshots.get_or_pin(
                session_id=session_id,
                campaign_id=campaign_id,
            )

        return self._active_snapshots[campaign_id]
```

El reload debe reemplazar el conjunto activo atómicamente:

```python
def reload(
    self,
    new_snapshots: dict[str, RuntimeSnapshot],
) -> None:
    # El objeto completo se reemplaza; no se modifica in-place.
    self._active_snapshots = dict(new_snapshots)
```

Las sesiones existentes siguen apuntando al snapshot anterior; las nuevas reciben el nuevo. No se necesita un dispatcher de adapters: se selecciona una Strategy dentro del adapter usando la configuración del snapshot pineado.

### 8. Mayor — La Fase 2 no cumple todavía el contrato de extracción de ADMOSA

**Evidencia**

`docs/CORTEX_ACUERDOS.md:93` documenta que `extracted` se copia a `session.variables`.

El adapter actual devuelve `extracted=None` cuando el engine no resuelve, según `src/intent_classifier_adapter.py:321`.

Lite produce claves genéricas como `{"nivel": nivel}` y `{"comentario": t}` en `src/intent_router_lite/classifier.py:117` y `:138`.

Pero ADMOSA espera nombres específicos:

```yaml
extraction:
  fields:
    - name: t1_calificacion_tiempo_espera_recepcion
      type: enum
    - name: queja_comentario_sugerencia
      type: string
```

**Riesgos**

- `nivel` no llena `t1_calificacion_tiempo_espera_recepcion`.
- `comentario` no llena `queja_comentario_sugerencia`.
- Los valores del enum pueden no respetar mayúsculas y formato.
- El comentario se obtiene del texto normalizado y pierde acentos y puntuación.
- Una extracción parcial podría sobrescribir variables existentes.
- GB podría esperar extracción solo después de la ruta LLM.

**Corrección propuesta para Fase 1**

```python
return Classification(
    intent=result.intent,
    router_intent=result.transition,
    confidence=result.confidence,
    extracted=None,
)
```

**Corrección propuesta para Fase 2**

Pasar el contrato del campo desde el snapshot:

```python
@dataclass(frozen=True)
class ExtractionField:
    name: str
    type: str
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClassificationContext:
    transcript: str
    campaign_id: str
    current_state: str
    backend: str
    archetype: str | None
    resolution_mode: str
    extract_fields: tuple[ExtractionField, ...] = ()
```

Mapear al nombre real:

```python
class LiteClassificationStrategy:
    def classify(
        self,
        context: ClassificationContext,
    ) -> Classification:
        result = self._classifier.predict(
            context.transcript,
            Archetype(context.archetype),
        )

        extracted = self._build_extracted(
            context=context,
            result=result,
        )

        return Classification(
            intent=result.intent,
            router_intent=result.router_intent,
            confidence=result.confidence,
            extracted=extracted,
        )

    def _build_extracted(
        self,
        *,
        context: ClassificationContext,
        result,
    ) -> dict[str, Any] | None:
        if len(context.extract_fields) != 1:
            return None

        field = context.extract_fields[0]

        if context.archetype == "escala":
            value = self._map_enum_value(
                result.intent,
                field.choices,
            )
            return {field.name: value} if value else None

        if context.archetype == "comentario":
            # Preservar transcript original.
            return {
                field.name: context.transcript.strip(),
            }

        return None
```

Mapeo explícito del enum:

```python
_ENUM_VALUES = {
    "muy_bueno": "Muy bueno",
    "bueno": "Bueno",
    "regular": "Regular",
    "malo": "Malo",
    "muy_malo": "Muy malo",
}


def _map_enum_value(
    intent: str | None,
    allowed_choices: tuple[str, ...],
) -> str | None:
    value = _ENUM_VALUES.get(intent)

    if value not in allowed_choices:
        return None

    return value
```

La Fase 2 requiere tests contractuales con GB; no basta con conservar el tipo `dict`.

### 9. Mayor — “Mismo RouterResult” debe significar la misma clase, no una dataclass espejo

**Evidencia**

Lite define su propia clase `LiteResult` en `src/intent_router_lite/classifier.py:37`. Aunque tenga los mismos cinco campos, no es `RouterResult`:

```python
isinstance(LiteResult(), RouterResult)  # False
```

**Corrección propuesta**

El módulo lite debe devolver su resultado interno y únicamente el adapter canónico debe construir `RouterResult`:

```python
lite_result = lite_strategy.classify(context)

return RouterResult(
    intent=lite_result.intent,
    transition=target_state,
    confidence=lite_result.confidence,
    extracted=None,
    latency_ms=latency_ms,
)
```

No es necesario que `LiteResult` imite exactamente el contrato externo. Separar los tipos ayuda a evitar confundir `router_intent` con estado destino.

### 10. Menor — La firma descrita como “12 params” está desactualizada

**Evidencia**

El método actual en `src/intent_classifier_adapter.py:285` contiene también `globals`:

```python
async def classify_intent(
    self,
    transcript,
    current_state,
    transitions,
    state_objective="",
    agent_last_message="",
    system_prompt_modifier="",
    extract_fields=None,
    intent_descriptions=None,
    session_id="",
    session_variables=None,
    campaign_id="",
    globals=None,
):
```

Son 13 parámetros después de `self`.

**Corrección propuesta**

La Strategy es interna y no debe copiar la firma pública. El único método que conserva la firma completa es `IntentClassifierAdapter.classify_intent()`.

Esto reduce el riesgo de que heavy y lite diverjan cuando se agregue otro parámetro absorbente.

## Propuesta integrada de código

La forma recomendada del adapter canónico sería:

```python
from __future__ import annotations

import time
from typing import Mapping


class IntentClassifierAdapter:
    def __init__(
        self,
        *,
        snapshot_provider: RuntimeSnapshotProvider,
        strategies: ClassificationStrategySelector,
        threshold: float = 0.40,
        decision_engine=None,
        rag=None,
    ) -> None:
        self._snapshot_provider = snapshot_provider
        self._strategies = strategies
        self._threshold = threshold
        self._decision_engine = decision_engine
        self._rag = rag

    async def classify_intent(
        self,
        transcript: str,
        current_state: str,
        transitions: Mapping[str, str],
        state_objective: str = "",
        agent_last_message: str = "",
        system_prompt_modifier: str = "",
        extract_fields=None,
        intent_descriptions=None,
        session_id: str = "",
        session_variables=None,
        campaign_id: str = "",
        globals=None,
    ) -> RouterResult:
        start = time.monotonic()

        if not transcript or not transcript.strip():
            return RouterResult()

        snapshot = self._snapshot_provider.get_for_turn(
            session_id=session_id,
            campaign_id=campaign_id,
        )

        state_config = snapshot.state_config(current_state)

        # Fase 1: preservar las policies que requieren LLM.
        if state_config.resolution_mode in {
            "llm_extractor",
            "llm_decision",
        }:
            return RouterResult(
                latency_ms=self._elapsed_ms(start),
            )

        if state_config.resolution_mode in {
            "terminal",
            "disabled",
        }:
            return RouterResult(
                latency_ms=self._elapsed_ms(start),
            )

        context = ClassificationContext(
            transcript=transcript,
            campaign_id=campaign_id,
            current_state=current_state,
            backend=state_config.backend,
            archetype=state_config.archetype,
            resolution_mode=state_config.resolution_mode,
        )

        strategy = self._strategies.get(state_config.backend)
        classification = strategy.classify(context)

        if classification.confidence < self._threshold:
            return RouterResult(
                intent=classification.intent,
                transition=None,
                confidence=classification.confidence,
                extracted=None,
                latency_ms=self._elapsed_ms(start),
            )

        if (
            self._decision_engine is not None
            and campaign_id
            and classification.intent is not None
            and state_config.resolution_mode == "router_mapping"
        ):
            decision = await self._decision_engine.resolve(
                campaign_id=campaign_id,
                state=current_state,
                intent=classification.intent,
                intent_confidence=classification.confidence,
                session_variables=(
                    session_variables
                    if session_variables is not None
                    else {}
                ),
                session_id=session_id,
            )

            if decision.resolved:
                return self._pack_with_decision(
                    classification=classification,
                    decision=decision,
                    latency_ms=self._elapsed_ms(start),
                )

        target_state = (
            transitions.get(classification.router_intent)
            if classification.router_intent
            else None
        )

        return RouterResult(
            intent=classification.intent,
            transition=target_state,
            confidence=classification.confidence,
            extracted=None,  # Fase 1
            latency_ms=self._elapsed_ms(start),
        )

    @staticmethod
    def _elapsed_ms(start: float) -> float:
        return (time.monotonic() - start) * 1000.0

    @staticmethod
    def _pack_with_decision(
        *,
        classification: Classification,
        decision,
        latency_ms: float,
    ) -> RouterResult:
        return RouterResult(
            intent=classification.intent,
            transition=decision.decision["next_state"],
            confidence=classification.confidence,
            extracted={
                "strategy_prompt": decision.decision.get(
                    "strategy_prompt",
                    "",
                ),
                **decision.decision.get("variables", {}),
            },
            latency_ms=latency_ms,
        )
```

## Wiring de bootstrap

### Proceso mixto

```python
heavy_strategy = HeavyClassificationStrategy(
    classifier=build_heavy_classifier(),
)

lite_strategy = LiteClassificationStrategy(
    classifier=LiteClassifier(),
)

strategies = ClassificationStrategySelector(
    heavy=heavy_strategy,
    lite=lite_strategy,
)

intent_adapter = IntentClassifierAdapter(
    snapshot_provider=runtime_snapshot_provider,
    strategies=strategies,
    threshold=0.40,
    decision_engine=decision_engine,
)
```

### Proceso exclusivamente lite

Para evitar cargar el bundle pesado:

```python
strategies = ClassificationStrategySelector(
    lite=LiteClassificationStrategy(
        classifier=LiteClassifier(),
    ),
)

intent_adapter = IntentClassifierAdapter(
    snapshot_provider=runtime_snapshot_provider,
    strategies=strategies,
    threshold=0.40,
    decision_engine=decision_engine,
)
```

Esto requiere que los imports del clasificador pesado sean diferidos. Actualmente el adapter los importa a nivel de módulo en `src/intent_classifier_adapter.py:31`.

Una factory lazy sería suficiente:

```python
def build_heavy_strategy(
    *,
    bundle_dir,
    onnx_dir,
) -> HeavyClassificationStrategy:
    from intent_router.classifier import IntentClassifier

    classifier = IntentClassifier(
        bundle_dir=bundle_dir,
        onnx_dir=onnx_dir,
    )

    return HeavyClassificationStrategy(classifier)
```

## Comparación honesta de las alternativas

| Criterio | Adapter hermano | Strategy dentro del adapter canónico |
|---|---:|---:|
| Cambios iniciales | Menores | Moderados |
| Contrato público duplicado | Sí | No |
| Riesgo de drift | Alto | Bajo |
| Threshold unificado | Debe duplicarse | Sí |
| Fallback unificado | Debe duplicarse | Sí |
| Decision Engine unificado | Debe duplicarse | Sí |
| Evitar carga ONNX | Sí | Sí, con factory/lazy import |
| Respeta adapter único | No | Sí |
| Pinning por snapshot | Requiere dispatcher adicional | Natural |
| Testabilidad de backends | Buena | Buena |
| Complejidad operativa | Mayor | Menor |

## Supuestos sobre GoldenBridge que Cortex no puede verificar

Requieren confirmación del equipo GB:

1. Que Golden acepta una clave `intent_backend` o `cortex_runtime` en el YAML.
2. Que el YAML materializado conserva esas claves.
3. Que `confidence < intent_threshold` activa efectivamente el flujo LLM.
4. Qué ocurre exactamente cuando `transition=None`.
5. Si se usa `flow_config.intent_threshold: 0.7` o el `intent_threshold: 70.0` presente en el root.
6. Si `extracted` se fusiona con `session.variables` o reemplaza valores.
7. Si GB valida nombres y tipos dentro de `extracted`.
8. Si un adapter global se comparte entre campañas, procesos o workers.
9. Si la configuración queda pineada al comenzar una sesión.
10. Si `llm_extractor` se determina antes o después de llamar al adapter.
11. Si devolver `RouterResult()` en un estado `llm_extractor` garantiza la invocación del LLM.
12. La firma exacta usada en producción, incluyendo el parámetro absorbente `globals`.

## Conclusión

La estrategia lite es técnicamente viable, pero no debería introducirse como `LiteIntentAdapter` hermano.

La modificación mínima recomendable es:

1. Mantener `IntentClassifierAdapter` como único adapter público.
2. Extraer la clasificación heavy a una Strategy.
3. Crear una Strategy lite con el mismo contrato interno.
4. Materializar `backend`, `archetype` y `resolution_mode` durante `prepare()`.
5. Pinear esa configuración por sesión.
6. Separar formalmente `intent`, `router_intent` y `transition`.
7. Mantener `extracted=None` en Fase 1.
8. Condicionar la Fase 2 a un contrato de extracción validado contra GB.

Con esos cambios, la propuesta conserva el beneficio principal del lite —determinismo y ausencia de ONNX— sin duplicar la frontera contractual ni ignorar las invariantes del runtime.
