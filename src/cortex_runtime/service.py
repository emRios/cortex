from __future__ import annotations

from datetime import timezone
from typing import TYPE_CHECKING, Any

from cortex_runtime.errors import RuntimeValidationError
from cortex_runtime.schemas import RuntimePrepareRequest
from intent_router_lite.lexicon import (
    AFIRMA,
    BASE_LEXICON,
    NIEGA,
    _apply_overrides,
    canonical_json,
    normalize,
)

if TYPE_CHECKING:
    from cortex_runtime.repository import RuntimeRepository

# Diseño DISENO_LEXICO_DINAMICO_POR_CAMPANA §9: backends válidos y versiones
# de formato del léxico soportadas por este runtime.
_VALID_INTENT_BACKENDS = frozenset({"gotenks", "cortex_heavy", "cortex_lite"})
_SUPPORTED_LEXICON_SCHEMA_VERSIONS = frozenset({1})

class RuntimeService:
    def __init__(
        self,
        repository: "RuntimeRepository",
        valid_router_intents: set[str] | frozenset[str],
    ):
        if not valid_router_intents:
            raise ValueError(
                "valid_router_intents must be a non-empty set of router intent names"
            )
        self._repo = repository
        self._valid_router_intents = frozenset(valid_router_intents)

    async def prepare(self, request: RuntimePrepareRequest) -> dict[str, Any]:
        import hashlib
        actual_sha = hashlib.sha256(
            request.yaml_blob.encode("utf-8")
        ).hexdigest()
        if actual_sha != request.yaml_sha256:
            raise RuntimeValidationError({
                "status": "invalid",
                "errors": [{
                    "code": "yaml_sha256_mismatch",
                    "expected": request.yaml_sha256,
                    "actual": actual_sha,
                }],
                "warnings": [],
            })

        existing = await self._repo.fetch_by_release_id(request.release_id)
        if existing:
            report = existing["validation_report"] or {}
            if not existing["validation_passed"]:
                raise RuntimeValidationError(report)
            return {
                "runtime_version_token": str(existing["runtime_version_id"]),
                "runtime_version_id": existing["runtime_version_id"],
                "yaml_sha256": existing["yaml_sha256"],
                "validation_report": report,
            }

        descriptor = request.descriptor or _descriptor_from_yaml(request.yaml_blob)
        states = _extract_states(descriptor)
        transitions = _extract_transitions(descriptor)
        dynamic_transitions = _extract_dynamic_transitions(descriptor)
        policies = _extract_policies(descriptor, states)
        mappings, incomplete_mappings = _extract_mappings(descriptor)
        router_intents = {m["router_intent"] for m in mappings}
        cortex_runtime = _extract_cortex_runtime(descriptor)
        # Se persiste el bloque normalizado + content_sha256 (identidad del
        # contenido del léxico, mismo cálculo que compile_lexicon) en el
        # descriptor versionado — auditoría y rollback (§9).
        descriptor["cortex_runtime"] = {
            **cortex_runtime,
            "content_sha256": hashlib.sha256(
                canonical_json(cortex_runtime["lexicon"]).encode("utf-8")
            ).hexdigest(),
        }

        report = await self._validate(
            request=request,
            descriptor=descriptor,
            states=states,
            transitions=transitions,
            dynamic_transitions=dynamic_transitions,
            policies=policies,
            mappings=mappings,
            incomplete_mappings=incomplete_mappings,
            router_intents=router_intents,
            cortex_runtime=cortex_runtime,
        )
        validation_passed = report["status"] == "valid"
        row = await self._repo.prepare_runtime(
            release_id=request.release_id,
            campaign_id=request.campaign_id,
            yaml_blob=request.yaml_blob,
            yaml_sha256=request.yaml_sha256,
            descriptor=descriptor,
            renderer_version=request.renderer_version,
            decision_rules_version=request.decision_rules_version_ref,
            actor=request.actor,
            validation_report=report,
            validation_passed=validation_passed,
            policies=policies,
            mappings=mappings,
        )
        if not validation_passed:
            raise RuntimeValidationError(report)
        return {
            "runtime_version_token": str(row["runtime_version_id"]),
            "runtime_version_id": row["runtime_version_id"],
            "yaml_sha256": row["yaml_sha256"],
            "validation_report": report,
        }

    async def activate(self, token: str, release_id: str) -> dict[str, Any]:
        row, previous_id, previous_release_id, previous_yaml_sha256 = (
            await self._repo.activate(token, release_id)
        )
        return {
            "runtime_version_id": row["runtime_version_id"],
            "activated_at": _iso(row["activated_at"]),
            "previous_runtime_version_id": previous_id,
            "previous_release_id": previous_release_id,
            "previous_yaml_sha256": previous_yaml_sha256,
        }

    async def rollback(
        self,
        *,
        campaign_id: str,
        release_id: str,
        expected_runtime_version_id: int | None = None,
        to_runtime_version_id: int | None = None,
    ) -> dict[str, Any]:
        target_id = await self._repo.rollback(
            campaign_id=campaign_id,
            expected_runtime_version_id=expected_runtime_version_id,
            to_runtime_version_id=to_runtime_version_id,
        )
        return {
            "rolled_back_to_runtime_version_id": target_id,
            "activated_at": None,
        }

    async def set_traffic(
        self,
        campaign_id: str,
        release_id: str,
        enabled: bool,
    ) -> dict[str, Any]:
        row = await self._repo.set_traffic(campaign_id, release_id, enabled)
        return {
            "ready_for_traffic": row["ready_for_traffic"],
            "set_at": _iso(row["activated_at"]),
        }

    async def discard_prepared(self, release_id: str) -> None:
        row = await self._repo.fetch_by_release_id(release_id)
        if row is None:
            return
        if row["status"] not in ("validated", "draft"):
            return
        await self._repo.mark_invalid(
            release_id=release_id,
            reason="cancelled",
        )

    async def get_active(self, campaign_id: str) -> dict[str, Any] | None:
        row = await self._repo.get_active(campaign_id)
        if not row:
            return None
        return {
            "campaign_id": row["campaign_id"],
            "runtime_version_id": row["runtime_version_id"],
            "release_id": row["release_id"],
            "yaml_sha256": row["yaml_sha256"],
            "yaml_blob": row["yaml_blob"],
            "ready_for_traffic": row["ready_for_traffic"],
            "activated_at": _iso(row["activated_at"]),
        }

    async def list_active(self) -> list[dict[str, Any]]:
        rows = await self._repo.list_active()
        return [
            {
                "campaign_id": row["campaign_id"],
                "runtime_version_id": row["runtime_version_id"],
                "release_id": row["release_id"],
                "yaml_sha256": row["yaml_sha256"],
                "ready_for_traffic": row["ready_for_traffic"],
                "activated_at": _iso(row["activated_at"]),
            }
            for row in rows
        ]

    async def _validate(
        self,
        *,
        request: RuntimePrepareRequest,
        descriptor: dict[str, Any],
        states: list[dict[str, Any]],
        transitions: list[dict[str, Any]],
        dynamic_transitions: list[dict[str, Any]],
        policies: list[dict[str, Any]],
        mappings: list[dict[str, Any]],
        incomplete_mappings: list[dict[str, Any]],
        router_intents: set[str],
        cortex_runtime: dict[str, Any],
    ) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        for item in incomplete_mappings:
            errors.append(
                {
                    "code": "mapping_item_incomplete",
                    "item": item,
                    "missing_fields": [
                        f
                        for f in ("state", "router_intent", "engine_intent")
                        if not item.get(f)
                    ],
                }
            )
        raw_state_names = [s["state"] for s in states]
        state_names = {s["state"] for s in states}
        policy_by_state = {p["state"]: p for p in policies}
        mappings_by_state: dict[str, list[dict[str, Any]]] = {}
        for mapping in mappings:
            mappings_by_state.setdefault(mapping["state"], []).append(mapping)

        if not states:
            errors.append({"code": "runtime_without_states"})
        if len(raw_state_names) != len(state_names):
            errors.append({"code": "duplicate_states"})
        initial_states = [s["state"] for s in states if s.get("is_initial")]
        if len(initial_states) != 1:
            errors.append(
                {
                    "code": "invalid_initial_state_count",
                    "count": len(initial_states),
                    "states": initial_states,
                }
            )

        if not policies:
            errors.append({"code": "policies_missing"})

        for state in state_names:
            if state not in policy_by_state:
                errors.append({"code": "state_without_policy", "state": state})

        transitions_by_state: dict[str, set[str]] = {}
        for transition in transitions:
            source = transition["from"]
            target = transition["to"]
            router_intent = transition["router_intent"]
            if source not in state_names:
                errors.append({"code": "transition_unknown_source", "state": source})
            if target not in state_names:
                errors.append({"code": "transition_unknown_target", "state": target})
            transitions_by_state.setdefault(source, set()).add(router_intent)

        # Estados con transición @decision_engine: el engine decide next_state en
        # runtime, así que cuentan como transición saliente pero su sucesor es
        # dinámico (no hay arista estática que seguir).
        dynamic_states = {dt["from"] for dt in dynamic_transitions}

        initial = initial_states[0] if len(initial_states) == 1 else None
        if (
            initial
            and not transitions_by_state.get(initial)
            and initial not in dynamic_states
        ):
            errors.append({
                "code": "initial_state_has_no_transitions",
                "state": initial,
            })

        if initial:
            reachable = {initial}
            queue = [initial]
            while queue:
                current = queue.pop()
                # Un estado con sucesor dinámico puede enrutar a cualquier
                # estado según las reglas del engine; la alcanzabilidad estática
                # es indecidible, así que se consideran todos alcanzables.
                if current in dynamic_states:
                    reachable.update(state_names)
                    break
                for t in transitions:
                    if t["from"] == current and t["to"] not in reachable:
                        reachable.add(t["to"])
                        queue.append(t["to"])
            for unreachable in sorted(state_names - reachable):
                errors.append({
                    "code": "unreachable_state",
                    "state": unreachable,
                })

        for policy in policies:
            state = policy["state"]
            mode = policy["resolution_mode"]
            if state not in state_names:
                errors.append({"code": "policy_unknown_state", "state": state})
            if mode == "router_mapping" and not mappings_by_state.get(state):
                errors.append({"code": "state_without_mapping", "state": state})
            if mode != "router_mapping" and mappings_by_state.get(state):
                errors.append({"code": "mapping_for_non_router_state", "state": state})
            if mode == "terminal" and transitions_by_state.get(state):
                errors.append({"code": "terminal_state_has_transitions", "state": state})
            if mode != "terminal" and _is_terminal(states, state):
                errors.append({"code": "terminal_state_policy_mismatch", "state": state})
            if mode == "terminal" and not _is_terminal(states, state):
                errors.append({
                    "code": "terminal_policy_on_non_terminal_state",
                    "state": state,
                })
            if mode == "router_mapping" and not mappings_by_state.get(state):
                errors.append({
                    "code": "router_mapping_state_without_mappings",
                    "state": state,
                })

        mapping_source = descriptor.get("mapping_source")
        explicit_mapping_contract = mapping_source == "explicit"
        required_router_intents = {
            (state, router_intent)
            for state, intents in transitions_by_state.items()
            for router_intent in intents
        } | {
            (dt["from"], dt["router_intent"]) for dt in dynamic_transitions
        }
        provided_router_intents = {
            (mapping["state"], mapping["router_intent"]) for mapping in mappings
        }
        missing_mappings = required_router_intents - provided_router_intents
        for state, router_intent in sorted(missing_mappings):
            errors.append(
                {
                    "code": "transition_without_explicit_mapping",
                    "state": state,
                    "router_intent": router_intent,
                }
            )

        if mappings and not explicit_mapping_contract:
            errors.append({"code": "mapping_source_not_explicit"})

        for mapping in mappings:
            if mapping["state"] not in state_names:
                errors.append(
                    {
                        "code": "mapping_unknown_state",
                        "state": mapping["state"],
                        "router_intent": mapping["router_intent"],
                    }
                )
                continue
            if mapping["router_intent"] not in self._valid_router_intents:
                errors.append(
                    {
                        "code": "unknown_router_intent",
                        "router_intent": mapping["router_intent"],
                    }
                )
            has_rule = await self._repo.rule_exists(
                campaign_id=request.campaign_id,
                version=request.decision_rules_version_ref,
                state=mapping["state"],
                intent=mapping["engine_intent"],
            )
            if not has_rule:
                errors.append(
                    {
                        "code": "mapped_intent_without_rule",
                        "state": mapping["state"],
                        "router_intent": mapping["router_intent"],
                        "engine_intent": mapping["engine_intent"],
                    }
                )

        cr_errors, cr_warnings = _validate_cortex_runtime(
            cortex_runtime=cortex_runtime,
            states=states,
            transitions=transitions,
            dynamic_transitions=dynamic_transitions,
        )
        errors.extend(cr_errors)
        warnings.extend(cr_warnings)

        return {
            "status": "invalid" if errors else "valid",
            "errors": errors,
            "warnings": warnings,
            "state_count": len(states),
            "mapping_count": len(mappings),
            "router_intent_count": len(router_intents),
        }


