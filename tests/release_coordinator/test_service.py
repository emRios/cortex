from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from cortex_runtime.errors import RuntimeValidationError
from release_coordinator.clients import RemoteServiceError
from release_coordinator.schemas import (
    GoldenCampaignPublishResult,
    GoldenCampaignValidationResult,
)
from release_coordinator.service import ReleaseCoordinatorService


YAML_BLOB = """name: bam_mora30
flow_config:
  initial_state: S1
flow:
  S1:
    transitions:
      greet: S2
  S2:
    is_terminal: true
"""


class FakeRepo:
    def __init__(self):
        self.row = {
            "release_id": "rel-1",
            "campaign_id": "bam_mora30",
            "golden_campaign_name": "bam_mora30",
            "status": "requested",
            "checkpoint": "requested",
            "snapshot_ref": None,
            "snapshot_sha256": "snap",
            "artifact_ref": None,
            "yaml_sha256": None,
            "runtime_prepare_token": None,
            "runtime_version_id": None,
            "previous_runtime_version_id": None,
            "previous_release_id": None,
            "previous_yaml_sha256": None,
            "last_error_code": None,
            "last_error_message": None,
        }
        self.checkpoint_history: list[str] = []

    async def get(self, release_id):
        return self.row

    async def advance(self, release_id, checkpoint, **fields):
        self.row["checkpoint"] = checkpoint
        self.checkpoint_history.append(checkpoint)
        self.row["status"] = fields.pop("status", "in_progress")
        self.row.update({k: v for k, v in fields.items() if v is not None})
        return self.row

    async def complete(self, release_id, status, checkpoint):
        self.row["status"] = status
        self.row["checkpoint"] = checkpoint
        self.checkpoint_history.append(checkpoint)
        return self.row

    async def fail(self, release_id, *, code, message, status="failed", checkpoint=None):
        self.row["status"] = status
        if checkpoint:
            self.row["checkpoint"] = checkpoint
            self.checkpoint_history.append(checkpoint)
        self.row["last_error_code"] = code
        self.row["last_error_message"] = message
        return self.row


class FakeGoldenClient:
    def __init__(self, campaigns_dir: Path, *, fail_publish=False, fail_validate=False):
        self.campaigns_dir = campaigns_dir
        self.fail_publish = fail_publish
        self.fail_validate = fail_validate
        self.publish_calls: list[dict] = []
        self.validate_calls: list[str] = []

    async def publish_campaign(self, *, name, payload):
        self.publish_calls.append({"name": name, "payload": payload})
        if self.fail_publish:
            raise RemoteServiceError("GB_UPDATE_CAMPAIGN_FAILED", "boom", 500)
        self.campaigns_dir.mkdir(parents=True, exist_ok=True)
        (self.campaigns_dir / f"{name}.yaml").write_bytes(
            YAML_BLOB.encode("utf-8")
        )
        return GoldenCampaignPublishResult(
            name=name,
            operation="update",
            status_code=200,
            response_body={"file": f"{name}.yaml"},
        )

    async def validate_campaign(self, *, name):
        self.validate_calls.append(name)
        if self.fail_validate:
            raise RemoteServiceError("GB_VALIDATE_FAILED", "{'valid': false}", 200)
        return GoldenCampaignValidationResult(
            name=name,
            valid=True,
            status_code=200,
            response_body={"valid": True},
        )


