# Feature Specification: IntentClassifierAdapter

**Feature Branch**: `001-intent-classifier-adapter`  
**Created**: 2026-05-06  
**Status**: Draft  
**Source of Truth**: `docs/CORTEX_ACUERDOS.md` (Sección 3: Integración 1: Intent Router → classify_intent())

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 - GoldenBridge Calls Classifier as Drop-In Replacement (Priority: P1)

GoldenBridge invokes the intent classification adapter at the start of each turn. The adapter behaves exactly like the current IntentRouter, returning `RouterResult` with the same contract, so GB doesn't know it changed.

**Why this priority**: This is the core contract with GoldenBridge. Without this, the adapter cannot be deployed to production.

**Independent Test**: Can be fully tested by: 
1. Creating a `IntentClassifierAdapter` instance
2. Calling `classify_intent()` with valid transcript, state, transitions
3. Verifying `RouterResult` is returned with correct signature and types
4. Deploying to GoldenBridge without code changes in GB (drop-in replacement)

**Acceptance Scenarios**:

1. **Given** adapter is instantiated with a trained classifier model, **When** GoldenBridge calls `classify_intent(transcript="cliente paga todo", current_state="ESCUCHA_CLIENTE", transitions={...}, ...)`, **Then** adapter returns `RouterResult(intent="promesa_pago", confidence=0.92, latency_ms=X, extracted=None)`

2. **Given** transcript is empty string, **When** `classify_intent(transcript="", current_state="X", ...)` is called, **Then** adapter returns `RouterResult()` (all fields None/zero)

3. **Given** confidence is below threshold (default 0.7), **When** adapter classifies with confidence=0.65, **Then** `RouterResult.confidence=0.65` (adapter returns actual confidence; GoldenBridge decides threshold)

4. **Given** `extract_fields` is present in the call, **When** `classify_intent(..., extract_fields=[{...}])` is called, **Then** adapter returns `RouterResult` with empty/none `extracted` field (classifier cannot extract; LLM is required)

5. **Given** classifier returns extracted data (if implemented), **When** `classify_intent(...)` is called with extraction capability, **Then** `RouterResult.extracted` contains dict of extracted fields and is copied to `session.variables` in GB

---

### User Story 2 - Adapter is Truthy and Compliant with GB Integration Checks (Priority: P1)

GoldenBridge checks `if self.intent_router:` before calling the adapter. The adapter must be a truthy Python object.

**Why this priority**: Without truthiness, GoldenBridge's safety check fails and the adapter is never invoked.

**Independent Test**: Can be fully tested by:
1. Instantiating the adapter
2. Asserting `bool(adapter) is True` in Python
3. Verifying GoldenBridge code finds the adapter in `if self.intent_router:` checks

**Acceptance Scenarios**:

1. **Given** `IntentClassifierAdapter` instance, **When** evaluated in boolean context, **Then** it is truthy

---

### User Story 3 - Adapter Maintains RouterResult Contract Immutability (Priority: P1)

The `RouterResult` dataclass signature and all field names/types are immutable per GoldenBridge contract. Adapter must return exactly this contract.

**Why this priority**: GoldenBridge depends on this structure. Any change breaks GB and violates Constitution Principle I (Immutable GoldenBridge Contracts).

**Independent Test**: Can be fully tested by:
1. Running adapter
2. Inspecting returned `RouterResult` object
3. Asserting fields match exact contract: `intent: Optional[str]`, `transition: Optional[str]`, `confidence: float`, `extracted: Optional[Dict[str, Any]]`, `latency_ms: float`

**Acceptance Scenarios**:

1. **Given** adapter runs classification, **When** it returns `RouterResult`, **Then** all fields exist with correct types and no new fields are added

2. **Given** `RouterResult` is returned, **When** GoldenBridge accesses `result.confidence`, **Then** value is a float (never None, never string)

---

### User Story 4 - Adapter Signature Matches GoldenBridge Expectation (Priority: P1)

The `classify_intent()` method must have exactly this signature (from CORTEX_ACUERDOS.md):

```python
async def classify_intent(
    self,
    transcript: str,
    current_state: str,
    transitions: Dict[str, str],
    state_objective: str = "",
    agent_last_message: str = "",
    system_prompt_modifier: str = "",
    extract_fields: Optional[List[Dict[str, Any]]] = None,
    intent_descriptions: Optional[Dict[str, str]] = None,
) -> RouterResult
```

**Why this priority**: If signature changes, GoldenBridge cannot call the method.

**Independent Test**: Can be fully tested by:
1. Inspecting method signature with `inspect.signature()`
2. Verifying all parameters match (name, type, default value)
3. Calling with each parameter combination and verifying no TypeError

**Acceptance Scenarios**:

1. **Given** `IntentClassifierAdapter.classify_intent` exists, **When** inspected, **Then** it has exactly 9 parameters (self + 8 named params) with correct defaults

2. **Given** method is async, **When** called, **Then** it returns an awaitable and resolves to `RouterResult`

---

### Edge Cases

- What happens when transcript contains non-ASCII characters? (handled by classifier; adapter passes through)
- What happens when `transitions` dict is empty? (adapter still classifies intent; GoldenBridge logic determines next state)
- What happens when state is unknown to classifier? (adapter classifies based on transcript; state is context, not blocker)
- What happens if classifier model is not loaded? (adapter raises exception; GoldenBridge can choose to skip/fallback)
- What happens if classifier classifies an intent not in current state's transitions? (adapter returns the intent; GoldenBridge applies confidence threshold and flow logic)

