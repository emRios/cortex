from __future__ import annotations

import copy
import hashlib

import pytest

from cortex_runtime.errors import RuntimeValidationError
from cortex_runtime.schemas import RuntimePrepareRequest
from cortex_runtime.service import RuntimeService


class FakeRuntimeRepository:
    def __init__(self):
        self._next_runtime_id = 1
        self._runtimes_by_release: dict[str, dict] = {}
        self._rules: set[tuple[str, int, str, str]] = set()

    async def fetch_by_release_id(self, release_id: str):
        return self._runtimes_by_release.get(release_id)

    async def prepare_runtime(self, **kwargs) -> dict:
        rid = self._next_runtime_id
        self._next_runtime_id += 1
        row = {
            "runtime_version_id": rid,
            "release_id": kwargs["release_id"],
            "yaml_sha256": kwargs["yaml_sha256"],
            "descriptor": kwargs["descriptor"],
            "policies": kwargs["policies"],
            "mappings": kwargs["mappings"],
            "validation_passed": kwargs["validation_passed"],
            "validation_report": kwargs["validation_report"],
        }
        self._runtimes_by_release[kwargs["release_id"]] = row
        return row

    async def rule_exists(
        self,
        *,
        campaign_id: str,
        version: int,
        state: str,
        intent: str,
    ) -> bool:
        return (campaign_id, version, state, intent) in self._rules

    def add_rule(self, campaign_id, version, state, intent):
        self._rules.add((campaign_id, version, state, intent))


def _valid_descriptor() -> dict:
    return {
        "states": [
            {"state": "S1", "is_initial": True, "is_terminal": False},
            {"state": "S2", "is_initial": False, "is_terminal": True},
        ],
        "transitions": [
            {"from": "S1", "to": "S2", "router_intent": "greet"},
        ],
        "policies_proposal": [
            {"state": "S1", "resolution_mode": "router_mapping"},
            {"state": "S2", "resolution_mode": "terminal"},
        ],
        "mappings_proposal": [
            {"state": "S1", "router_intent": "greet", "engine_intent": "go_next"},
        ],
        "mapping_source": "explicit",
    }


def _build_request(descriptor: dict, release_id: str) -> RuntimePrepareRequest:
    return RuntimePrepareRequest(
        release_id=release_id,
        campaign_id="camp-1",
        yaml_blob="name: camp\nflow: {}",
        yaml_sha256="065541e70240e9d185af602a7a138a7aaede9f328f929f92f971663e83468a13",
        descriptor=descriptor,
        artifact_ref="artifact://test",
        renderer_version="test-renderer",
        decision_rules_version_ref=1,
        actor="tester",
    )


def _build_yaml_request(yaml_blob: str, release_id: str) -> RuntimePrepareRequest:
    return RuntimePrepareRequest(
        release_id=release_id,
        campaign_id="camp-1",
        yaml_blob=yaml_blob,
        yaml_sha256=hashlib.sha256(yaml_blob.encode("utf-8")).hexdigest(),
        descriptor={},
        artifact_ref="C:/GoldenBridge/campaigns/camp-1.yaml",
        renderer_version="goldenbridge-materialized-yaml",
        decision_rules_version_ref=1,
        actor="tester",
    )


def _make_service(valid_intents=("greet",)):
    repo = FakeRuntimeRepository()
    service = RuntimeService(repo, valid_router_intents=set(valid_intents))
    repo.add_rule("camp-1", 1, "S1", "go_next")
    return repo, service


@pytest.mark.asyncio
async def test_prepare_rejects_initial_state_without_transitions():
    repo, service = _make_service()

    descriptor = {
        "states": [{"state": "S1", "is_initial": True, "is_terminal": False}],
        "transitions": [],
        "policies_proposal": [
            {"state": "S1", "resolution_mode": "llm_decision"},
        ],
        "mappings_proposal": [],
        "mapping_source": "explicit",
    }

    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-no-transitions"))

    error_codes = {e["code"] for e in exc_info.value.validation_report["errors"]}
    assert "initial_state_has_no_transitions" in error_codes


@pytest.mark.asyncio
async def test_prepare_rejects_unreachable_state():
    repo, service = _make_service()

    descriptor = copy.deepcopy(_valid_descriptor())
    descriptor["states"].append(
        {"state": "S3", "is_initial": False, "is_terminal": True}
    )
    descriptor["policies_proposal"].append(
        {"state": "S3", "resolution_mode": "terminal"}
    )

    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-unreachable"))

    unreachable_errors = [
        e
        for e in exc_info.value.validation_report["errors"]
        if e["code"] == "unreachable_state"
    ]
    assert len(unreachable_errors) == 1
    assert unreachable_errors[0]["state"] == "S3"


