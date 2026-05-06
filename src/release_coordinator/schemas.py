from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class CreateReleaseRequest(BaseModel):
    campaign_id: str
    snapshot: dict[str, Any] = Field(default_factory=dict)
    snapshot_ref: str | None = None
    snapshot_sha256: str | None = None
    actor: str | None = None


class ReleaseResponse(BaseModel):
    release_id: str
    campaign_id: str
    status: str
    checkpoint: str
    last_error_code: str | None = None
    last_error_message: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    completed_at: str | None = None


class CreateReleaseResponse(BaseModel):
    release_id: str
    status: str


class CancelReleaseResponse(BaseModel):
    cancelled: bool


class GoldenCampaignPublishResult(BaseModel):
    name: str
    operation: str
    status_code: int
    response_body: dict[str, Any] = Field(default_factory=dict)


class GoldenCampaignValidationResult(BaseModel):
    name: str
    valid: bool
    status_code: int
    errors: list[Any] = Field(default_factory=list)
    warnings: list[Any] = Field(default_factory=list)
    response_body: dict[str, Any] = Field(default_factory=dict)
