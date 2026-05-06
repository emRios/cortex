# Tasks: IntentClassifierAdapter

**Input**: Design documents from `/specs/001-intent-classifier-adapter/`
**Prerequisites**: plan.md (required), spec.md (required for user stories), contracts/classifier-contract.md, research.md, quickstart.md

**Tests**: Test tasks are INCLUDED as these are critical integration requirements per Constitution Principle I (Immutable GB Contracts).

**Organization**: Tasks are grouped by user story (US1–US4, all Priority P1) to enable independent implementation and validation.

---

## Format: `[ID] [P?] [Story] Description`

- **[P]**: Can run in parallel (different files, no dependencies)
- **[Story]**: Which user story this task belongs to (e.g., US1, US2, US3, US4)
- Include exact file paths in descriptions
- All file paths relative to repository root

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: Project initialization and test framework setup

- [X] T001 Create src/intent_classifier_adapter.py module with docstring explaining adapter purpose
- [X] T002 Create tests/test_intent_classifier_adapter.py with pytest fixtures for trained classifier
- [X] T003 [P] Add import statements and dependencies to src/intent_classifier_adapter.py
- [X] T004 [P] Configure pytest-asyncio plugin and async test infrastructure in pyproject.toml (ya configurado: asyncio_mode="auto", pythonpath=["src","."])

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: Core data structures and contract definitions

**⚠️ CRITICAL**: No user story implementation can begin until this phase is complete

- [X] T005 Define RouterResult dataclass in src/intent_classifier_adapter.py with exact signature: intent, transition, confidence, extracted, latency_ms (frozen=True)
- [X] T006 Add RouterResult type validation (confidence: float, latency_ms: float, frozen immutability)
- [X] T007 Define adapter class skeleton in src/intent_classifier_adapter.py with __init__ and classify_intent signatures
- [X] T008 Load IntentClassifier from src/intent_router/classifier.py and validate import path

**Checkpoint**: Data structures ready - user story implementation can now begin

---

## Phase 3: User Story 1 - Drop-In Replacement with Core Classification (Priority: P1) 🎯 MVP

**Goal**: IntentClassifierAdapter acts as drop-in replacement for IntentRouter, accepting transcript and returning RouterResult with classified intent

**Independent Test**: Create adapter instance, call classify_intent() with transcript, verify RouterResult fields populated correctly

### Tests for User Story 1

> **NOTE: Write these tests FIRST, ensure they FAIL before implementation**

- [X] T009 [P] [US1] Write contract test for method signature in tests/test_intent_classifier_adapter.py (9 params, async, returns RouterResult)
- [X] T010 [P] [US1] Write test for basic classification in tests/test_intent_classifier_adapter.py (classify_intent with valid transcript → intent + confidence populated)
- [X] T011 [P] [US1] Write test for empty transcript handling in tests/test_intent_classifier_adapter.py (transcript="" → empty RouterResult)
- [X] T012 [P] [US1] Write test for latency_ms measurement in tests/test_intent_classifier_adapter.py (latency_ms > 0 for valid transcript)
- [X] T013 [P] [US1] Write test for confidence range validation in tests/test_intent_classifier_adapter.py (confidence ∈ [0.0, 1.0])
- [X] T014 [P] [US1] Write test for extract_fields parameter in tests/test_intent_classifier_adapter.py (pass extract_fields=[{'name': 'x'}] → result.extracted is None per FR-008)

### Implementation for User Story 1

- [X] T015 [US1] Implement __init__(classifier_dir, threshold, margin) in src/intent_classifier_adapter.py: load IntentClassifier from directory, validate files exist
- [X] T016 [US1] Implement __init__ exception handling in src/intent_classifier_adapter.py: raise FileNotFoundError if model files missing, RuntimeError if ONNX session fails (excepciones nativas propagan; no envoltura per Principio X)
- [X] T017 [US1] Implement __init__ structlog logging in src/intent_classifier_adapter.py: log model_load_started and model_load_success with classifier intent count
- [X] T018 [US1] Implement classify_intent() method signature in src/intent_classifier_adapter.py: async def with 9 parameters matching spec.md exactly
- [X] T019 [US1] Implement empty transcript validation in src/intent_classifier_adapter.py: if transcript in ("", None) return RouterResult()
- [X] T020 [US1] Implement classification logic in src/intent_classifier_adapter.py: call self.classifier.predict(transcript) and capture ClassificationResult
- [X] T021 [US1] Implement latency measurement in src/intent_classifier_adapter.py: use time.monotonic() to measure total classify_intent() time in milliseconds
- [X] T022 [US1] Implement RouterResult population in src/intent_classifier_adapter.py: map ClassificationResult → RouterResult with intent, confidence (softmax [0.0, 1.0]), latency_ms, transition=None, extracted=None
- [X] T023 [US1] Run all User Story 1 tests and verify PASS: pytest tests/test_intent_classifier_adapter.py -v → 6/6 PASS

