# Auditoria - Estado de cambios y pendientes

## Proposito

Este documento revisa el estado de los cambios realizados despues de la
auditoria inicial de Cortex y separa tres categorias:

- cambios ya procesados;
- documentacion alineada o desalineada con esos cambios;
- pendientes de aplicar, sin ejecutar todavia ningun fix adicional.

Este documento no aprueba el pase a produccion. Funciona como control de
trazabilidad entre el hallazgo inicial, lo que ya se cambio y lo que todavia
queda abierto.

## Alcance revisado

La revision toma como base la auditoria inicial de las secciones:

- A. Estructura
- B. Intent Router
- C. Decision Engine
- D. Integracion entre componentes
- E. Produccion y operabilidad
- F. Seguridad
- G. Deuda tecnica

Tambien registra cambios derivados de la conversacion posterior aunque no hayan
aparecido literalmente como recomendacion inicial.

## Resumen ejecutivo

El proyecto no esta completamente remediado frente a la auditoria inicial.

Si se compara contra el top 5 original, solo hay avance fuerte en dos frentes:

1. Misalignment Router -> Decision Engine: existe una especificacion de
   contrato en `docs/INTENT_ALIGNMENT_SPEC.md`, pero falta implementarla.
2. Doble ruta del Decision Engine: la ruta `integration.py` fue retirada y
   `DecisionEngineAdapter` quedo como boundary canonico.

El resto de hallazgos principales sigue pendiente, especialmente:

- calidad y consistencia del dataset;
- metadata/integridad del modelo;
- health, metricas y recarga atomica del Intent Router;
- validacion estricta de variables numericas;
- limpieza estructural de imports y artefactos;
- endurecimiento de tests.

## Estado por hallazgo inicial

### A. Estructura

#### A.1 Imports `src.*` vs paquete real

Estado: pendiente.

Error:
El paquete esta configurado para instalarse desde `src`, pero algunos ejemplos,
scripts o docs usan imports con prefijo `src.*`. Eso funciona cuando se ejecuta
desde la raiz con `pythonpath = ["src", "."]`, pero no representa el contrato
limpio de paquete instalado.

Riesgo:
Un consumidor externo o una instalacion real puede importar distinto que el
entorno local de desarrollo.

Pendiente:
Definir una sola convencion de imports y aplicarla en codigo, tests, scripts y
documentacion. La convencion recomendada sigue siendo importar desde el paquete
real, por ejemplo `from decision_engine import DecisionEngineAdapter`.

Nota documental:
`docs/PROJECT_STRUCTURE.md` todavia contiene ejemplos historicos como
`from src.adapter import DecisionEngineAdapter`, por lo que no esta totalmente
alineado.

#### A.2 Artefactos `__pycache__` y `.pyc`

Estado: parcialmente procesado.

Procesado:
Se elimino el bytecode huerfano especifico de la ruta retirada:
`src/decision_engine/__pycache__/integration.cpython-311.pyc`.

Pendiente:
Todavia existen otros `.pyc` en `src/decision_engine/__pycache__`. La auditoria
inicial hablaba del problema general de artefactos en el arbol, no solo del
bytecode de `integration.py`.

Riesgo:
Ensucian busquedas, confunden revisiones y contradicen la politica de no
desplegar caches.

Pendiente:
Limpiar artefactos generados de forma general y verificar `.gitignore`.

#### A.3 Trazabilidad Git

Estado: pendiente.

Error:
La auditoria inicial reporto que `git status` fallaba como "not a git
repository".

Riesgo:
No hay trazabilidad local confiable de cambios, diffs o rollback.

Pendiente:
Confirmar si esta carpeta es el repo real o si se esta trabajando sobre una
copia exportada. Si es la carpeta real, inicializar o abrir el repositorio
correcto.

#### A.4 Dependencias y `.env.example`

Estado: pendiente.

