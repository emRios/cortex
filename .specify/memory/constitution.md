<!-- Sync Impact Report
Version: 1.0.0 (Initial)
Ratification Date: 2026-05-06
Last Amendment Date: 2026-05-06
Status: Extracted from canonical architectural documents (CORTEX_ACUERDOS.md, GB_CONTRACT.md, FINAL_RUNTIME_DB_CONTRACT_PROPOSAL.md, RUNTIME_TURN_PATH_BOUNDARY.md)
-->

# Cortex Technical Constitution

## Purpose

This document captures the non-negotiable architectural principles, boundaries, and contracts that govern Cortex—the intelligence layer for GoldenBridge voice contact center decisions.

Cortex is **not standalone**. It adapts to GoldenBridge; GoldenBridge does not adapt to Cortex. All contracts with GoldenBridge are immutable and take precedence.

---

## Core Principles

### I. Immutable GoldenBridge Contracts

**No feature or architecture change may modify GoldenBridge interfaces or expected behavior.**

The two integration points are permanent:
1. **Intent Router** → `classify_intent()` adapter with `RouterResult` contract (signature, types, confidence threshold rules)
2. **Decision Engine** → `@decision_engine` state transition handler with `DecisionResult` contract (resolved, decision, strategy_prompt)

Both adapters are drop-in replacements that maintain backward compatibility. If a change would require GoldenBridge code modification, the change is out of scope.

---

### II. Three Planes of Execution (Strict Separation)

**Execution happens in three distinct planes. Data and logic must not bleed between planes.**

#### Plane 1: Release Time (Publish)
- When: Lasik publishes a campaign
- Who: `release_coordinator`, `cortex_runtime`, Lasik
- Activities: YAML validation, rule loading, runtime activation
- Database: Full read-write to schema 002 (runtime tables)
- No active calls

#### Plane 2: Boot/Reload Time (Activation)
- When: Server starts or new runtime version activates
- Who: `cortex_runtime`, snapshot loader
- Activities: Read runtime metadata, policies, mappings from DB; build in-memory snapshot; swap atomically
- Database: Read-only on all release tables
- Database: Read decision rules once
- After this moment: **PostgreSQL does not participate in the conversational turn**

#### Plane 3: Turn Time (Call Runtime)
- When: Each turn during each call
- Who: `DecisionEngineAdapter`, `DecisionEngine`
- Activities: Resolve intent, apply policy, execute rules
- Database: **ZERO queries** (except async decision_log writes)
- Memory: Snapshot is immutable for the session
- Frequency: Once per turn

**Invariant (RUNTIME_TURN_PATH_BOUNDARY.md):** The turn path must not depend on any reads introduced by the release coordinator. All data needed to resolve a turn comes from:
1. The snapshot in memory (loaded at boot/reload)
2. Session context pinned at call start

---

### III. Runtime Snapshot as Immutable Unit

**One call = One runtime version. One snapshot never changes during the call.**

The runtime snapshot is a single coherent data structure:

```python
RuntimeSnapshot(
    campaign_id: str
    runtime_version_id: int
    decision_rules_version: int
    ready_for_traffic: bool
    mode_by_state: dict[str, str]              # state → resolution_mode
    mapping_by_state: dict[tuple[str,str], str] # (state, router_intent) → engine_intent
)
```

**Rules:**
- Created once per campaign at boot/reload
- Pinned to one session/call from start to finish
- New publish → affects only new calls, not active calls
- No mixing of YAML versions, rule versions, or mapping versions within one call
- Swap is atomic; no partial updates during turn execution

---

### IV. Validation in Activation, Not in Turn

**All structural validation happens before `ready_for_traffic=true`. The turn path must not validate.**

Validation checklist (executed once per publish, not per turn):
1. YAML structure integrity
2. State catalog completeness (no dangling transitions)
3. Every `@decision_engine` state has at least one mapping
4. Every router_intent in mapping exists in the Router's actual classes
5. Every engine_intent mapped has at least one active rule in decision_rules
6. Router version, YAML version, and rules version form a valid combination

Outcome: `validation_report`, `validation_passed=true/false`

If validation fails → runtime stays draft/invalid → no activation → Lasik gets error → campaign does not activate.

**If validation passes → runtime becomes validated → can be activated with 100% confidence.**

---

### V. Database Domain Separation

**Data is partitioned by operational domain. Schema 001 (business logic) is independent from schema 002 (runtime translation).**

#### Schema 001: Decision Engine Domain (Manual, Pre-Campaign)
| Table | Owner | Mutation |
|---|---|---|
| `campaigns` | Setup | Manual |
| `decision_rules` | Analytics/Ops | Manual (insert new version, not update) |
| `decision_log` | Audit system | Async write during call |
| `response_templates` | Content | Manual |
| `objection_handlers` | Domain | Manual |
| `product_config` | Finance | Manual |

