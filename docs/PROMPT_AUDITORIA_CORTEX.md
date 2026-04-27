# PROMPT: Auditoría técnica completa del proyecto Cortex

## ROL
Actúa como arquitecto de software senior con experiencia en ML aplicado a producción, NLP, sistemas de contact center y arquitectura de microservicios. Tu trabajo es auditar este proyecto de forma exhaustiva y brutal — no suavices, no asumas que todo está bien, no felicites innecesariamente.

## CONTEXTO
Cortex es la capa de inteligencia para un sistema de contact center de voz (GoldenBridge). Contiene dos componentes funcionales y uno futuro:

1. **Intent Router** — clasificador de intents (TF-IDF + BGE-M3 + LogReg + abstención)
2. **Decision Engine** — motor de reglas de negocio (condiciones + acciones en PostgreSQL)
3. **RAG** — Retrieval Augmented Generation (stub vacío, futuro)

El proyecto fue construido iterativamente: primero experiments, luego extracción a módulos, luego unificación. Necesito saber qué tan bien quedó.

## LO QUE NECESITO QUE ANALICES

### A. ESTRUCTURA DEL PROYECTO

1. ¿La organización de carpetas es coherente? ¿Hay archivos fuera de lugar?
2. ¿Los `__init__.py` exportan lo correcto? ¿Hay imports circulares?
3. ¿`pyproject.toml` está bien configurado? ¿El `pythonpath` permite los imports?
4. ¿`requirements.txt` tiene dependencias innecesarias, faltantes o con versiones conflictivas?
5. ¿Hay código muerto, archivos duplicados, o artefactos que no deberían estar?
6. ¿La separación `src/`, `tests/`, `experiments/`, `scripts/` es limpia?
7. ¿Los experiments siguen funcionando después del refactor o tienen imports rotos?

### B. INTENT ROUTER — ANÁLISIS FUNCIONAL

#### B.1 Pipeline de clasificación
1. ¿El pipeline TF-IDF + BGE-M3 + LogReg + abstención es correcto y completo?
2. ¿`features.py` combina correctamente sparse (TF-IDF) + dense (embeddings)?
3. ¿`abstention.py` implementa correctamente threshold + margin? ¿La 6-tupla es consistente?
4. ¿`classifier.py` orquesta correctamente train → predict → save → load?
5. ¿Hay riesgo de data leakage en el pipeline de entrenamiento?
6. ¿`config.py` tiene valores hardcodeados que deberían ser configurables?
7. ¿`schemas.py` cubre todo lo que el clasificador retorna?

#### B.2 Embedder
1. ¿`embedder.py` maneja correctamente el mean pooling + L2 norm?
2. ¿Qué pasa si el texto es vacío? ¿Si es muy largo (>512 tokens)?
3. ¿Los imports lazy de onnxruntime y transformers son correctos?
4. ¿Hay riesgo de memory leak si se llama embed_batch miles de veces?

#### B.3 Modelo serializado
1. ¿`save()` y `load()` son simétricos? ¿Se puede cargar lo que se guardó sin pérdida?
2. ¿`metadata.json` contiene suficiente info para reproducibilidad?
3. ¿Qué pasa si se carga un modelo entrenado con una versión diferente de scikit-learn?
4. ¿Hay validación de integridad al cargar (checksum, versión)?

#### B.4 Dataset
1. ¿`utterances_bam_mora30.csv` tiene duplicados exactos o near-duplicates?
2. ¿Hay frases que están etiquetadas incorrectamente?
3. ¿La distribución de clases es adecuada? ¿Unknown está sobrerepresentado?
4. ¿Hay frases que aparecen con diferente label (ej: "ajá" como saludo y unknown)?
5. ¿Las frases son representativas de lo que el STT realmente produce?

#### B.5 Tests
1. ¿Los tests unitarios cubren edge cases (texto vacío, texto muy largo, caracteres especiales)?
2. ¿Los tests de abstención prueban las 3 ramas (threshold, margin, ambos)?
3. ¿El test e2e requiere ONNX real o puede correr con mock?
4. ¿Hay tests de regresión para los bugs que se encontraron durante development?
5. ¿Qué cobertura de código estimas?

### C. DECISION ENGINE — ANÁLISIS FUNCIONAL

#### C.1 Core
1. ¿`engine.py` evalúa condiciones correctamente para todos los operadores?
2. ¿`_safe_compute` es realmente seguro? ¿Hay inputs que lo rompen?
3. ¿El template rendering (`_render_template`) maneja todos los tipos (Decimal, float, str, None)?
4. ¿`KnowledgeStore` es thread-safe? ¿Qué pasa con hot-reload bajo concurrencia?
5. ¿Las reglas se evalúan en orden de prioridad correcto?
6. ¿Qué pasa si no hay reglas cargadas? ¿Si la DB está vacía?