Error:
La auditoria detecto dependencias declaradas que no aparecian usadas en `src/`
y documentacion que menciona `.env.example` cuando no existia en el arbol.

Riesgo:
Setup enganoso y reproducibilidad debil.

Pendiente:
Separar dependencias runtime/dev/test, eliminar o justificar dependencias no
usadas y crear `.env.example` real si el README lo promete.

### B. Intent Router

#### B.1 Clasificador sin guarda de modelo entrenado/cargado

Estado: pendiente.

Error:
La ruta de prediccion usa internals del clasificador sin validar primero que el
modelo haya sido entrenado o cargado.

Riesgo:
Ante mal uso, falla con errores crudos tipo `AttributeError` o `NoneType`, no
con un error operacional claro.

Pendiente:
Agregar validacion de estado y error explicito:
`RuntimeError("IntentClassifier is not trained or loaded")`.

#### B.2 Abstencion con una sola clase

Estado: pendiente.

Error:
La abstencion y el top2 asumen al menos dos clases.

Riesgo:
Un dataset filtrado, smoke test o entrenamiento parcial con una sola clase rompe
la inferencia.

Pendiente:
Validar `probs.shape[1] >= 2` en entrenamiento e inferencia.

#### B.3 Embedder sin epsilon y truncamiento silencioso

Estado: pendiente.

Error:
El mean pooling y la normalizacion pueden dividir por cero si la mascara queda
vacia o el vector resultante tiene norma cero. Ademas, textos largos se
truncan sin senal operacional.

Riesgo:
NaN en embeddings o perdida invisible de informacion del STT.

Pendiente:
Agregar epsilon en divisiones y registrar o contar truncamientos.

#### B.4 Metadata de modelo insuficiente

Estado: pendiente.

Error:
El bundle persistido no valida version de metadata, versiones de librerias,
checksum de artefactos ni hash del dataset.

Riesgo:
Se puede cargar un bundle incompatible y fallar tarde o predecir distinto.

Pendiente:
Versionar metadata y validar integridad en `load()`.

#### B.5 Dataset conflictivo

Estado: pendiente.

Error:
La auditoria detecto labels conflictivos y `unknown` dominante. Ejemplos:
`digame` aparece con labels distintos y `manana` queda como `unknown` aunque es
una senal fuerte en promesas de pago.

Riesgo:
El modelo aprende ambiguedad falsa justo en frases cortas de alto trafico.

Pendiente:
Separar `unknown` conversacional de fragmentos insuficientes y limpiar labels
conflictivos.

### C. Decision Engine

#### C.1 `_safe_compute` sin precedencia real

Estado: pendiente.

Error:
El calculo aritmetico evalua de izquierda a derecha y depende de espacios.

Riesgo:
Expresiones como `100 + 50 * 2` producen resultado incorrecto y expresiones sin
espacios pueden quedar sin computar.

Pendiente:
Documentar formalmente la gramatica limitada o reemplazar por parser seguro con
precedencia real.

#### C.2 Doble ruta de integracion

Estado: procesado.

Procesado:
`src/decision_engine/integration.py` fue retirado como ruta soportada. El
boundary canonico es `DecisionEngineAdapter`.

Documentacion alineada:
`docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md` declara:

- `DecisionEngineAdapter` como unica ruta hacia GoldenBridge;
- `from_db()` como bootstrap;
- `reload()` como hot-reload;
- invariantes del contrato `AdapterResult`;
- prohibicion de reintroducir `resolve_turn` o `_engine` global.

Pendiente:
Agregar tests especificos para `DecisionEngineAdapter.from_db()` y
`DecisionEngineAdapter.reload()`.

#### C.3 Rendering de templates `{var}` vs `{{var}}`

Estado: pendiente.

Error:
El renderer soporta variables tipo `{var}`, pero no valida ni resuelve
explicitamente la forma `{{var}}`.

Riesgo:
Prompts o scripts pueden llegar con llaves residuales al LLM/TTS.