### FR-013 Regression Coverage (added during US1 completion)

- [X] T024 [P] [US1] Write test for FR-013 FileNotFoundError propagation in tests/test_intent_classifier_adapter.py: mock IntentClassifier.side_effect = FileNotFoundError → adapter `__init__` propaga sin envolver. **Nota**: FR-013 explicit regression coverage — added during US1 completion.
- [X] T025 [P] [US1] Write test for FR-013 RuntimeError propagation in tests/test_intent_classifier_adapter.py: mock IntentClassifier.side_effect = RuntimeError → adapter `__init__` propaga sin envolver. **Nota**: FR-013 explicit regression coverage — added during US1 completion.

**Checkpoint**: User Story 1 complete - adapter classifies intents, measures latency, propaga excepciones de carga (8/8 tests PASS)

---

## Phase 4: User Story 2 - Truthy Adapter (Priority: P1)

**Goal**: Adapter instance is truthy so GoldenBridge can check `if self.intent_router:` before calling

**Independent Test**: Instantiate adapter, assert bool(adapter) is True

### Tests for User Story 2

- [X] T026 [US2] Write test for adapter truthiness in tests/test_intent_classifier_adapter.py (bool(adapter) == True after successful __init__)
- [X] T027 [US2] Write test for adapter in boolean context in tests/test_intent_classifier_adapter.py (if adapter: passes without exception)

### Implementation for User Story 2

- [X] T028 [US2] Implement __bool__() method in IntentClassifierAdapter class in src/intent_classifier_adapter.py: return True. **Nota**: defensa en profundidad — Python objetos custom son truthy por default; `__bool__` explícito blinda contra `__len__` futuro accidental.
- [X] T029 [US2] Add docstring to __bool__() explaining contract with GoldenBridge safety check
- [X] T030 [US2] Run User Story 2 tests and verify PASS: pytest tests/test_intent_classifier_adapter.py -v → 10/10 PASS

**Checkpoint**: User Story 2 complete - adapter passes truthiness check

---

## Phase 5: User Story 3 - RouterResult Contract Immutability (Priority: P1)

**Goal**: RouterResult dataclass is immutable (frozen=True) and has exact 5-field signature per Constitution Principle I

**Independent Test**: Verify RouterResult cannot be modified after creation and has correct field types

### Tests for User Story 3

- [X] T031 [P] [US3] Write test for RouterResult immutability in tests/test_intent_classifier_adapter.py (frozen=True prevents field assignment)
- [X] T032 [P] [US3] Write test for RouterResult field types in tests/test_intent_classifier_adapter.py (intent: Optional[str], transition: Optional[str], confidence: float, extracted: Optional[Dict], latency_ms: float)
- [X] T033 [P] [US3] Write test for RouterResult no extra fields in tests/test_intent_classifier_adapter.py (exactly 5 fields, no additions)
- [X] T034 [P] [US3] Write test for empty RouterResult defaults in tests/test_intent_classifier_adapter.py (RouterResult() has all defaults: intent=None, transition=None, confidence=0.0, extracted=None, latency_ms=0.0)
- [X] T035 [P] [US3] Write test for transitions dict immutability in tests/test_intent_classifier_adapter.py (verify classify_intent() does NOT mutate transitions dict passed as parameter per FR-009)

### Implementation for User Story 3