Must exist before publishing campaign. Created once, rarely changed.

#### Schema 002: Runtime Translation Domain (Computed, Per-Release)
| Table | Created By | Lifecycle |
|---|---|---|
| `runtime_version` | `cortex_runtime.prepare()` | draft → validated → active → retired |
| `campaign_state_resolution_policy` | Policy extraction from YAML | Immutable once validated |
| `campaign_intent_mapping` | Router→Engine mapping inference | Immutable once validated |
| `campaign_activation_registry` | Activation endpoint | Single pointer per campaign |
| `campaign_activation_history` | Audit system | Append-only |

Loaded into memory at boot. Never consulted during turn.

---

### VI. Derived Policies, Not Hardcoded

**Resolution modes (router_mapping, llm_extractor, llm_decision, terminal) are inferred from the YAML, not stored separately or hardcoded.**

Inference rule (single source of truth is YAML):

| YAML Property | Inferred Mode |
|---|---|
| `is_terminal: true` | `terminal` |
| Has `extract_fields` | `llm_extractor` |
| Any transition is `@decision_engine` | `router_mapping` |
| None of above | `llm_decision` |

Implementation: `_extract_policies()` in `cortex_runtime` derives all policies from YAML once per publish. Policies are then persisted and immutable.

**No separate `cortex:` section** in YAML needed. **Golden and Lasik are untouched.**

---

### VII. Intent Alignment: YAML is the Single Source of Truth

**The mapping `(state, router_intent) → engine_intent` comes from the YAML, not from a CSV or configuration table.**

Process:
1. Extract states and transitions from campaign YAML
2. For each `@decision_engine` transition, identify the transition name
3. Transition names match `router_intent` (language model output)
4. Map to corresponding `engine_intent` (operation model input)
5. Validate that each mapped engine_intent has active rules

Mapping compilation:
- Lives in memory: `mapping_by_state: dict[tuple[state, router_intent], engine_intent]`
- Destroyed on reload
- Revalidated on each campaign activation
- Source is pure: YAML + classifier classes + decision rules

---

### VIII. Release is Atomic, Not Incremental

**Activation is a pointer change, not a distributed edit.**

Activation flow:
1. Create `runtime_version` in `draft` status
2. Load policies and mappings
3. Execute full `validate_runtime_version()`
4. If pass → mark `validation_passed=true`
5. Atomic transaction:
   - Take `pg_advisory_xact_lock` on campaign_id
   - Update `campaign_activation_registry` to new runtime
   - Mark new runtime `status=active`
   - Mark previous runtime `status=retired`
   - Insert history row
6. Release lock

Consequences:
- No partial activations
- Rollback is reactivation of previous runtime (pointer change only)
- Nothing is deleted; everything is immutable and auditable
- Concurrent activations are serialized per campaign

---

### IX. Golden Bridge Failure Isolation

**If Golden succeeds and Cortex fails, Golden YAML remains materialized. Cortex failure does not trigger Golden rollback.**

Contract:
- Coordinator publishes to Golden first
- If Golden returns 200 → YAML is materialized and persistent
- Then Coordinator publishes to Cortex
- If Cortex fails → Coordinator returns error to Lasik → Lasik does not activate
- Golden YAML stays. Next publish can overwrite or retry on Cortex only.

This is accepted asymmetry. Golden is the source of YAML; Cortex is the executor.

---

### X. Adapter Fail-Safe Must Have Explicit Reason

**DecisionEngineAdapter must not silently fall back or guess when configuration is incomplete.**

Rules:
- If state mode is `router_mapping` and mapping is missing → return `resolved=false` with explicit reason `unmapped_router_intent`
- No implicit LLM fallback for missing mappings
- No discovery of runtime viability during the turn
- Every returned `AdapterResult` must explain why resolution failed (or succeeded)

This prevents configuration errors from being masked as feature flags.

---

### XI. Policy Must Have Observable Effect

**A persistence in DB must change actual turn behavior. Validate-then-ignore is not allowed.**

Explicit requirement:
- If a state has `resolution_mode=llm_extractor` persisted in DB, the turn must not try to use mapping
- If a state has `resolution_mode=terminal` persisted in DB, the turn must not try to resolve intent
- If a state has `resolution_mode=disabled` persisted in DB, the turn must return explicit disabled reason

These modes are not advisory. They must control execution. If they don't, the whole release contract fails.

---

## Architectural Constraints

### A. Router Catalog Validation in Code, Not DB