Pendiente:
Soportar ambos formatos o validar los seeds/YAML al cargar.

#### C.4 Escalacion en seed de reglas

Estado: pendiente.

Error:
La auditoria detecto reglas con accion semantica de escalacion, pero sin poblar
la columna `escalation` que el engine usa para marcar `path="escalation"`.

Riesgo:
Una regla que deberia escalar puede ejecutarse como fast path normal.

Pendiente:
Elegir una sola fuente de verdad: `action` o columna `escalation`. La opcion
recomendada es poblar `escalation` de forma explicita.

### D. Integracion entre componentes

#### D.1 Misalignment Router -> Engine

Estado: documentado, pendiente de implementacion.

Procesado:
Se creo `docs/INTENT_ALIGNMENT_SPEC.md`.

Decision documentada:

- el CSV solo entrena el Router;
- `campaign.yaml` es la fuente de verdad de estados y semantica;
- el mapping `(state, router_intent) -> engine_intent` se deriva del YAML;
- el mapping vive en memoria solo como cache de runtime;
- toda campana debe validarse contra reglas activas en DB antes de activarse.

Riesgo si no se implementa:
El flujo Router -> GoldenBridge -> Decision Engine sigue pudiendo producir un
intent que no matchea ninguna regla.

Pendiente:
Implementar parser/derivador de mapping, validador de campanas y prueba e2e con
labels reales.

### E. Produccion y operabilidad

#### E.1 Health del Intent Router

Estado: pendiente.

Error:
El Decision Engine tiene health, pero el Intent Router no expone estado de
modelo, ONNX, clases, thresholds, warmup ni metricas minimas.

Riesgo:
No hay senal temprana de modelo ausente, abstention rate anormal o degradacion.

Pendiente:
Agregar `IntentClassifier.health()` con verificacion de bundle y warmup.

#### E.2 Recarga atomica del Router

Estado: pendiente.

Error:
No hay mecanismo documentado ni implementado para cargar un bundle nuevo en una
instancia separada y hacer swap atomico.

Riesgo:
Cambios de modelo sin downtime quedan manuales y fragiles.

Pendiente:
Disenar recarga atomica equivalente al principio usado por el KnowledgeStore.

#### E.3 Auditoria de decisiones

Estado: pendiente.

Error:
Existe `decision_log` en DB, pero la auditoria inicial no encontro persistencia
efectiva de decisiones.

Riesgo:
No hay trazabilidad completa de por que una decision se tomo en produccion.

Pendiente:
Persistir decisiones o definir explicitamente por que el log queda fuera de
Cortex.

### F. Seguridad

#### F.1 Conversion numerica silenciosa a cero

Estado: pendiente.

Error:
`_to_int()` y `_to_decimal()` convierten valores invalidos a cero.

Riesgo:
Un valor corrupto como `dias_mora="abc"` puede volverse `0` y activar reglas de
mora baja.

Pendiente:
Para campos criticos, retornar fallback/error de adapter en vez de default
silencioso. Como minimo, loguear warning con campo y valor recibido.

### G. Deuda tecnica

#### G.1 Stress test como script con efectos laterales

Estado: pendiente.

Error:
El stress test requiere modelo real, escribe JSON y puede romper la coleccion si
faltan dependencias pesadas.

Riesgo:
La suite de tests no es confiable como gate automatizado.

Pendiente:
Moverlo a script/manual o marcarlo explicitamente como stress, y separar tests
unitarios sin dependencias pesadas.

## Cambios realizados fuera del alcance literal de la auditoria inicial

### 1. `DecisionEngineAdapter.from_db()`

Estado: aplicado y documentado.

Motivo:
Al retirar `integration.py`, se perdio el helper operativo de bootstrap. En vez
de reintroducir una ruta paralela, se agrego el bootstrap al adapter canonico.

Riesgo controlado:
Evita que cada consumidor invente su propia inicializacion de store + engine +
adapter.

