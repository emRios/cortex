from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request

from release_coordinator.repository import ActivePublishInProgress
from release_coordinator.schemas import (
    CancelReleaseResponse,
    CreateReleaseRequest,
    CreateReleaseResponse,
    ReleaseResponse,
)
from release_coordinator.service import ReleaseCoordinatorService

router = APIRouter(prefix="/releases", tags=["releases"])


def _service(request: Request) -> ReleaseCoordinatorService:
    return request.app.state.release_service


@router.post("", response_model=CreateReleaseResponse, status_code=202)
async def create_release(
    payload: CreateReleaseRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> CreateReleaseResponse:
    try:
        result = await _service(request).create_release(payload)
    except ActivePublishInProgress as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "ACTIVE_PUBLISH_IN_PROGRESS",
                "existing_release_id": exc.release_id,
            },
        ) from exc
    return CreateReleaseResponse(**result)


@router.get("/{release_id}", response_model=ReleaseResponse)
async def get_release(release_id: str, request: Request) -> ReleaseResponse:
    result = await _service(request).get_release(release_id)
    if result is None:
        raise HTTPException(status_code=404, detail={"error": "UNKNOWN_RELEASE_ID"})
    return ReleaseResponse(**result)


@router.post("/{release_id}/cancel", response_model=CancelReleaseResponse)
async def cancel_release(release_id: str, request: Request) -> CancelReleaseResponse:
    try:
        cancelled = await _service(request).cancel_release(release_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail={"error": str(exc)}) from exc
    if not cancelled:
        raise HTTPException(status_code=404, detail={"error": "UNKNOWN_RELEASE_ID"})
    return CancelReleaseResponse(cancelled=True)