#### C.2 Adapter
1. ¿`adapter.py` maneja correctamente timeout + fallback?
2. ¿`run_in_executor` es necesario si el engine resolve es <1ms?
3. ¿`_build_session_context` convierte tipos correctamente (strings de GB → Decimal, int)?
4. ¿`_format_decision` es el inverso de lo que GB consume? ¿Pierde algún campo?
5. ¿El adapter nunca lanza excepciones al caller?

#### C.3 Integration boundary
1. ¿`DecisionEngineAdapter` sigue siendo la única ruta canónica hacia GoldenBridge?
2. ¿Hay imports o referencias ejecutables a rutas retiradas como `integration.py`?
3. ¿`DecisionEngineAdapter.from_db()` cubre el bootstrap sin introducir estado global?
4. ¿`DecisionEngineAdapter.reload()` recarga conocimiento sin bloquear el event loop?
5. ¿El hot-reload conserva la versión anterior si la carga desde DB falla?

#### C.4 Schema de DB
1. ¿Los SQL en `db/schema/` son ejecutables y completos?
2. ¿Los índices son adecuados para los patrones de query del engine?
3. ¿Los seeds en `db/seed/` son consistentes con el schema?
4. ¿Hay campos en el schema que el engine no usa?
5. ¿Hay campos que el engine necesita pero no están en el schema?

### D. INTEGRACIÓN ENTRE COMPONENTES

1. ¿Intent Router y Decision Engine son realmente independientes? ¿No hay imports cruzados?
2. ¿Los contratos (`ClassificationResult`, `DecisionResult`, `RouterResult`, `AdapterResult`) son coherentes entre sí?
3. ¿El flujo Intent Router → GB → Decision Engine tiene gaps? ¿Hay datos que se pierden en el camino?
4. ¿Los session_variables de GB son suficientes para alimentar al Decision Engine?
5. ¿El strategy_prompt del engine puede llegar al LLM via session.variables → {{template}}?
6. ¿Hay inconsistencia de naming (español vs inglés, snake_case vs camelCase)?

### E. PRODUCCIÓN Y OPERABILIDAD

1. ¿Logging es suficiente para debugging en producción?
2. ¿Hay health checks para ambos componentes?
3. ¿Qué pasa si el modelo ONNX no está en `/opt/models/bge-m3-onnx/`?
4. ¿Qué pasa si PostgreSQL no está disponible?
5. ¿Hay métricas exportables (latencia, throughput, accuracy en producción)?
6. ¿Cómo se reentrenar el clasificador sin downtime?
7. ¿Cómo se actualizan las reglas del engine sin downtime (hot-reload)?
8. ¿Hay rate limiting o circuit breaker?

### F. SEGURIDAD

1. ¿`_safe_compute` es realmente inmune a inyección?
2. ¿Los inputs del STT se sanitizan antes de llegar al clasificador?
3. ¿Las queries SQL usan parámetros preparados o hay riesgo de inyección?
4. ¿Los session_variables de GB se validan antes de pasar al engine?

### G. DEUDA TÉCNICA

1. Lista de TODO/FIXME/HACK en el código
2. Código que funciona pero debería reescribirse
3. Tests que faltan y son críticos
4. Decisiones de diseño que se tomaron por conveniencia y deberían revisarse
5. ¿Qué se rompe primero si la carga se duplica?

## FORMATO DE RESPUESTA

Para cada sección:

1. **Estado:** ✅ Bien | ⚠️ Mejorable | ❌ Problema
2. **Hallazgo:** Qué encontraste (con referencia a archivo y línea)
3. **Impacto:** Qué pasa si no se arregla
4. **Recomendación:** Acción concreta

Al final:

1. **Resumen ejecutivo** — ¿El proyecto está listo para integrar con GB?
2. **Top 5 problemas** — Ordenados por impacto
3. **Top 5 fortalezas** — Qué se hizo bien
4. **Score general** — del 1 al 10 como proyecto pre-producción

## RESTRICCIONES

- No des recomendaciones genéricas ("agregar más tests", "mejorar documentación")
- Sé específico: qué archivo, qué línea, qué falla, qué cambiar
- Si algo está bien, dilo en una línea y seguí. No repitas lo bueno.
- Si algo está mal, explica el impacto real, no teórico
- No recomiendes cambiar el stack (TF-IDF + BGE-M3 + LogReg está decidido)
- No recomiendes frameworks (no LangChain, no FastAPI, no Docker compose para ML)
