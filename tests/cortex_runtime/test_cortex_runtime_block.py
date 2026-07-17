"""Validación del bloque `cortex_runtime` en prepare() — L1 paso 4.

Un test por código de la tabla §9 del diseño (DISENO_LEXICO_DINAMICO_POR_CAMPANA)
+ caso válido completo con persistencia de backend/lexicon/content_sha256.
"""
from __future__ import annotations

import copy
import hashlib

import pytest

from cortex_runtime.errors import RuntimeValidationError
from cortex_runtime.service import RuntimeService
from intent_router_lite.lexicon import canonical_json, compile_lexicon

from tests.cortex_runtime.test_runtime_validation import (
    FakeRuntimeRepository,
    _build_request,
    _build_yaml_request,
)


def _make_service(valid_intents=("objecion", "acepta_escuchar")):
    repo = FakeRuntimeRepository()
    service = RuntimeService(repo, valid_router_intents=set(valid_intents))
    for intent in valid_intents:
        repo.add_rule("camp-1", 1, "S1", intent)
    return repo, service


def _base_descriptor() -> dict:
    """Descriptor válido con dos intents candidatos en S1 (para colisiones)."""
    return {
        "states": [
            {"state": "S1", "is_initial": True, "is_terminal": False},
            {"state": "S2", "is_initial": False, "is_terminal": True},
        ],
        "transitions": [
            {"from": "S1", "to": "S2", "router_intent": "objecion"},
            {"from": "S1", "to": "S2", "router_intent": "acepta_escuchar"},
        ],
        "policies_proposal": [
            {"state": "S1", "resolution_mode": "router_mapping"},
            {"state": "S2", "resolution_mode": "terminal"},
        ],
        "mappings_proposal": [
            {"state": "S1", "router_intent": "objecion", "engine_intent": "objecion"},
            {
                "state": "S1",
                "router_intent": "acepta_escuchar",
                "engine_intent": "acepta_escuchar",
            },
        ],
        "mapping_source": "explicit",
    }


def _descriptor_with(cortex_runtime: dict) -> dict:
    descriptor = copy.deepcopy(_base_descriptor())
    descriptor["cortex_runtime"] = cortex_runtime
    return descriptor


async def _error_codes(service, descriptor, release_id) -> set[str]:
    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, release_id))
    return {e["code"] for e in exc_info.value.validation_report["errors"]}


async def _warning_codes(service, descriptor, release_id) -> set[str]:
    result = await service.prepare(_build_request(descriptor, release_id))
    assert result["validation_report"]["status"] == "valid"
    return {w["code"] for w in result["validation_report"]["warnings"]}


# --- Errores (bloquean publish) ---------------------------------------------


@pytest.mark.asyncio
async def test_unknown_intent_backend_blocks_publish():
    repo, service = _make_service()
    descriptor = _descriptor_with({"intent_backend": "trunks"})
    codes = await _error_codes(service, descriptor, "rel-bad-backend")
    assert "unknown_intent_backend" in codes


@pytest.mark.asyncio
async def test_unknown_lexicon_schema_version_blocks_publish():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {"intent_backend": "cortex_lite", "schema_version": 2}
    )
    codes = await _error_codes(service, descriptor, "rel-bad-schema")
    assert "unknown_lexicon_schema_version" in codes


@pytest.mark.asyncio
async def test_lexicon_empty_term_blocks_publish():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {"intents": {"objecion": {"phrases": ["   "]}}},
        }
    )
    codes = await _error_codes(service, descriptor, "rel-empty-term")
    assert "lexicon_empty_term" in codes


@pytest.mark.asyncio
async def test_lexicon_unnormalizable_term_blocks_publish():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {"intents": {"objecion": {"phrases": ["!!! ???"]}}},
        }
    )
    codes = await _error_codes(service, descriptor, "rel-unnormalizable")
    assert "lexicon_unnormalizable_term" in codes


@pytest.mark.asyncio
async def test_lexicon_unknown_intent_blocks_publish():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {"intents": {"no_existe": {"phrases": ["esta muy caro"]}}},
        }
    )
    codes = await _error_codes(service, descriptor, "rel-unknown-intent")
    assert "lexicon_unknown_intent" in codes


@pytest.mark.asyncio
async def test_lexicon_intent_collision_blocks_publish():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {
                "intents": {
                    # Misma frase normalizada en dos candidatos de S1.
                    "objecion": {"phrases": ["está muy caro"]},
                    "acepta_escuchar": {"phrases": ["esta muy caro"]},
                }
            },
        }
    )
    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-collision"))
    collisions = [
        e
        for e in exc_info.value.validation_report["errors"]
        if e["code"] == "lexicon_intent_collision"
    ]
    assert len(collisions) == 1
    assert collisions[0]["state"] == "S1"
    assert collisions[0]["phrase"] == "esta muy caro"
    assert set(collisions[0]["intents"]) == {"objecion", "acepta_escuchar"}