class FakeRuntime:
    def __init__(
        self,
        *,
        fail_rollback=False,
        fail_set_traffic=False,
        fail_prepare_with_validation=False,
    ):
        self.rollback_called = False
        self.fail_rollback = fail_rollback
        self.fail_set_traffic = fail_set_traffic
        self.fail_prepare_with_validation = fail_prepare_with_validation
        self.set_traffic_calls: list[tuple[str, str, bool]] = []
        self.discard_prepared_calls: list[str] = []
        self.prepare_calls: list = []

    async def prepare(self, payload):
        self.prepare_calls.append(payload)
        if self.fail_prepare_with_validation:
            raise RuntimeValidationError(
                {"status": "invalid", "errors": [{"code": "test_forced_failure"}]}
            )
        return {"runtime_version_token": "10", "runtime_version_id": 10}

    async def activate(self, token, release_id):
        return {
            "runtime_version_id": 10,
            "previous_runtime_version_id": 9,
            "previous_release_id": "prev-release-id",
            "previous_yaml_sha256": "prev-sha256",
        }

    async def rollback(self, **kwargs):
        self.rollback_called = True
        if self.fail_rollback:
            raise RuntimeError("rollback failed")
        return {"rolled_back_to_runtime_version_id": None}

    async def set_traffic(self, campaign_id, release_id, enabled):
        self.set_traffic_calls.append((campaign_id, release_id, enabled))
        if self.fail_set_traffic:
            raise RemoteServiceError("RUNTIME_SET_TRAFFIC_FAILED", "boom", 500)
        return {"ready_for_traffic": enabled}

    async def discard_prepared(self, release_id):
        self.discard_prepared_calls.append(release_id)


class FakeAdminProjection:
    def __init__(self):
        self.calls = []

    async def release_completed(self, **kwargs):
        self.calls.append(kwargs)


def _service(
    tmp_path,
    *,
    repo=None,
    golden=None,
    runtime=None,
    admin=None,
):
    campaigns_dir = tmp_path / "campaigns"
    return ReleaseCoordinatorService(
        repository=repo or FakeRepo(),
        golden_client=golden or FakeGoldenClient(campaigns_dir),
        runtime=runtime or FakeRuntime(),
        admin_projection=admin or FakeAdminProjection(),
        golden_campaigns_dir=campaigns_dir,
    )


@pytest.mark.asyncio
async def test_release_happy_path_publishes_golden_then_prepares_from_materialized_yaml(tmp_path):
    repo = FakeRepo()
    runtime = FakeRuntime()
    golden = FakeGoldenClient(tmp_path / "campaigns")
    admin = FakeAdminProjection()
    service = _service(
        tmp_path,
        repo=repo,
        golden=golden,
        runtime=runtime,
        admin=admin,
    )

    await service.run_release("rel-1", snapshot={"name": "bam_mora30"}, actor="tester")

    assert golden.publish_calls == [
        {"name": "bam_mora30", "payload": {"name": "bam_mora30"}}
    ]
    assert golden.validate_calls == ["bam_mora30"]
    assert repo.row["status"] == "published"
    assert repo.row["checkpoint"] == "done"
    assert repo.checkpoint_history == [
        "golden_publishing",
        "golden_validating",
        "golden_ok",
        "runtime_preparing",
        "runtime_prepared",
        "runtime_activating",
        "runtime_activated",
        "done",
    ]
    prepare_payload = runtime.prepare_calls[0]
    assert prepare_payload.yaml_blob == YAML_BLOB
    assert prepare_payload.yaml_sha256 == hashlib.sha256(
        YAML_BLOB.encode("utf-8")
    ).hexdigest()
    assert prepare_payload.descriptor == {}
    assert runtime.set_traffic_calls == [("bam_mora30", "rel-1", True)]
    assert admin.calls[-1]["status"] == "published"


@pytest.mark.asyncio
async def test_golden_validation_failure_stops_before_cortex(tmp_path):
    repo = FakeRepo()
    runtime = FakeRuntime()
    service = _service(
        tmp_path,
        repo=repo,
        golden=FakeGoldenClient(tmp_path / "campaigns", fail_validate=True),
        runtime=runtime,
    )

    await service.run_release("rel-1", snapshot={"name": "bam_mora30"}, actor="tester")

    assert runtime.prepare_calls == []
    assert repo.row["status"] == "failed"
    assert repo.row["checkpoint"] == "golden_validating"
    assert repo.row["last_error_code"] == "GB_VALIDATE_FAILED"


