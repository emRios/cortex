# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

## 5. Documentación clave

Antes de implementar o responder sobre temas no triviales, consulta el doc relevante con `@<ruta>` o léelo directamente. No cargues todo: lee solo el que aplica.

**Spec y modelo funcional**
- `docs/CORTEX_SPEC.md` — spec funcional de Cortex
- `docs/CORTEX_MODELO_FUNCIONAL.md` — modelo funcional detallado
- `docs/CORTEX_FLUJO_COMPLETO.md` — flujo end-to-end del sistema
- `docs/CORTEX_ACUERDOS.md` — acuerdos y decisiones de arquitectura

**Contratos y límites entre componentes**
- `docs/GB_CONTRACT.md` — contrato Cortex ↔ GoldenBridge
- `docs/FINAL_RUNTIME_DB_CONTRACT_PROPOSAL.md` — contrato runtime ↔ DB
- `docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md` — boundary del decision engine
- `docs/RUNTIME_TURN_PATH_BOUNDARY.md` — boundary del turn path en runtime
- `docs/INTENT_ALIGNMENT_SPEC.md` — alineación de intents

**Auditorías y estructura**
- `docs/AUDITORIA_ESTADO_CAMBIOS.md` — estado de cambios pendientes
- `docs/LASIK_GOLDEN_PUBLISH_PIPELINE_AUDIT.md` — auditoría pipeline Lasik/GB
- `docs/PROJECT_STRUCTURE.md` — estructura del repo

**Contextos para tareas específicas**
- `docs/CONTEXTO_COMPLETO_DECISION_ENGINE_V2.md` — contexto completo Decision Engine v2
- `docs/CONTEXTO_TESTS_DECISIONES.md` — contexto para tests de decisiones

**Prompts reutilizables (tareas one-shot)**
- `prompts/` — prompts versionados para tareas recurrentes (dataset, fase 0, fixes)
- `docs/PROMPT_*.md` — prompts puntuales (auditoría, integración GB, eliminar tablas, etc.)

Si vas a tocar código relacionado con un componente, abre primero su contrato/boundary. Si encuentras inconsistencia entre código y doc, repórtalo antes de modificar.

---

## 6. Idioma

**Español es el idioma operativo del proyecto.**

- Conversación, análisis, explicaciones y respuestas: en español.
- Artefactos generados (specs, plans, tasks, checklists, análisis): en español.
- Comentarios nuevos en código y mensajes de commit: en español.
- Identificadores en código (variables, funciones, clases, tipos): en inglés (convención técnica estándar).
- Documentos canónicos existentes: respetar su idioma original (la mayoría está en español; no traducir al editar).

Aplica también a los skills de Spec Kit (`/speckit-*`): aunque los templates internos estén en inglés, los artefactos producidos para este proyecto deben estar en español.

<!-- SPECKIT START -->
For additional context about technologies to be used, project structure,
shell commands, and other important information, read the current plan
<!-- SPECKIT END -->
