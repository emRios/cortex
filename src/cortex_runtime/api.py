from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from cortex_runtime.schemas import (
    ActiveRuntimeResponse,
    RuntimeActivateRequest,
    RuntimeActivateResponse,
    RuntimePrepareRequest,
    RuntimePrepareResponse,
    RuntimeRollbackRequest,
    RuntimeRollbackResponse,
    RuntimeTrafficRequest,
    RuntimeTrafficResponse,
    RuntimeYamlResponse,
)
from cortex_runtime.errors import RuntimeValidationError
from cortex_runtime.service import RuntimeService

router = APIRouter(prefix="/runtime", tags=["runtime"])


def _service(request: Request) -> RuntimeService:
    return request.app.state.runtime_service


@router.post("/prepare", response_model=RuntimePrepareResponse)
async def prepare_runtime(
    payload: RuntimePrepareRequest,
    request: Request,
) -> RuntimePrepareResponse:
    try:
        result = await _service(request).prepare(payload)
    except RuntimeValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.validation_report) from exc
    return RuntimePrepareResponse(**result)


@router.post("/{token}/activate", response_model=RuntimeActivateResponse)
async def activate_runtime(
    token: str,
    payload: RuntimeActivateRequest,
    request: Request,
) -> RuntimeActivateResponse:
    try:
        result = await _service(request).activate(token, payload.release_id)
    except ValueError as exc:
        code = str(exc)
        status = 412 if code == "NOT_VALIDATED" else 409
        raise HTTPException(status_code=status, detail={"error": code}) from exc
    return RuntimeActivateResponse(**result)


@router.post("/{campaign_id}/rollback", response_model=RuntimeRollbackResponse)
async def rollback_runtime(
    campaign_id: str,
    payload: RuntimeRollbackRequest,
    request: Request,
) -> RuntimeRollbackResponse:
    result = await _service(request).rollback(
        campaign_id=campaign_id,
        release_id=payload.release_id,
        expected_runtime_version_id=payload.expected_runtime_version_id,
        to_runtime_version_id=payload.to_runtime_version_id,
    )
    return RuntimeRollbackResponse(**result)


@router.post("/{campaign_id}/set_traffic", response_model=RuntimeTrafficResponse)
async def set_traffic(
    campaign_id: str,
    payload: RuntimeTrafficRequest,
    request: Request,
) -> RuntimeTrafficResponse:
    try:
        result = await _service(request).set_traffic(
            campaign_id, payload.release_id, payload.enabled
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail={"error": str(exc)}) from exc
    return RuntimeTrafficResponse(**result)


@router.get("/{campaign_id}/active", response_model=ActiveRuntimeResponse)
async def get_active_runtime(
    campaign_id: str,
    request: Request,
) -> ActiveRuntimeResponse:
    result = await _service(request).get_active(campaign_id)
    if not result:
        raise HTTPException(status_code=404, detail={"error": "NO_ACTIVE"})
    result.pop("yaml_blob", None)
    return ActiveRuntimeResponse(**result)


@router.get("/active-list")
async def list_active_runtimes(request: Request) -> list[dict]:
    return await _service(request).list_active()


@router.get("/{runtime_version_id}/yaml", response_model=RuntimeYamlResponse)
async def get_runtime_yaml(
    runtime_version_id: int,
    request: Request,
) -> RuntimeYamlResponse:
    row = await _service(request)._repo.fetch_by_id(runtime_version_id)
    if not row:
        raise HTTPException(status_code=404, detail={"error": "UNKNOWN_RUNTIME_VERSION"})
    return RuntimeYamlResponse(
        runtime_version_id=row["runtime_version_id"],
        yaml_blob=row["yaml_blob"],
        yaml_sha256=row["yaml_sha256"],
    )