def _extract_states(descriptor: dict[str, Any]) -> list[dict[str, Any]]:
    states = descriptor.get("states") or []
    normalized = []
    for state in states:
        if isinstance(state, str):
            normalized.append(
                {
                    "state": state,
                    "is_initial": False,
                    "is_terminal": False,
                    "has_extract_fields": False,
                }
            )
        elif isinstance(state, dict) and state.get("state"):
            normalized.append(
                {
                    "state": str(state["state"]),
                    "is_initial": bool(state.get("is_initial", False)),
                    "is_terminal": bool(state.get("is_terminal", False)),
                    "has_extract_fields": bool(state.get("has_extract_fields", False)),
                }
            )
    return normalized


def _extract_cortex_runtime(descriptor: dict[str, Any]) -> dict[str, Any]:
    """Bloque root `cortex_runtime` normalizado (diseño §3): backend con
    default `gotenks` (retrocompat), versión de formato y bloque `lexicon`.
    Formas malformadas (no-mapping) se tratan como ausentes."""
    raw = descriptor.get("cortex_runtime")
    block = raw if isinstance(raw, dict) else {}
    schema_version = block.get("schema_version")
    lexicon = block.get("lexicon")
    return {
        "intent_backend": str(block.get("intent_backend") or "gotenks"),
        "schema_version": 1 if schema_version is None else schema_version,
        "lexicon": lexicon if isinstance(lexicon, dict) else None,
    }