- [X] T036 [US3] Verify RouterResult dataclass frozen=True in src/intent_classifier_adapter.py (T031 verifica behavior; ya implementado desde Phase 2)
- [X] T037 [US3] Verify all RouterResult field defaults match spec in src/intent_classifier_adapter.py (T034 verifica behavior; ya implementado desde Phase 2)
- [X] T038 [US3] Add comprehensive docstring to RouterResult in src/intent_classifier_adapter.py documenting each field's semantic meaning and immutability guarantee (expandido con Constitution Principio I, versión del contrato, referencias a FRs)
- [X] T039 [US3] Run User Story 3 tests and verify PASS: pytest tests/test_intent_classifier_adapter.py -v → 15/15 PASS

**Checkpoint**: User Story 3 complete - RouterResult contract is immutable and exact

---

## Phase 6: User Story 4 - Method Signature Exactness (Priority: P1)

**Goal**: classify_intent() method has exactly the signature defined in spec.md Section 4, ensuring GB can call it without TypeError

**Independent Test**: Verify method signature with inspect.signature() and call with various parameter combinations

### Tests for User Story 4

- [X] T040 [P] [US4] Write test for method existence in tests/test_intent_classifier_adapter.py (classify_intent method exists on adapter instance)
- [X] T041 [P] [US4] Write test for exact parameter count in tests/test_intent_classifier_adapter.py (9 total parameters: self + 8 named)
- [X] T042 [P] [US4] Write test for parameter names in tests/test_intent_classifier_adapter.py (transcript, current_state, transitions, state_objective, agent_last_message, system_prompt_modifier, extract_fields, intent_descriptions)
- [X] T043 [P] [US4] Write test for parameter defaults in tests/test_intent_classifier_adapter.py (all optional except transcript, current_state, transitions)
- [X] T044 [P] [US4] Write test for async method in tests/test_intent_classifier_adapter.py (classify_intent is coroutine, awaitable)
- [X] T045 [P] [US4] Write test for return type in tests/test_intent_classifier_adapter.py (returns RouterResult, not any other type)
- [X] T046 [P] [US4] Write test for parameter combinations in tests/test_intent_classifier_adapter.py (call with all positional, all keyword, mixed - no TypeError)

### Implementation for User Story 4

- [X] T047 [US4] Verify classify_intent() method signature in src/intent_classifier_adapter.py matches spec.md line 79-89 exactly (cubierto por T041-T045 automáticos)
- [X] T048 [US4] Verify all parameters are documented in docstring with type hints and defaults (docstring comprehensivo agregado)
- [X] T049 [US4] Add integration note to docstring explaining ignored parameters (current_state, transitions, state_objective, agent_last_message, system_prompt_modifier, intent_descriptions) per contract
- [X] T050 [US4] Add docstring note on extract_fields semantic: if present, extracted field is None (no extraction at classifier level)
- [X] T051 [US4] Run User Story 4 tests and verify PASS: pytest tests/test_intent_classifier_adapter.py -v → 22/22 PASS

**Checkpoint**: User Story 4 complete - method signature is exact and callable by GB

---

## Phase 7: Validation & Cross-Cutting Concerns

**Purpose**: Contract validation, edge cases, and documentation

### Contract & Integration Validation

- [X] T052 [P] Verify contract compliance: IntentClassifierAdapter accepts classifier_dir parameter matching quickstart.md usage (verificado: signature `__init__(classifier_dir, threshold, margin)` match con quickstart.md L32-36)
- [X] T053 [P] Verify invariant: "if __init__() returns, classifier guaranteed loaded" in src/intent_classifier_adapter.py docstring (verificado: docstring de IntentClassifierAdapter contiene la invariante literal)
- [X] T054 [P] Verify FR-014 (no runtime validation): Inspect classify_intent() implementation to confirm no model availability checks during turn execution (cubierto por test automático `test_fr014_no_runtime_model_validation_in_classify_intent` que escanea source de classify_intent en busca de patterns prohibidos)

> **Removed during US1 completion**: las antiguas tareas de "Verify error propagation: FileNotFoundError" y "Verify exception handling: RuntimeError" fueron **eliminadas como redundantes** porque ahora están cubiertas por **T024 y T025** (tests automáticos de pytest que verifican propagación efectiva, no inspección manual).

### Edge Case Testing

