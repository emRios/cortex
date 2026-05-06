from __future__ import annotations

import httpx
import pytest

from release_coordinator.clients import GoldenCampaignClient, RemoteServiceError


@pytest.mark.asyncio
async def test_publish_campaign_creates_when_get_returns_404():
    calls: list[tuple[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(404, json={"detail": "not found"})
        if request.method == "POST":
            return httpx.Response(201, json={"file": "camp.yaml"})
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GoldenCampaignClient(http, "http://golden/api")
        result = await client.publish_campaign(name="camp", payload={"flow": {}})

    assert calls == [("GET", "/api/campaigns/camp"), ("POST", "/api/campaigns")]
    assert result.operation == "create"
    assert result.status_code == 201


@pytest.mark.asyncio
async def test_publish_campaign_updates_when_get_returns_200():
    calls: list[tuple[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"name": "camp"})
        if request.method == "PUT":
            return httpx.Response(200, json={"file": "camp.yaml"})
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GoldenCampaignClient(http, "http://golden/api")
        result = await client.publish_campaign(name="camp", payload={"name": "camp"})

    assert calls == [
        ("GET", "/api/campaigns/camp"),
        ("PUT", "/api/campaigns/camp"),
    ]
    assert result.operation == "update"
    assert result.status_code == 200


@pytest.mark.asyncio
async def test_validate_campaign_rejects_invalid_golden_response():
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"valid": False, "errors": [{"code": "x"}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = GoldenCampaignClient(http, "http://golden/api")
        with pytest.raises(RemoteServiceError) as exc_info:
            await client.validate_campaign(name="camp")

    assert exc_info.value.code == "GB_VALIDATE_FAILED"