Pendiente:
Tests de bootstrap y ejemplo actualizado en documentacion operativa principal.

### 2. `DecisionEngineAdapter.reload()`

Estado: aplicado y documentado.

Motivo:
Al retirar `integration.py`, se necesitaba conservar hot-reload sin exponer
`adapter._engine._store` al consumidor.

Riesgo controlado:
Mantiene una unica puerta de entrada y evita tocar internals desde GoldenBridge.

Pendiente:
Tests de reload exitoso, reload fallido y preservacion de version anterior.

### 3. Limpieza de permiso en `.claude/settings.json`

Estado: aplicado.

Motivo:
Existia una regla que podia copiar de vuelta el archivo retirado
`integration.py`, reabriendo el problema de doble ruta.

Riesgo controlado:
Reduce la probabilidad de regresion accidental.

### 4. Cambio `get_event_loop()` -> `get_running_loop()`

Estado: aplicado.

Motivo:
Modernizacion menor del adapter async para evitar fragilidad con versiones
recientes de Python.

Riesgo controlado:
No cambia el contrato externo.

## Alineacion documental actual

### Documentos alineados

- `docs/INTENT_ALIGNMENT_SPEC.md`: alineado con la decision final de no crear
  `*.intent-map.yaml` y derivar el mapping desde `campaign.yaml`.
- `docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md`: alineado con la ruta unica
  via `DecisionEngineAdapter`.
- `docs/PROMPT_AUDITORIA_CORTEX.md`: actualizado para auditar el boundary y no
  preguntar por `integration.py` como modulo vigente.
- `docs/PROMPT_CONTEXTO_DECISION_ENGINE_V2.md`: marca `integration.py` como
  retirado y orienta a `DecisionEngineAdapter`.

### Documentos parcialmente alineados

- `docs/PROJECT_STRUCTURE.md`: aun contiene ejemplos historicos con imports
  `from src...` y describe una estructura recomendada anterior. Debe revisarse
  antes de usarlo como guia operativa.
- `db/schema/README.md`: usa `store.load_from_db(db_conn)` para recarga en
  memoria, pero deberia apuntar al boundary canonico si el consumidor es
  GoldenBridge: `await decision_adapter.reload(db_conn)`.

### Referencias que parecen falsos positivos

- `test_integration.py` en docs se refiere a tests de integracion con
  GoldenBridge, no al modulo retirado.
- `goldenbrige_integration.py` aparece como ejemplo futuro, no como codigo
  ejecutable actual.
- `test_db_integration.py` se refiere a integracion con DB.

## Orden recomendado de pendientes

1. Implementar el contrato Router -> Engine definido en
   `docs/INTENT_ALIGNMENT_SPEC.md`.
2. Corregir docs historicos con imports `src.*` para que no contradigan el
   paquete real.
3. Agregar tests para `DecisionEngineAdapter.from_db()` y `reload()`.
4. Endurecer validacion numerica del adapter.
5. Resolver conflictos del dataset y separar tipos de `unknown`.
6. Fortalecer metadata de modelo y guards de inferencia.
7. Agregar health/warmup/metricas del Intent Router.
8. Decidir parser de `_safe_compute` y soporte de templates.
9. Limpiar artefactos `.pyc` de forma general y verificar `.gitignore`.
10. Reubicar o marcar tests de stress/manual.

## Criterio de cierre

La auditoria inicial puede considerarse cerrada solo cuando:

- no existan dos rutas de integracion al Decision Engine;
- el mapping Router -> Engine este implementado y validado contra DB;
- el Router tenga health, guardas de modelo y metadata validada;
- los datos de entrenamiento no tengan conflictos de labels conocidos;
- las variables criticas del adapter no caigan a cero silenciosamente;
- los tests automaticos puedan correr sin dependencias manuales no declaradas;
- la documentacion operativa no contradiga el codigo vigente.