**The router intent catalog comes from the model itself, not from a separate DB table.**

Source of truth:
- Router model: `classifier.classes_` → the actual intents the model was trained on
- Validation at activation time: "Does every router_intent in mapping exist in classifier?"
- Passed as parameter to `cortex_runtime.prepare()`, not looked up from DB during turn

This avoids version drift between model and catalog.

---

### B. No Cascading Fallbacks

**If a state must use `router_mapping` and mapping fails, don't silently switch to LLM.**

Turn execution:
```python
mode = mode_by_state[state]

if mode == "router_mapping":
    engine_intent = mapping_by_state.get((state, router_intent))
    if not engine_intent:
        return AdapterResult(resolved=False, reason="unmapped_router_intent")
    return engine.resolve(campaign_id, state, engine_intent, ...)

if mode == "llm_extractor":
    return AdapterResult(resolved=False, reason="llm_extractor_required")
    # No try-mapping-first

if mode == "terminal":
    return AdapterResult(resolved=False, reason="terminal_state")
```

Rationale: Configuration errors must surface, not hide.

---

### C. Release Tables Never Read During Turn

**The following queries are explicitly prohibited in turn path:**
- `SELECT FROM campaign_activation_registry`
- `SELECT FROM runtime_version`
- `SELECT FROM campaign_state_resolution_policy`
- `SELECT FROM campaign_intent_mapping`
- Any query to discover `ready_for_traffic`, `decision_rules_version`, or `resolution_mode`

Prohibited equivalents:
- Repository lookup by state
- Runtime reconstruction per turn
- Mapping recalculation per turn
- Mode discovery by absence/presence of mapping

---

### D. Bootstrap and Reload Must Load Complete Contract

**Both bootstrap and reload must load the entire runtime contract as one unit.**

Bootstrap (at server start):
1. Read active `runtime_version` from `campaign_activation_registry`
2. Read `campaign_state_resolution_policy` for all states
3. Read `campaign_intent_mapping` for all mappings
4. Read `decision_rules` for active version
5. Build complete `RuntimeSnapshot`
6. Swap atomically into active variable

Reload (at new activation):
1. Same as bootstrap
2. No partial reload (reglas only, policies deferred)
3. Swap is atomic; no gradual replacement

This ensures `RuntimeSnapshot` is always coherent.

---

### E. Immutable Rules by Insert, Not Update

**Once a rule enters a published version, it is immutable. Changes are new inserts with new version.**

Rule lifecycle:
- Draft version: allow UPDATE for corrections before validation
- Validated version: INSERT only, no UPDATE
- Change needed: INSERT new row with `version + 1`, leave old row as-is
- Identity: `rule_pk` (technical), `rule_code` (human readable)
- Version: `version` column tracks the set version per campaign

Prevents silent changes to published behavior.

---

## Governance

### Amendment Process

1. **Recognize change is needed** → Document discrepancy or new requirement
2. **Propose revision** → Create pull request with updated principle + rationale
3. **Review against GoldenBridge contract** → Ensure no breaking changes to integration points
4. **Merge after approval** → Record version change and effective date
5. **Propagate to dependent docs** → Update CORTEX_ACUERDOS.md, contracts, implementation

### Version Strategy

- **MAJOR** (x.0.0): Boundary violations, contract breaks, removal of invariants
- **MINOR** (1.x.0): New principle added, domain expanded, stronger constraint added
- **PATCH** (1.0.x): Clarification, wording, examples, no semantic change

### Compliance Review

Every change to `release_coordinator`, `cortex_runtime`, or `DecisionEngineAdapter` must answer:

1. Does this change introduce a query to release tables during turn?
2. Does this change allow mixing runtime versions within one call?
3. Does this change defer validation from activation to turn time?
4. Does this change allow silent fallback instead of explicit failure reason?
5. Does this persisted policy actually affect turn behavior?

If any answer is "yes" and unplanned, the change violates this constitution.

---

## Canonical Reference Documents

These documents are authoritative and take precedence in case of conflict:

- `docs/CORTEX_ACUERDOS.md` — Architectural agreements and all contracts
- `docs/GB_CONTRACT.md` — GoldenBridge endpoint contract
- `docs/FINAL_RUNTIME_DB_CONTRACT_PROPOSAL.md` — Runtime DB model and constraints
- `docs/RUNTIME_TURN_PATH_BOUNDARY.md` — Turn execution boundary rules
- `docs/DECISION_ENGINE_INTEGRATION_BOUNDARY.md` — Adapter contract

If new session contradicts these, the documents have priority.

---

**Version**: 1.0.0 | **Ratified**: 2026-05-06 | **Last Amended**: 2026-05-06