@pytest.mark.asyncio
async def test_cortex_prepare_failure_does_not_call_golden_cleanup(tmp_path):
    repo = FakeRepo()
    runtime = FakeRuntime(fail_prepare_with_validation=True)
    golden = FakeGoldenClient(tmp_path / "campaigns")
    service = _service(tmp_path, repo=repo, golden=golden, runtime=runtime)

    await service.run_release("rel-1", snapshot={"name": "bam_mora30"}, actor="tester")

    assert golden.publish_calls
    assert golden.validate_calls == ["bam_mora30"]
    assert runtime.rollback_called is False
    assert repo.row["status"] == "failed"
    assert repo.row["checkpoint"] == "cortex_failed"
    assert repo.row["last_error_code"] == "RUNTIME_VALIDATION_FAILED"


@pytest.mark.asyncio
async def test_set_traffic_failure_rolls_back_only_cortex(tmp_path):
    repo = FakeRepo()
    runtime = FakeRuntime(fail_set_traffic=True)
    golden = FakeGoldenClient(tmp_path / "campaigns")
    service = _service(tmp_path, repo=repo, golden=golden, runtime=runtime)

    await service.run_release("rel-1", snapshot={"name": "bam_mora30"}, actor="tester")

    assert runtime.set_traffic_calls == [("bam_mora30", "rel-1", True)]
    assert runtime.rollback_called is True
    assert repo.row["status"] == "failed"
    assert repo.row["checkpoint"] == "cortex_failed"
    assert repo.row["last_error_code"] == "RUNTIME_SET_TRAFFIC_FAILED"


@pytest.mark.asyncio
async def test_rollback_failure_marks_recovery_required(tmp_path):
    repo = FakeRepo()
    runtime = FakeRuntime(fail_set_traffic=True, fail_rollback=True)
    service = _service(tmp_path, repo=repo, runtime=runtime)

    await service.run_release("rel-1", snapshot={"name": "bam_mora30"}, actor="tester")

    assert runtime.rollback_called is True
    assert repo.row["status"] == "recovery_required"
    assert repo.row["checkpoint"] == "rollback_failed"
    assert repo.row["last_error_code"] == "ROLLBACK_FAILED"


@pytest.mark.asyncio
async def test_cancel_during_golden_ok_has_no_golden_cleanup(tmp_path):
    repo = FakeRepo()
    repo.row["checkpoint"] = "golden_ok"
    repo.row["status"] = "in_progress"
    runtime = FakeRuntime()
    service = _service(tmp_path, repo=repo, runtime=runtime)

    cancelled = await service.cancel_release("rel-1")

    assert cancelled is True
    assert runtime.discard_prepared_calls == []
    assert repo.row["status"] == "cancelled"


@pytest.mark.asyncio
async def test_cancel_during_runtime_prepared_discards_only_cortex(tmp_path):
    repo = FakeRepo()
    repo.row["checkpoint"] = "runtime_prepared"
    repo.row["status"] = "in_progress"
    runtime = FakeRuntime()
    service = _service(tmp_path, repo=repo, runtime=runtime)

    cancelled = await service.cancel_release("rel-1")

    assert cancelled is True
    assert runtime.discard_prepared_calls == ["rel-1"]
    assert repo.row["status"] == "cancelled"


@pytest.mark.asyncio
async def test_resume_from_golden_ok_uses_materialized_yaml_without_republishing(tmp_path):
    campaigns_dir = tmp_path / "campaigns"
    campaigns_dir.mkdir()
    (campaigns_dir / "bam_mora30.yaml").write_bytes(YAML_BLOB.encode("utf-8"))
    repo = FakeRepo()
    repo.row["checkpoint"] = "golden_ok"
    repo.row["status"] = "in_progress"
    runtime = FakeRuntime()
    golden = FakeGoldenClient(campaigns_dir)
    service = ReleaseCoordinatorService(
        repository=repo,
        golden_client=golden,
        runtime=runtime,
        admin_projection=FakeAdminProjection(),
        golden_campaigns_dir=campaigns_dir,
    )

    await service.run_release("rel-1", snapshot=None, actor=None)

    assert golden.publish_calls == []
    assert golden.validate_calls == []
    assert runtime.prepare_calls[0].yaml_blob == YAML_BLOB
    assert repo.row["status"] == "published"
    assert repo.row["checkpoint"] == "done"
