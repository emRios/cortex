from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class RuntimePrepareRequest(BaseModel):
    release_id: str
    campaign_id: str
    yaml_blob: str
    yaml_sha256: str
    descriptor: dict[str, Any] = Field(default_factory=dict)
    artifact_ref: str | None = None
    renderer_version: str | None = None
    decision_rules_version_ref: int = 1
    actor: str | None = None


class RuntimePrepareResponse(BaseModel):
    runtime_version_token: str
    runtime_version_id: int
    yaml_sha256: str
    validation_report: dict[str, Any]


class RuntimeActivateRequest(BaseModel):
    release_id: str


class RuntimeActivateResponse(BaseModel):
    runtime_version_id: int
    activated_at: str
    previous_runtime_version_id: int | None = None


class RuntimeRollbackRequest(BaseModel):
    release_id: str
    expected_runtime_version_id: int | None = None
    to_runtime_version_id: int | None = None


class RuntimeRollbackResponse(BaseModel):
    rolled_back_to_runtime_version_id: int | None = None
    activated_at: str | None = None


class RuntimeTrafficRequest(BaseModel):
    release_id: str
    enabled: bool


class RuntimeTrafficResponse(BaseModel):
    ready_for_traffic: bool
    set_at: str


class ActiveRuntimeResponse(BaseModel):
    campaign_id: str
    runtime_version_id: int
    release_id: str
    yaml_sha256: str
    ready_for_traffic: bool
    activated_at: str


class RuntimeYamlResponse(BaseModel):
    runtime_version_id: int
    yaml_blob: str
    yaml_sha256: str