- [X] T055 [P] [US1] Write test for non-ASCII transcript in tests/test_intent_classifier_adapter.py (classifier handles Unicode, adapter passes through)
- [X] T056 [P] [US1] Write test for very long transcript in tests/test_intent_classifier_adapter.py (no crashes, latency captured)
- [X] T057 [P] [US1] Write test for low confidence classification in tests/test_intent_classifier_adapter.py (confidence < 0.7 still returned correctly for GB to apply threshold)
- [X] T058 [P] [US1] Write test for confidence exactly 0.0 and 1.0 in tests/test_intent_classifier_adapter.py (boundary cases in [0.0, 1.0] range — parametrizado con 2 casos)

### Documentation & Deployment

- [X] T059 Validate quickstart.md deployment example works: copy code block from quickstart.md lines 32-36 and verify it instantiates correctly (verificado end-to-end: instantiation + classify_intent → RouterResult con intent='promesa_pago', confidence=0.92)
- [X] T060 Run full test suite: pytest tests/test_intent_classifier_adapter.py -v --cov=intent_classifier_adapter --cov-report=term-missing → **28/28 PASS, 100% coverage (31/31 statements)**

### Final Checklist

- [X] T061 [P] Verify all FRs implemented: FR-001 through FR-014 (14/14 cubiertos por tests automáticos — ver tabla en reporte)
- [X] T062 [P] Verify all SCs measured: SC-002 (latency_ms), SC-003 (100% valid RouterResult — 28/28 PASS), SC-004 (confidence calibrado), SC-005 (empty transcript handled). SC-001 (deployed) y SC-006 (accuracy) son operacionales/bloqueadas.
- [X] T063 [P] Verify Constitution Principles: I (RouterResult frozen + 5 campos), II (cero DB queries en turno), IV (validación solo en __init__), X (T024+T025 garantizan propagación)
- [X] T064 [P] Verify code style matches rest of project: comparado contra src/intent_router/classifier.py — consistente (`from __future__ import annotations`, type hints, structlog, docstrings en español, imports ordenados stdlib→3rd→local)
- [X] T065 Review implementation against classifier-contract.md: signature, raises, garantías y campos de RouterResult coinciden línea por línea con el contrato

**Checkpoint**: All tests pass, contract verified, ready for GoldenBridge integration

---

## Dependencies & Execution Order

### Phase Dependencies

- **Setup (Phase 1)**: No dependencies - can start immediately
- **Foundational (Phase 2)**: Depends on Setup completion - **BLOCKS all user stories**
- **User Stories 1–4 (Phase 3–6)**: All depend on Foundational (Phase 2) completion
  - All four user stories can run **in parallel** (different focus areas, no code conflicts)
  - Or sequentially in order US1 → US2 → US3 → US4
- **Validation & Cross-Cutting (Phase 7)**: Depends on all user stories completion

### User Story Dependencies

- **US1 (Drop-In Replacement)**: Foundational phase only → no US dependencies
- **US2 (Truthy Adapter)**: Foundational phase only → no US dependencies
- **US3 (RouterResult Immutability)**: Foundational phase only → no US dependencies
- **US4 (Method Signature)**: Foundational phase only → no US dependencies

**All user stories can be implemented in parallel once Foundational phase completes.**

### Within Each User Story

- Write tests FIRST (T009–T014, T024–T025, T026–T027, T031–T035, T040–T046)
- Verify tests FAIL before implementing
- Then implement features (T015–T022, T028–T029, T036–T038, T047–T050)
- Run user story tests to verify PASS

---

## Parallel Opportunities

### Phase 1 (Setup)
- T003, T004 can run in parallel (different configuration files)

### Phase 2 (Foundational)
- T005, T006, T007, T008 are sequential (each builds on previous)

### Phase 3 (US1 - Main Feature + FR-013 Regression)
- **Tests parallel**: T009–T014, T024, T025 can write in parallel (different test functions)
- **Implementation sequential**: T015→T016→T017→T018→T019→T020→T021→T022 (each depends on prior setup)

### Phase 4 (US2 - Truthiness)
- **Tests parallel**: T026, T027 can write in parallel
- **Implementation sequential**: T028→T029

