from __future__ import annotations

from typing import Any

import httpx

from release_coordinator.schemas import (
    GoldenCampaignPublishResult,
    GoldenCampaignValidationResult,
)


class RemoteServiceError(Exception):
    def __init__(self, code: str, message: str, status_code: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class GoldenCampaignClient:
    def __init__(self, http_client: httpx.AsyncClient, base_url: str):
        self._http = http_client
        self._base_url = base_url.rstrip("/")

    async def get_campaign(self, *, name: str) -> dict[str, Any] | None:
        response = await self._http.get(f"{self._base_url}/campaigns/{name}")
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise _remote_error("GB_GET_CAMPAIGN_FAILED", response)
        return _response_body(response)

    async def publish_campaign(
        self,
        *,
        name: str,
        payload: dict[str, Any],
    ) -> GoldenCampaignPublishResult:
        existing = await self.get_campaign(name=name)
        golden_payload = dict(payload)
        golden_payload.setdefault("name", name)

        if existing is None:
            operation = "create"
            response = await self._http.post(
                f"{self._base_url}/campaigns",
                json=golden_payload,
            )
            error_code = "GB_CREATE_CAMPAIGN_FAILED"
        else:
            operation = "update"
            response = await self._http.put(
                f"{self._base_url}/campaigns/{name}",
                json=golden_payload,
            )
            error_code = "GB_UPDATE_CAMPAIGN_FAILED"

        if response.status_code >= 400:
            raise _remote_error(error_code, response)

        return GoldenCampaignPublishResult(
            name=name,
            operation=operation,
            status_code=response.status_code,
            response_body=_response_body(response),
        )

    async def validate_campaign(
        self,
        *,
        name: str,
    ) -> GoldenCampaignValidationResult:
        response = await self._http.post(f"{self._base_url}/campaigns/{name}/validate")
        if response.status_code >= 400:
            raise _remote_error("GB_VALIDATE_REQUEST_FAILED", response)

        body = _response_body(response)
        valid = bool(body.get("valid", True))
        result = GoldenCampaignValidationResult(
            name=name,
            valid=valid,
            status_code=response.status_code,
            errors=list(body.get("errors") or []),
            warnings=list(body.get("warnings") or []),
            response_body=body,
        )
        if not result.valid:
            raise RemoteServiceError(
                "GB_VALIDATE_FAILED",
                str(result.response_body),
                response.status_code,
            )
        return result


class AdminProjectionClient:
    def __init__(self, http_client: httpx.AsyncClient, callback_url: str):
        self._http = http_client
        self._callback_url = callback_url

    async def release_completed(
        self,
        *,
        release_id: str,
        campaign_id: str,
        status: str,
        checkpoint: str,
        last_error_code: str | None,
        last_error_message: str | None,
    ) -> None:
        response = await self._http.post(
            self._callback_url,
            json={
                "release_id": release_id,
                "campaign_id": campaign_id,
                "status": status,
                "checkpoint": checkpoint,
                "last_error_code": last_error_code,
                "last_error_message": last_error_message,
            },
        )
        if response.status_code >= 400:
            raise _remote_error("ADMIN_CALLBACK_FAILED", response)


def _remote_error(code: str, response: httpx.Response) -> RemoteServiceError:
    try:
        detail = response.json()
    except ValueError:
        detail = response.text
    return RemoteServiceError(code, str(detail), response.status_code)


def _response_body(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {"value": body}