---

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Adapter MUST accept `classify_intent()` calls with signature matching GoldenBridge contract (9 params: transcript, current_state, transitions, state_objective, agent_last_message, system_prompt_modifier, extract_fields, intent_descriptions)

- **FR-002**: Adapter MUST return `RouterResult` dataclass with fields: `intent` (Optional[str]), `transition` (Optional[str]), `confidence` (float), `extracted` (Optional[Dict[str, Any]]), `latency_ms` (float)

- **FR-003**: Adapter MUST return empty `RouterResult()` when transcript is empty string or None

- **FR-004**: Adapter MUST measure and populate `latency_ms` with actual classification time in milliseconds

- **FR-005**: Adapter MUST use trained classifier model to predict intent from transcript

- **FR-006**: Adapter MUST populate `confidence` field with classifier's confidence score (0.0 to 1.0)

- **FR-007**: Adapter MUST populate `intent` field with classifier's predicted intent label

- **FR-008**: Adapter MUST return `extracted=None` when `extract_fields` parameter is provided (extraction is LLM responsibility, not classifier)

- **FR-009**: Adapter MUST NOT modify `transitions` parameter; it is context only

- **FR-010**: Adapter MUST be instantiable and truthy for GoldenBridge `if self.intent_router:` checks

- **FR-011**: Adapter MUST NOT require changes to GoldenBridge code (drop-in replacement property)

- **FR-012**: Adapter MUST be async-compatible (`async def classify_intent`)

### Key Entities

- **RouterResult**: Immutable return contract (dataclass) with 5 fields (intent, transition, confidence, extracted, latency_ms)
- **Classifier Model**: Trained intent classification model (source: docs/CORTEX_ACUERDOS.md Sección 15 - 30 consolidated intents)
- **Adapter Instance**: The `IntentClassifierAdapter` class itself

---

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Adapter is deployed to production and called by GoldenBridge without code changes to GoldenBridge

- **SC-002**: Classification latency is sub-100ms p95 (measurable via `latency_ms` field)

- **SC-003**: Adapter returns valid `RouterResult` for 100% of calls (no unhandled exceptions)

- **SC-004**: Confidence scores from classifier are calibrated (0.0-1.0 range) and usable by GoldenBridge's threshold logic

- **SC-005**: Empty transcript returns empty `RouterResult()` consistently

- **SC-006**: Adapter classification accuracy matches or exceeds baseline intent router accuracy on test dataset

---

## Assumptions

- **Classifier Model is Pre-Trained**: A trained classifier model with 30 consolidated intents is available and loaded into memory (docs/CORTEX_ACUERDOS.md Sección 15)

- **GoldenBridge Instantiation**: GoldenBridge code is modified only at instantiation (~10 lines in main.py per Acuerdos Sección 11 Fase 1) to create `IntentClassifierAdapter` instead of `IntentRouter`

- **Confidence Threshold Behavior**: GoldenBridge applies its own confidence threshold (default 0.7 per Acuerdos) after receiving adapter's confidence score; adapter does not apply threshold

- **Transition Context is Informational**: The `transitions` parameter provides context but does not constrain the adapter's prediction; adapter can return intents not in the transitions dict

- **State Objective and Agent Message are Optional Context**: These parameters may be empty; adapter must function without them

- **Extract Fields Signals LLM Requirement**: When `extract_fields` is present, adapter returns `extracted=None` (no extraction at classifier level); GoldenBridge knows to use LLM extractor instead

- **No Intent Alias Resolution**: Adapter returns raw classifier output; no mapping or alias resolution at adapter level (mapping happens later in Decision Engine, per Acuerdos Sección 4)

- **Async Compatibility**: Adapter integrates into GoldenBridge's async event loop; adapter implementation supports async/await

---

## Conflicts Detected

### No Conflicts with Canonical References

- **CORTEX_ACUERDOS.md**: Specification is faithful derivative of Sección 3 (Integraciones) + Sección 11 (Fases). ✅
- **.specify/memory/constitution.md**: Respects Principio I (contratos inmutables GB) and Principio X (fallback explícito, no silencioso). ✅
- **docs/GB_CONTRACT.md**: GoldenBridge contract is about Coordinator endpoints, not Intent Router integration. No conflict. ✅

### Potential Conflicts Requiring Clarification

- **docs/PROMPT_INTEGRACION_GB.md**: [NEEDS REVIEW] User mentioned "Prompt en `docs/PROMPT_INTEGRACION_GB.md`" for IntentClassifierAdapter implementation. This prompt should be reviewed to ensure it aligns with this spec and Acuerdos. If prompt contains contradictory requirements, Acuerdos prevails.

- **Current Intent Router Code**: [NEEDS REVIEW] The legacy `IntentRouter` class in code may have additional features or assumptions not listed in contract. This spec should be validated against actual codebase to identify drift.

---

## Notes for Planning Phase

1. **Constitution Compliance**: This spec is derived from Acuerdos and Constitution. Planning must ensure:
   - No DB queries during turn (Constitution Principle II, Plane 3)
   - Adapter respects snapshot lifetime (Constitution Principle III)
   - No silent fallbacks (Constitution Principle X)

2. **Integration Boundary**: This adapter is **Integración 1** only. Decision Engine integration (**Integración 2**, `@decision_engine` handler) is a separate feature.

3. **Phase Staging**: Acuerdos defines Fase 1 as "Intent Router only" - Decision Engine comes in Fase 2. This spec covers Fase 1 adapter.

4. **Test Strategy**: FR and acceptance scenarios above are integration-level tests. Unit tests for classifier behavior are out of scope (classifier is pre-trained, tested separately).

5. **Deployment Gate**: Adapter must pass all FR + SC before GB instantiation change (the ~10-line GB main.py change).