### Phase 5 (US3 - Immutability)
- **Tests parallel**: T031, T032, T033, T034, T035 can write in parallel
- **Implementation sequential**: T036→T037→T038

### Phase 6 (US4 - Signature)
- **Tests parallel**: T040–T046 can write in parallel
- **Implementation sequential**: T047→T048→T049→T050

### Phase 7 (Validation)
- **Verification parallel**: T052–T054 (different verification concerns)
- **Edge case testing parallel**: T055–T058 (different test cases)
- **Documentation parallel**: T059–T060 (different docs)
- **Final checks parallel**: T061–T065 (independent checks)

### Optimal Parallel Team Strategy

**Single developer** → Sequential: Phase 1 → 2 → 3 → 4 → 5 → 6 → 7

**Two developers**:
1. Phase 1 (Setup) - both
2. Phase 2 (Foundational) - both
3. Phase 3 (US1) - Dev A writes tests T009–T014, T024, T025; Dev B implements T015–T022 (tests first!)
4. Phase 4–6 (US2–US4) - Dev A & B divide: one per two stories
5. Phase 7 (Validation) - both

**Three developers**:
1. Phase 1–2 (Setup + Foundational) - all
2. Phase 3 (US1) - Dev A (tests + implementation)
3. Phase 4 (US2) - Dev B (tests + implementation)
4. Phase 5 (US3) - Dev C (tests + implementation)
5. Phase 6 (US4) - rotate or split
6. Phase 7 (Validation) - all together

---

## Implementation Strategy

### MVP First (User Story 1 Only) ⭐ RECOMMENDED

1. Complete Phase 1: Setup (T001–T004) → **~15 min**
2. Complete Phase 2: Foundational (T005–T008) → **~30 min**
3. Complete Phase 3: US1 (T009–T025) → **~3 hours**
   - Write tests first: T009–T014 → **~45 min** (should FAIL)
   - Implement: T015–T022 → **~1.5 hours** (tests PASS)
   - Verify: T023 → **~15 min**
   - FR-013 regression: T024–T025 → **~30 min**
4. **STOP AND VALIDATE**: Run Phase 3 tests, verify US1 independently works
5. **Optional validation pass**: Run Phase 7 T052–T054 (contract checks)
6. **READY FOR GB INTEGRATION**: US1 alone is deployable MVP

**Total time for MVP: ~3.5–4 hours depending on team size**

### Incremental Delivery (All User Stories)

1. Complete MVP above
2. Add US2 (Phase 4: T026–T030) → **~45 min**
3. Add US3 (Phase 5: T031–T039) → **~45 min**
4. Add US4 (Phase 6: T040–T051) → **~1 hour**
5. Final validation (Phase 7) → **~1.5 hours**

**Total time for complete feature: ~6–7 hours**

### Testing First (TDD) - Emphasis on Contract Validation

The spec.md explicitly mentions "Independent Test" sections for each user story. Use these:

1. Write all US1 tests (T009–T014) and run → all FAIL
2. Implement US1 (T015–T022) until tests PASS
3. Add FR-013 regression coverage (T024–T025) → tests PASS
4. Repeat for US2, US3, US4
5. Phase 7 validation tests verify edge cases and contract guarantees

---

## Notes

- **[P] tasks** = different files, no synchronization needed
- **[Story] label** = US1, US2, US3, US4 map exactly to spec.md User Stories
- **Each user story is independently completable** and can be tested before moving to the next
- **Tests must FAIL before implementation** (write tests first, then make them pass)
- **Commit after each phase** or logical group (e.g., after T004, after T025, after T030, etc.)
- **Stop at any checkpoint** to validate story independently before proceeding
- **Constitution Principles** must be verified:
  - Principle I: RouterResult contract is immutable (frozen=True) - Phase 5 validates
  - Principle II: No DB queries in turn - Phase 3–4 verify (call only classifier.predict())
  - Principle IV: Validation in activation (Phase 3 T015–T017) not in turn (no validation in T018–T022)
  - Principle X: Exception propagates (Phase 3 T024–T025 are explicit regression tests) - no silent fallback
- **No invented requirements**: All tasks derive from spec.md, plan.md, contracts/classifier-contract.md, or research.md