@pytest.mark.asyncio
async def test_lexicon_scale_not_supported_blocks_publish():
    """Frases sobre un intent candidato en un estado con extract_fields (vía
    YAML: prueba también que el flag llega al modelo de estados)."""
    repo, service = _make_service(valid_intents=("objecion",))
    yaml_blob = """name: camp-1
flow_config:
  initial_state: S1
cortex_runtime:
  schema_version: 1
  intent_backend: cortex_lite
  lexicon:
    intents:
      objecion:
        phrases:
          - esta muy caro
cortex:
  mappings:
    S1:
      objecion: objecion
flow:
  S1:
    resolution_mode: router_mapping
    extract_fields:
      - name: comentario
        type: string
    transitions:
      objecion: S2
  S2:
    is_terminal: true
"""
    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_yaml_request(yaml_blob, "rel-scale"))
    scale_errors = [
        e
        for e in exc_info.value.validation_report["errors"]
        if e["code"] == "lexicon_scale_not_supported"
    ]
    assert scale_errors == [
        {"code": "lexicon_scale_not_supported", "intent": "objecion", "state": "S1"}
    ]


@pytest.mark.asyncio
async def test_lexicon_polarity_collision_blocks_publish():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {
                "generic": {
                    "afirma": {"add": ["que va"]},
                    "niega": {"add": ["que va"]},
                }
            },
        }
    )
    with pytest.raises(RuntimeValidationError) as exc_info:
        await service.prepare(_build_request(descriptor, "rel-polarity"))
    polarity = [
        e
        for e in exc_info.value.validation_report["errors"]
        if e["code"] == "lexicon_polarity_collision"
    ]
    assert polarity == [{"code": "lexicon_polarity_collision", "phrase": "que va"}]


# --- Warnings (informan, no bloquean) ----------------------------------------


@pytest.mark.asyncio
async def test_lexicon_remove_not_in_base_warns():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {
                "intents": {"objecion": {"phrases": ["esta muy caro"]}},
                "generic": {"afirma": {"remove": ["frase inexistente xyz"]}},
            },
        }
    )
    codes = await _warning_codes(service, descriptor, "rel-remove-warn")
    assert "lexicon_remove_not_in_base" in codes


@pytest.mark.asyncio
async def test_lite_intents_without_phrases_warns():
    repo, service = _make_service()
    descriptor = _descriptor_with({"intent_backend": "cortex_lite"})
    codes = await _warning_codes(service, descriptor, "rel-no-phrases")
    assert "lite_intents_without_phrases" in codes


@pytest.mark.asyncio
async def test_lexicon_single_token_phrase_warns():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {"intents": {"objecion": {"phrases": ["carisimo"]}}},
        }
    )
    codes = await _warning_codes(service, descriptor, "rel-single-token")
    assert "lexicon_single_token_phrase" in codes


@pytest.mark.asyncio
async def test_lexicon_shadowed_by_audio_guard_warns():
    repo, service = _make_service()
    descriptor = _descriptor_with(
        {
            "intent_backend": "cortex_lite",
            "lexicon": {"intents": {"objecion": {"phrases": ["se corta mucho"]}}},
        }
    )
    codes = await _warning_codes(service, descriptor, "rel-guard-shadow")
    assert "lexicon_shadowed_by_audio_guard" in codes


# --- Caso válido completo + retrocompatibilidad ------------------------------


@pytest.mark.asyncio
async def test_valid_cortex_lite_campaign_persists_backend_lexicon_and_sha():
    repo, service = _make_service(valid_intents=("objecion",))
    lexicon = {
        "intents": {"objecion": {"phrases": ["esta muy caro", "no me alcanza"]}}
    }
    yaml_blob = """name: camp-1
flow_config:
  initial_state: S1
cortex_runtime:
  schema_version: 1
  intent_backend: cortex_lite
  lexicon:
    intents:
      objecion:
        phrases:
          - esta muy caro
          - no me alcanza
cortex:
  mappings:
    S1:
      objecion: objecion
flow:
  S1:
    resolution_mode: router_mapping
    transitions:
      objecion: S2
  S2:
    is_terminal: true
"""
    result = await service.prepare(_build_yaml_request(yaml_blob, "rel-lite-valid"))

    assert result["validation_report"]["status"] == "valid"
    assert result["validation_report"]["errors"] == []

    stored = repo._runtimes_by_release["rel-lite-valid"]["descriptor"]["cortex_runtime"]
    assert stored["intent_backend"] == "cortex_lite"
    assert stored["schema_version"] == 1
    assert stored["lexicon"] == lexicon
    expected_sha = hashlib.sha256(
        canonical_json(lexicon).encode("utf-8")
    ).hexdigest()
    assert stored["content_sha256"] == expected_sha
    # Misma identidad de contenido que la compilación runtime (registry).
    assert stored["content_sha256"] == compile_lexicon(lexicon).content_sha256


@pytest.mark.asyncio
async def test_campaign_without_cortex_runtime_defaults_to_gotenks():
    repo, service = _make_service()
    result = await service.prepare(
        _build_request(_base_descriptor(), "rel-retrocompat")
    )

    assert result["validation_report"]["status"] == "valid"
    stored = repo._runtimes_by_release["rel-retrocompat"]["descriptor"]["cortex_runtime"]
    assert stored["intent_backend"] == "gotenks"
    assert stored["lexicon"] is None