def _validate_cortex_runtime(
    *,
    cortex_runtime: dict[str, Any],
    states: list[dict[str, Any]],
    transitions: list[dict[str, Any]],
    dynamic_transitions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validación del bloque `cortex_runtime` en publish (diseño §9).

    Reusa `normalize`/`_apply_overrides` del léxico lite — la normalización
    del gate es exactamente la del matcher. L1: solo transiciones locales
    (los global nodes quedan fuera del léxico dinámico)."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    backend = cortex_runtime["intent_backend"]
    if backend not in _VALID_INTENT_BACKENDS:
        errors.append({"code": "unknown_intent_backend", "intent_backend": backend})
    schema_version = cortex_runtime["schema_version"]
    if schema_version not in _SUPPORTED_LEXICON_SCHEMA_VERSIONS:
        errors.append(
            {
                "code": "unknown_lexicon_schema_version",
                "schema_version": schema_version,
            }
        )

    lexicon = cortex_runtime["lexicon"] or {}
    raw_intents = lexicon.get("intents")
    intents = raw_intents if isinstance(raw_intents, dict) else {}

    # Candidatos por estado: router_intents de transiciones locales, tanto
    # estáticas como @decision_engine (ambas son salidas del estado).
    candidates_by_state: dict[str, set[str]] = {}
    for transition in transitions:
        candidates_by_state.setdefault(transition["from"], set()).add(
            transition["router_intent"]
        )
    for transition in dynamic_transitions:
        candidates_by_state.setdefault(transition["from"], set()).add(
            transition["router_intent"]
        )
    local_intents = {
        intent for cands in candidates_by_state.values() for intent in cands
    }
    extract_states = {s["state"] for s in states if s.get("has_extract_fields")}

    normalized_by_intent: dict[str, set[str]] = {}
    total_phrases = 0
    for intent, spec in intents.items():
        intent = str(intent)
        if intent not in local_intents:
            errors.append({"code": "lexicon_unknown_intent", "intent": intent})
        # Extracción especializada dinámica es L2: frases sobre un intent
        # candidato en un estado con extract_fields bloquean el publish (§8.3).
        for state in sorted(extract_states):
            if intent in candidates_by_state.get(state, set()):
                errors.append(
                    {
                        "code": "lexicon_scale_not_supported",
                        "intent": intent,
                        "state": state,
                    }
                )
        raw_phrases = spec.get("phrases") if isinstance(spec, dict) else None
        phrases = raw_phrases if isinstance(raw_phrases, list) else []
        normalized: set[str] = set()
        for raw in phrases:
            phrase = raw if isinstance(raw, str) else str(raw)
            total_phrases += 1
            if not phrase.strip():
                errors.append(
                    {"code": "lexicon_empty_term", "intent": intent, "phrase": phrase}
                )
                continue
            norm = normalize(phrase)
            if not norm:
                errors.append(
                    {
                        "code": "lexicon_unnormalizable_term",
                        "intent": intent,
                        "phrase": phrase,
                    }
                )
                continue
            normalized.add(norm)
            if len(norm.split()) == 1:
                warnings.append(
                    {
                        "code": "lexicon_single_token_phrase",
                        "intent": intent,
                        "phrase": phrase,
                    }
                )
            if any(
                guard.pattern.search(norm)
                for guard in BASE_LEXICON.standard.channel_guards
            ):
                warnings.append(
                    {
                        "code": "lexicon_shadowed_by_audio_guard",
                        "intent": intent,
                        "phrase": phrase,
                    }
                )
        normalized_by_intent[intent] = normalized

    # Colisión: misma frase normalizada en dos intents candidatos del MISMO estado.
    for state in sorted(candidates_by_state):
        candidates = sorted(
            candidates_by_state[state] & normalized_by_intent.keys()
        )
        for i, intent_a in enumerate(candidates):
            for intent_b in candidates[i + 1:]:
                for phrase in sorted(
                    normalized_by_intent[intent_a] & normalized_by_intent[intent_b]
                ):
                    errors.append(
                        {
                            "code": "lexicon_intent_collision",
                            "state": state,
                            "intents": [intent_a, intent_b],
                            "phrase": phrase,
                        }
                    )

    raw_generic = lexicon.get("generic")
    generic = raw_generic if isinstance(raw_generic, dict) else {}
    overrides_by_group = {
        group: override if isinstance(override, dict) else None
        for group, override in (
            ("afirma", generic.get("afirma")),
            ("niega", generic.get("niega")),
        )
    }
    for group, base in (("afirma", AFIRMA), ("niega", NIEGA)):
        override = overrides_by_group[group]
        if not override:
            continue
        base_normalized = {normalize(p) for p in base}
        for raw in override.get("remove") or ():
            if normalize(str(raw)) not in base_normalized:
                warnings.append(
                    {
                        "code": "lexicon_remove_not_in_base",
                        "group": group,
                        "phrase": raw,
                    }
                )
    afirma_final = {
        normalize(p) for p in _apply_overrides(AFIRMA, overrides_by_group["afirma"])
    }
    niega_final = {
        normalize(p) for p in _apply_overrides(NIEGA, overrides_by_group["niega"])
    }
    for phrase in sorted(afirma_final & niega_final):
        errors.append({"code": "lexicon_polarity_collision", "phrase": phrase})

    if backend == "cortex_lite" and total_phrases == 0:
        warnings.append({"code": "lite_intents_without_phrases"})

    return errors, warnings


def _descriptor_from_yaml(yaml_blob: str) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - environment guard
        raise RuntimeValidationError(
            {
                "status": "invalid",
                "errors": [{"code": "yaml_parser_not_available"}],
                "warnings": [],
            }
        ) from exc

    try:
        document = yaml.safe_load(yaml_blob) or {}
    except yaml.YAMLError as exc:
        raise RuntimeValidationError(
            {
                "status": "invalid",
                "errors": [{"code": "yaml_parse_failed", "message": str(exc)}],
                "warnings": [],
            }
        ) from exc

    if not isinstance(document, dict):
        raise RuntimeValidationError(
            {
                "status": "invalid",
                "errors": [{"code": "yaml_root_not_mapping"}],
                "warnings": [],
            }
        )

    if "flow" not in document and isinstance(document.get("states"), list):
        descriptor = dict(document)
        if descriptor.get("mappings") or descriptor.get("mappings_proposal"):
            descriptor.setdefault("mapping_source", "explicit")
        return descriptor

    flow = document.get("flow") or {}
    if not isinstance(flow, dict):
        raise RuntimeValidationError(
            {
                "status": "invalid",
                "errors": [{"code": "yaml_flow_not_mapping"}],
                "warnings": [],
            }
        )

    flow_config = document.get("flow_config") or {}
    initial_state = flow_config.get("initial_state") if isinstance(flow_config, dict) else None
    policy_overrides = _collect_policy_overrides(document)
    explicit_mappings = _collect_mapping_overrides(document)

    states: list[dict[str, Any]] = []
    transitions: list[dict[str, str]] = []
    dynamic_transitions: list[dict[str, str]] = []
    policies: list[dict[str, Any]] = []
    mappings: list[dict[str, str]] = []
    seen_mappings: set[tuple[str, str]] = set()

    for state_name_raw, state_body_raw in flow.items():
        state_name = str(state_name_raw)
        state_body = state_body_raw if isinstance(state_body_raw, dict) else {}
        state_transitions = _yaml_state_transitions(state_body)
        is_terminal = bool(state_body.get("is_terminal", False))
        mode = _yaml_state_resolution_mode(
            state_name=state_name,
            state_body=state_body,
            transitions=state_transitions,
            is_terminal=is_terminal,
            policy_overrides=policy_overrides,
        )

        states.append(
            {
                "state": state_name,
                "is_initial": state_name == initial_state,
                "is_terminal": is_terminal,
                "has_extract_fields": bool(state_body.get("extract_fields")),
            }
        )
        policies.append(
            {
                "state": state_name,
                "resolution_mode": mode,
                "llm_config": _yaml_llm_config(state_body),
            }
        )

        for router_intent, target in state_transitions.items():
            if target == "@decision_engine":
                # Sucesor dinámico: el engine decide next_state en runtime
                # (Acuerdos §"El recorrido de @decision_engine"). No es una
                # arista estática, pero sí cuenta como transición saliente del
                # estado para la validación de grafo.
                dynamic_transitions.append(
                    {
                        "from": state_name,
                        "router_intent": str(router_intent),
                    }
                )
            else:
                transitions.append(
                    {
                        "from": state_name,
                        "to": str(target),
                        "router_intent": str(router_intent),
                    }
                )
            if mode != "router_mapping":
                continue
            engine_intent = explicit_mappings.get(
                (state_name, str(router_intent)),
                str(router_intent),
            )
            mappings.append(
                {
                    "state": state_name,
                    "router_intent": str(router_intent),
                    "engine_intent": engine_intent,
                }
            )
            seen_mappings.add((state_name, str(router_intent)))

    for (state, router_intent), engine_intent in explicit_mappings.items():
        if (state, router_intent) in seen_mappings:
            continue
        mappings.append(
            {
                "state": state,
                "router_intent": router_intent,
                "engine_intent": engine_intent,
            }
        )

    descriptor = {
        "states": states,
        "transitions": transitions,
        "dynamic_transitions": dynamic_transitions,
        "policies_proposal": policies,
        "mappings_proposal": mappings,
        "mapping_source": "explicit",
        "source": "golden_materialized_yaml",
    }
    cortex_runtime = document.get("cortex_runtime")
    if isinstance(cortex_runtime, dict):
        descriptor["cortex_runtime"] = cortex_runtime
    return descriptor


def _collect_policy_overrides(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    overrides: dict[str, dict[str, Any]] = {}
    for container in _runtime_containers(document):
        raw_policies = (
            container.get("policies_proposal")
            or container.get("policies")
            or container.get("state_policies")
            or []
        )
        for policy in _iter_policy_items(raw_policies):
            state = policy.get("state")
            mode = policy.get("resolution_mode")
            if state and mode:
                overrides[str(state)] = {
                    "resolution_mode": str(mode),
                    "llm_config": policy.get("llm_config") or {},
                }
    return overrides


def _collect_mapping_overrides(document: dict[str, Any]) -> dict[tuple[str, str], str]:
    mappings: dict[tuple[str, str], str] = {}
    for container in _runtime_containers(document):
        raw_mappings = (
            container.get("mappings_proposal")
            or container.get("mappings")
            or container.get("intent_mappings")
            or []
        )
        for mapping in _iter_mapping_items(raw_mappings):
            state = mapping.get("state")
            router_intent = mapping.get("router_intent")
            engine_intent = mapping.get("engine_intent")
            if state and router_intent and engine_intent:
                mappings[(str(state), str(router_intent))] = str(engine_intent)

    flow = document.get("flow") or {}
    if isinstance(flow, dict):
        for state_name_raw, state_body_raw in flow.items():
            state_name = str(state_name_raw)
            state_body = state_body_raw if isinstance(state_body_raw, dict) else {}
            for key in ("mappings", "intent_mappings", "runtime_mappings"):
                for mapping in _iter_state_mapping_items(state_body.get(key) or []):
                    router_intent = mapping.get("router_intent")
                    engine_intent = mapping.get("engine_intent")
                    if router_intent and engine_intent:
                        mappings[(state_name, str(router_intent))] = str(engine_intent)
    return mappings


def _runtime_containers(document: dict[str, Any]) -> list[dict[str, Any]]:
    containers = [document]
    for key in ("runtime", "cortex_runtime", "cortex"):
        value = document.get(key)
        if isinstance(value, dict):
            containers.append(value)
    return containers


def _iter_policy_items(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        items: list[dict[str, Any]] = []
        for state, value in raw.items():
            if isinstance(value, dict):
                items.append({"state": state, **value})
            elif isinstance(value, str):
                items.append({"state": state, "resolution_mode": value})
        return items
    return []


def _iter_mapping_items(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict):
        items: list[dict[str, Any]] = []
        for state, mappings in raw.items():
            if isinstance(mappings, dict):
                for router_intent, engine_intent in mappings.items():
                    items.append(
                        {
                            "state": state,
                            "router_intent": router_intent,
                            "engine_intent": engine_intent,
                        }
                    )
        return items
    return []


def _iter_state_mapping_items(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        return [
            {"router_intent": router_intent, "engine_intent": engine_intent}
            for router_intent, engine_intent in raw.items()
            if not isinstance(engine_intent, dict)
        ]
    return _iter_mapping_items(raw)


def _yaml_state_transitions(state_body: dict[str, Any]) -> dict[str, str]:
    raw = state_body.get("transitions") or {}
    if isinstance(raw, dict):
        return {str(intent): str(target) for intent, target in raw.items()}
    if isinstance(raw, list):
        transitions: dict[str, str] = {}
        for item in raw:
            if not isinstance(item, dict):
                continue
            router_intent = item.get("router_intent") or item.get("intent")
            target = item.get("to") or item.get("target")
            if router_intent and target:
                transitions[str(router_intent)] = str(target)
        return transitions
    return {}


def _yaml_state_resolution_mode(
    *,
    state_name: str,
    state_body: dict[str, Any],
    transitions: dict[str, str],
    is_terminal: bool,
    policy_overrides: dict[str, dict[str, Any]],
) -> str:
    override = policy_overrides.get(state_name)
    if override:
        return str(override["resolution_mode"])
    explicit = (
        state_body.get("resolution_mode")
        or state_body.get("runtime_resolution_mode")
        or state_body.get("cortex_resolution_mode")
    )
    if explicit:
        return str(explicit)
    if is_terminal:
        return "terminal"
    if state_body.get("extract_fields"):
        return "llm_extractor"
    has_decision_engine = any(
        v == "@decision_engine" for v in transitions.values()
    )
    if has_decision_engine:
        return "router_mapping"
    return "llm_decision"


def _yaml_llm_config(state_body: dict[str, Any]) -> dict[str, Any]:
    llm_config = state_body.get("llm_config")
    return llm_config if isinstance(llm_config, dict) else {}


def _extract_policies(
    descriptor: dict[str, Any],
    states: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    proposal = descriptor.get("policies_proposal") or descriptor.get("policies") or []
    policies = []
    for item in proposal:
        if item.get("state") and item.get("resolution_mode"):
            policies.append(
                {
                    "state": str(item["state"]),
                    "resolution_mode": str(item["resolution_mode"]),
                    "llm_config": item.get("llm_config") or {},
                }
            )
    return policies


def _extract_mappings(
    descriptor: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    proposal = descriptor.get("mappings_proposal") or descriptor.get("mappings") or []
    mappings: list[dict[str, Any]] = []
    incomplete: list[dict[str, Any]] = []
    for item in proposal:
        has_state = bool(item.get("state"))
        has_router = bool(item.get("router_intent"))
        has_engine = bool(item.get("engine_intent"))
        if has_state and has_router and has_engine:
            mappings.append(
                {
                    "state": str(item["state"]),
                    "router_intent": str(item["router_intent"]),
                    "engine_intent": str(item["engine_intent"]),
                }
            )
        elif item:
            incomplete.append(item)
    return mappings, incomplete


def _extract_transitions(descriptor: dict[str, Any]) -> list[dict[str, str]]:
    transitions = []
    for transition in descriptor.get("transitions", []) or []:
        source = transition.get("from")
        target = transition.get("to")
        router_intent = transition.get("router_intent")
        if not router_intent and isinstance(transition.get("trigger"), str):
            trigger = transition["trigger"]
            if trigger.startswith("router_intent:"):
                router_intent = trigger.split(":", 1)[1]
        if source and target and router_intent:
            transitions.append(
                {
                    "from": str(source),
                    "to": str(target),
                    "router_intent": str(router_intent),
                }
            )
    return transitions


def _extract_dynamic_transitions(descriptor: dict[str, Any]) -> list[dict[str, str]]:
    dynamic = []
    for transition in descriptor.get("dynamic_transitions", []) or []:
        source = transition.get("from")
        router_intent = transition.get("router_intent")
        if source and router_intent:
            dynamic.append(
                {"from": str(source), "router_intent": str(router_intent)}
            )
    return dynamic


def _is_terminal(states: list[dict[str, Any]], state_name: str) -> bool:
    return any(s["state"] == state_name and bool(s.get("is_terminal")) for s in states)


def _iso(value: Any) -> str:
    if value is None:
        return ""
    if hasattr(value, "astimezone"):
        return value.astimezone(timezone.utc).isoformat()
    return str(value)