@pytest.mark.asyncio
async def test_prepare_rejects_terminal_policy_on_non_terminal_state():
    repo, service = _make_service()

    descriptor = copy.deepcopy(_valid_descriptor())
    # S1 (no is_terminal) recibe policy terminal
    descriptor["policies_proposal"] = [
        {"state": "S1", "resolution_mode": "terminal"},
        {"state": "S2", "resolution_mode": "terminal"},
    ]
    descriptor["mappings_proposal"] = []
    descriptor["transitions"] = []

    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-terminal-mismatch"))

    error_codes_with_state = [
        (e["code"], e.get("state"))
        for e in exc_info.value.validation_report["errors"]
    ]
    assert ("terminal_policy_on_non_terminal_state", "S1") in error_codes_with_state


@pytest.mark.asyncio
async def test_prepare_rejects_router_mapping_state_without_mappings():
    repo, service = _make_service()

    descriptor = copy.deepcopy(_valid_descriptor())
    descriptor["mappings_proposal"] = []

    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-no-mappings"))

    error_codes_with_state = [
        (e["code"], e.get("state"))
        for e in exc_info.value.validation_report["errors"]
    ]
    assert (
        "router_mapping_state_without_mappings",
        "S1",
    ) in error_codes_with_state


@pytest.mark.asyncio
async def test_prepare_valid_descriptor_passes_all_checks():
    repo, service = _make_service()

    result = await service.prepare(_build_request(_valid_descriptor(), "rel-valid"))

    assert result["validation_report"]["status"] == "valid"
    assert result["validation_report"]["errors"] == []


@pytest.mark.asyncio
async def test_prepare_rejects_yaml_sha256_mismatch():
    repo, service = _make_service()

    bad_request = RuntimePrepareRequest(
        release_id="rel-bad-sha",
        campaign_id="camp-1",
        yaml_blob="name: camp\nflow: {}",
        yaml_sha256="0" * 64,
        descriptor=_valid_descriptor(),
        artifact_ref="artifact://test",
        renderer_version="test-renderer",
        router_catalog_version_ref="router-v1",
        decision_rules_version_ref=1,
        actor="tester",
    )

    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(bad_request)

    error_codes = {e["code"] for e in exc_info.value.validation_report["errors"]}
    assert "yaml_sha256_mismatch" in error_codes


@pytest.mark.asyncio
async def test_prepare_accepts_correct_yaml_sha256():
    repo, service = _make_service()

    result = await service.prepare(_build_request(_valid_descriptor(), "rel-good-sha"))

    assert result["validation_report"]["status"] == "valid"


@pytest.mark.asyncio
async def test_prepare_reports_incomplete_mapping_with_only_engine_intent():
    repo, service = _make_service()

    descriptor = copy.deepcopy(_valid_descriptor())
    descriptor["mappings_proposal"] = [
        {"state": "S1", "router_intent": "greet", "engine_intent": "go_next"},
        {"engine_intent": "acepta_pagar"},
    ]

    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-only-engine"))

    incomplete_errors = [
        e
        for e in exc_info.value.validation_report["errors"]
        if e["code"] == "mapping_item_incomplete"
    ]
    assert len(incomplete_errors) == 1
    assert incomplete_errors[0]["item"] == {"engine_intent": "acepta_pagar"}
    assert set(incomplete_errors[0]["missing_fields"]) == {"state", "router_intent"}


@pytest.mark.asyncio
async def test_prepare_reports_policies_missing_when_no_policies_proposal():
    repo, service = _make_service()

    descriptor = copy.deepcopy(_valid_descriptor())
    descriptor.pop("policies_proposal")

    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-no-policies"))

    error_codes = {e["code"] for e in exc_info.value.validation_report["errors"]}
    assert "policies_missing" in error_codes
    assert "state_without_policy" in error_codes


@pytest.mark.asyncio
async def test_prepare_derives_descriptor_from_materialized_golden_yaml():
    repo = FakeRuntimeRepository()
    service = RuntimeService(repo, valid_router_intents={"promesa_pago"})
    repo.add_rule("camp-1", 1, "S1", "acepta_pagar")
    yaml_blob = """name: camp-1
flow_config:
  initial_state: S1
cortex:
  mappings:
    S1:
      promesa_pago: acepta_pagar
flow:
  S1:
    transitions:
      promesa_pago: "@decision_engine"
  S2:
    is_terminal: true
"""

    result = await service.prepare(_build_yaml_request(yaml_blob, "rel-yaml"))

    stored = repo._runtimes_by_release["rel-yaml"]
    assert result["validation_report"]["status"] == "valid"
    assert stored["descriptor"]["source"] == "golden_materialized_yaml"
    assert stored["policies"] == [
        {"state": "S1", "resolution_mode": "router_mapping", "llm_config": {}},
        {"state": "S2", "resolution_mode": "terminal", "llm_config": {}},
    ]
    assert stored["mappings"] == [
        {
            "state": "S1",
            "router_intent": "promesa_pago",
            "engine_intent": "acepta_pagar",
        }
    ]
