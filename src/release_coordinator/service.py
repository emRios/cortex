from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cortex_runtime.errors import RuntimeValidationError
from cortex_runtime.schemas import RuntimePrepareRequest
from release_coordinator.clients import (
    AdminProjectionClient,
    GoldenCampaignClient,
    RemoteServiceError,
)
from release_coordinator.schemas import CreateReleaseRequest

logger = logging.getLogger("release_coordinator")

_SAFE_CAMPAIGN_NAME = re.compile(r"^[a-zA-Z0-9_-]+$")
_TERMINAL_STATUSES = ("published", "failed", "recovery_required", "cancelled")
_LEGACY_CHECKPOINT_ALIASES = {
    "artifact_preparing": "requested",
    "artifact_prepared": "requested",
    "artifact_syncing": "runtime_activated",
    "artifact_synced": "done",
}


@dataclass(frozen=True)
class MaterializedYaml:
    ref: str
    yaml_blob: str
    yaml_sha256: str


class ReleaseCoordinatorService:
    def __init__(
        self,
        *,
        repository: Any,
        golden_client: GoldenCampaignClient,
        runtime: Any,
        admin_projection: AdminProjectionClient,
        snapshot_dir: str | Path | None = None,
        golden_campaigns_dir: str | Path | None = None,
    ):
        self._repo = repository
        self._golden = golden_client
        self._runtime = runtime
        self._admin_projection = admin_projection
        self._snapshot_dir = Path(snapshot_dir) if snapshot_dir else None
        self._golden_campaigns_dir = (
            Path(golden_campaigns_dir) if golden_campaigns_dir else None
        )
        self._tasks: set[asyncio.Task] = set()

    async def create_release(self, request: CreateReleaseRequest) -> dict[str, str]:
        release_id = str(uuid.uuid4())
        campaign_payload = request.snapshot
        snapshot_sha256 = request.snapshot_sha256 or _snapshot_sha256(campaign_payload)
        snapshot_ref = request.snapshot_ref or self._persist_snapshot(
            release_id,
            campaign_payload,
            snapshot_sha256,
        )
        golden_campaign_name = _campaign_name(request.campaign_id, campaign_payload)
        await self._repo.create(
            release_id=release_id,
            campaign_id=request.campaign_id,
            snapshot_ref=snapshot_ref,
            snapshot_sha256=snapshot_sha256,
            golden_campaign_name=golden_campaign_name,
        )
        self._schedule(release_id, campaign_payload, request.actor)
        return {"release_id": release_id, "status": "requested"}

    async def get_release(self, release_id: str) -> dict[str, Any] | None:
        row = await self._repo.get(release_id)
        return _record_to_response(row) if row else None

    async def cancel_release(self, release_id: str) -> bool:
        row = await self._repo.get(release_id)
        if not row:
            return False

        checkpoint = _checkpoint(row)
        if checkpoint in (
            "runtime_activating",
            "runtime_activated",
            "notifying_admin",
            "done",
        ):
            raise ValueError("PAST_POINT_OF_NO_RETURN")

        cleanup_errors: list[tuple[str, Exception]] = []
        if checkpoint in ("runtime_preparing", "runtime_prepared"):
            try:
                await self._runtime.discard_prepared(release_id)
            except Exception as exc:
                cleanup_errors.append(("DISCARD_PREPARED_FAILED", exc))
                logger.warning(
                    "discard_prepared failed during cancel",
                    extra={"release_id": release_id, "error": str(exc)},
                )

        if cleanup_errors:
            codes = ", ".join(c for c, _ in cleanup_errors)
            messages = "; ".join(str(e) for _, e in cleanup_errors)
            await self._repo.fail(
                release_id,
                code="CANCEL_CLEANUP_FAILED",
                message=f"Cleanup failed: {codes} - {messages}",
                status="recovery_required",
                checkpoint="cancel_cleanup_failed",
            )
        else:
            await self._repo.complete(release_id, "cancelled", checkpoint)
        return True

    async def resume_incomplete(self) -> None:
        for row in await self._repo.list_incomplete():
            self._schedule(str(row["release_id"]), snapshot=None, actor=None)

    def _schedule(
        self,
        release_id: str,
        snapshot: dict[str, Any] | None,
        actor: str | None,
    ) -> None:
        task = asyncio.create_task(
            self.run_release(release_id, snapshot=snapshot, actor=actor)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def run_release(
        self,
        release_id: str,
        *,
        snapshot: dict[str, Any] | None,
        actor: str | None,
    ) -> None:
        row = await self._repo.get(release_id)
        if row is None or row["status"] in _TERMINAL_STATUSES:
            return

        checkpoint = _checkpoint(row)
        if checkpoint == "rolling_back":
            await self._resume_rollback(release_id)
            return

        if snapshot is None and checkpoint in (
            "requested",
            "golden_publishing",
            "golden_validating",
        ):
            snapshot = self._load_snapshot(row["snapshot_ref"])
            if snapshot is None:
                await self._repo.fail(
                    release_id,
                    code="SNAPSHOT_NOT_AVAILABLE_AFTER_RESTART",
                    message=(
                        "Coordinator restarted before Golden materialized the "
                        "campaign YAML"
                    ),
                )
                await self._notify_terminal(release_id)
                return

        try:
            await self._run_release_steps(release_id, snapshot=snapshot, actor=actor)
        except RuntimeValidationError as exc:
            await self._discard_prepared_if_needed(release_id)
            await self._repo.fail(
                release_id,
                code="RUNTIME_VALIDATION_FAILED",
                message=str(exc.validation_report),
                checkpoint="cortex_failed",
            )
            await self._notify_terminal(release_id)
        except RemoteServiceError as exc:
            row = await self._repo.get(release_id)
            if row and _checkpoint(row) == "runtime_activated":
                await self._rollback_after_activation(release_id, exc)
            else:
                await self._repo.fail(release_id, code=exc.code, message=exc.message)
                await self._notify_terminal(release_id)
        except Exception as exc:  # pragma: no cover - defensive safety net
            row = await self._repo.get(release_id)
            if row and _checkpoint(row) == "runtime_activated":
                await self._rollback_after_activation(
                    release_id,
                    RemoteServiceError(
                        "CORTEX_ACTIVATION_FAILED",
                        str(exc),
                        None,
                    ),
                )
                return
            logger.exception("release workflow failed", extra={"release_id": release_id})
            await self._repo.fail(
                release_id,
                code=type(exc).__name__,
                message=str(exc),
            )
            await self._notify_terminal(release_id)

    async def _run_release_steps(
        self,
        release_id: str,
        *,
        snapshot: dict[str, Any] | None,
        actor: str | None,
    ) -> None:
        row = await self._repo.get(release_id)
        if row is None:
            return

        campaign_id = row["campaign_id"]
        campaign_name = _campaign_name(
            campaign_id,
            snapshot,
            persisted_name=_row_get(row, "golden_campaign_name"),
        )
        checkpoint = _checkpoint(row)

        if checkpoint in ("requested", "golden_publishing", "golden_validating"):
            if snapshot is None:
                raise ValueError("CAMPAIGN_PAYLOAD_NOT_AVAILABLE")

            await self._repo.advance(
                release_id,
                "golden_publishing",
                golden_campaign_name=campaign_name,
            )
            publish_result = await self._retry(
                lambda: self._golden.publish_campaign(
                    name=campaign_name,
                    payload=snapshot,
                )
            )
            row = await self._repo.advance(
                release_id,
                "golden_validating",
                golden_http_status=publish_result.status_code,
            )

            validation = await self._retry(
                lambda: self._golden.validate_campaign(name=campaign_name)
            )
            row = await self._repo.advance(
                release_id,
                "golden_ok",
                golden_http_status=validation.status_code,
                golden_validation_report=validation.response_body,
            )
            checkpoint = _checkpoint(row)

        if checkpoint in ("golden_ok", "runtime_preparing"):
            materialized = self._load_materialized_yaml(campaign_name)
            row = await self._repo.advance(
                release_id,
                "runtime_preparing",
                yaml_sha256=materialized.yaml_sha256,
                artifact_ref=materialized.ref,
            )
            runtime = await self._runtime.prepare(
                RuntimePrepareRequest(
                    release_id=release_id,
                    campaign_id=campaign_id,
                    yaml_blob=materialized.yaml_blob,
                    yaml_sha256=materialized.yaml_sha256,
                    descriptor={},
                    artifact_ref=materialized.ref,
                    renderer_version="goldenbridge-materialized-yaml",
                    actor=actor,
                )
            )
            row = await self._repo.advance(
                release_id,
                "runtime_prepared",
                runtime_prepare_token=runtime["runtime_version_token"],
                runtime_version_id=runtime["runtime_version_id"],
                cortex_http_status=200,
            )
            checkpoint = _checkpoint(row)

        if checkpoint in ("runtime_prepared", "runtime_activating", "runtime_activated"):
            if checkpoint != "runtime_activated":
                row = await self._repo.advance(release_id, "runtime_activating")
                activated = await self._runtime.activate(
                    str(row["runtime_prepare_token"]),
                    release_id,
                )
                row = await self._repo.advance(
                    release_id,
                    "runtime_activated",
                    runtime_version_id=activated["runtime_version_id"],
                    previous_runtime_version_id=activated.get("previous_runtime_version_id"),
                    previous_release_id=activated.get("previous_release_id"),
                    previous_yaml_sha256=activated.get("previous_yaml_sha256"),
                    cortex_http_status=200,
                )
            await self._runtime.set_traffic(campaign_id, release_id, True)
            await self._repo.complete(release_id, "published", "done")
            await self._notify_terminal(release_id)

    async def _discard_prepared_if_needed(self, release_id: str) -> None:
        row = await self._repo.get(release_id)
        if not row:
            return
        if _checkpoint(row) in ("runtime_preparing", "runtime_prepared"):
            try:
                await self._runtime.discard_prepared(release_id)
            except Exception:
                logger.warning(
                    "discard_prepared failed after Cortex validation error",
                    extra={"release_id": release_id},
                )

    async def _rollback_after_activation(
        self,
        release_id: str,
        exc: RemoteServiceError,
    ) -> None:
        row = await self._repo.advance(
            release_id,
            "rolling_back",
            status="in_progress",
            last_error_code=exc.code,
            last_error_message=exc.message,
        )
        try:
            await self._runtime.rollback(
                campaign_id=row["campaign_id"],
                release_id=release_id,
                expected_runtime_version_id=row["runtime_version_id"],
                to_runtime_version_id=row["previous_runtime_version_id"],
            )
        except Exception as rollback_exc:
            await self._repo.fail(
                release_id,
                code="ROLLBACK_FAILED",
                message=str(rollback_exc),
                status="recovery_required",
                checkpoint="rollback_failed",
            )
            await self._notify_terminal(release_id)
            return

        await self._repo.fail(
            release_id,
            code=exc.code,
            message=exc.message,
            checkpoint="cortex_failed",
        )
        await self._notify_terminal(release_id)

    async def _resume_rollback(self, release_id: str) -> None:
        row = await self._repo.get(release_id)
        if not row:
            return
        try:
            await self._runtime.rollback(
                campaign_id=row["campaign_id"],
                release_id=release_id,
                expected_runtime_version_id=row["runtime_version_id"],
                to_runtime_version_id=row["previous_runtime_version_id"],
            )
        except Exception as rollback_exc:
            await self._repo.fail(
                release_id,
                code="ROLLBACK_FAILED",
                message=str(rollback_exc),
                status="recovery_required",
                checkpoint="rollback_failed",
            )
            await self._notify_terminal(release_id)
            return

        await self._repo.fail(
            release_id,
            code=row["last_error_code"] or "ROLLBACK_AFTER_RESTART",
            message=row["last_error_message"] or "Rollback resumed after restart",
            checkpoint="cortex_failed",
        )
        await self._notify_terminal(release_id)

    async def _notify_terminal(self, release_id: str) -> None:
        row = await self._repo.get(release_id)
        if not row:
            return
        try:
            await self._admin_projection.release_completed(
                release_id=release_id,
                campaign_id=row["campaign_id"],
                status=row["status"],
                checkpoint=row["checkpoint"],
                last_error_code=row["last_error_code"],
                last_error_message=row["last_error_message"],
            )
        except RemoteServiceError:
            if row["status"] == "published":
                logger.warning(
                    "admin callback failed after publish",
                    extra={"release_id": release_id},
                )
            else:
                logger.warning("admin callback failed", extra={"release_id": release_id})

    async def _retry(self, factory):
        delays = (1, 4, 16)
        last_exc = None
        for delay in (0, *delays):
            if delay:
                await asyncio.sleep(delay)
            try:
                return await factory()
            except RemoteServiceError as exc:
                last_exc = exc
                if exc.status_code is not None and 400 <= exc.status_code < 500:
                    raise
            except Exception as exc:
                last_exc = exc
        raise last_exc

    def _persist_snapshot(
        self,
        release_id: str,
        snapshot: dict[str, Any],
        snapshot_sha256: str,
    ) -> str | None:
        if self._snapshot_dir is None:
            return None
        self._snapshot_dir.mkdir(parents=True, exist_ok=True)
        target = self._snapshot_dir / f"{release_id}.json"
        tmp = self._snapshot_dir / f".{release_id}.tmp"
        payload = {
            "release_id": release_id,
            "snapshot_sha256": snapshot_sha256,
            "snapshot": snapshot,
        }
        tmp.write_text(
            json.dumps(payload, sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(tmp, target)
        return str(target)

    def _load_snapshot(self, snapshot_ref: str | None) -> dict[str, Any] | None:
        if not snapshot_ref:
            return None
        path = Path(snapshot_ref)
        if not path.exists():
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
        snapshot = payload.get("snapshot")
        expected = payload.get("snapshot_sha256")
        if expected and _snapshot_sha256(snapshot) != expected:
            raise ValueError("SNAPSHOT_SHA256_MISMATCH")
        return snapshot

    def _load_materialized_yaml(self, campaign_name: str) -> MaterializedYaml:
        if self._golden_campaigns_dir is None:
            raise ValueError("GOLDEN_CAMPAIGNS_DIR_NOT_CONFIGURED")

        safe_name = _safe_campaign_name(campaign_name)
        base = self._golden_campaigns_dir.resolve()
        path = (base / f"{safe_name}.yaml").resolve()
        if path.parent != base:
            raise ValueError("GOLDEN_CAMPAIGN_PATH_OUTSIDE_BASE")
        if not path.exists():
            raise FileNotFoundError(f"Materialized Golden YAML not found: {path}")

        raw = path.read_bytes()
        yaml_blob = raw.decode("utf-8")
        return MaterializedYaml(
            ref=str(path),
            yaml_blob=yaml_blob,
            yaml_sha256=hashlib.sha256(raw).hexdigest(),
        )


def _record_to_response(row: Any) -> dict[str, Any]:
    return {
        "release_id": str(row["release_id"]),
        "campaign_id": row["campaign_id"],
        "status": row["status"],
        "checkpoint": row["checkpoint"],
        "last_error_code": _row_get(row, "last_error_code"),
        "last_error_message": _row_get(row, "last_error_message"),
        "created_at": _optional_str(row, "created_at"),
        "updated_at": _optional_str(row, "updated_at"),
        "completed_at": _optional_str(row, "completed_at"),
    }


def _optional_str(row: Any, key: str) -> str | None:
    value = _row_get(row, key)
    return str(value) if value is not None else None


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    try:
        if hasattr(row, "get"):
            return row.get(key, default)
        return row[key]
    except KeyError:
        return default


def _checkpoint(row: Any) -> str:
    checkpoint = str(row["checkpoint"])
    return _LEGACY_CHECKPOINT_ALIASES.get(checkpoint, checkpoint)


def _campaign_name(
    campaign_id: str,
    snapshot: dict[str, Any] | None,
    *,
    persisted_name: str | None = None,
) -> str:
    name = persisted_name or (snapshot or {}).get("name") or campaign_id
    return _safe_campaign_name(str(name))


def _safe_campaign_name(name: str) -> str:
    if name.endswith((".yaml", ".yml")):
        name = name.rsplit(".", 1)[0]
    if not _SAFE_CAMPAIGN_NAME.match(name):
        raise ValueError("INVALID_GOLDEN_CAMPAIGN_NAME")
    return name


def _snapshot_sha256(snapshot: dict[str, Any] | None) -> str:
    return hashlib.sha256(
        json.dumps(snapshot or {}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
