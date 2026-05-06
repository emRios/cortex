import json
import uuid

import pytest


async def test_schema_applied(db_pool):
    async with db_pool.acquire() as conn:
        result = await conn.fetchval("SELECT 1")
    assert result == 1


async def test_mark_invalid_updates_jsonb(db_pool):
    from cortex_runtime.repository import RuntimeRepository

    repo = RuntimeRepository(db_pool)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO campaigns(campaign_id, name) VALUES('test-camp', 'Test')"
        )
        release_id = "release-mark-invalid-test"
        await conn.execute(
            """
            INSERT INTO runtime_version(
                release_id, campaign_id,
                yaml_sha256, yaml_blob, decision_rules_version, status,
                validation_passed, validation_report
            )
            VALUES($1, 'test-camp', 'sha-x', 'yaml: {}', 1,
                   'validated', TRUE, '{}')
            """,
            release_id,
        )
    await repo.mark_invalid(release_id, "cancelled")
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT status, validation_report FROM runtime_version "
            "WHERE release_id = $1",
            release_id,
        )
    assert row["status"] == "invalid"
    report = json.loads(row["validation_report"])
    assert report.get("cancelled") is True
    assert report.get("reason") == "cancelled"


async def test_publish_attempt_fk_campaign(db_pool):
    from release_coordinator.repository import ReleaseRepository

    repo = ReleaseRepository(db_pool)
    with pytest.raises(Exception):
        await repo.create(
            release_id=str(uuid.uuid4()),
            campaign_id="campaign-no-existe",
            snapshot_ref=None,
            snapshot_sha256=None,
        )


async def test_advance_persists_artifact_descriptor(db_pool):
    from release_coordinator.repository import ReleaseRepository

    repo = ReleaseRepository(db_pool)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO campaigns(campaign_id, name) VALUES('camp-adv', 'Adv')"
        )
    release_id = str(uuid.uuid4())
    await repo.create(
        release_id=release_id,
        campaign_id="camp-adv",
        snapshot_ref=None,
        snapshot_sha256=None,
    )
    await repo.advance(
        release_id,
        "artifact_prepared",
        artifact_ref="ref-1",
        yaml_sha256="sha-1",
        artifact_descriptor={"states": ["S1", "S2"], "version": 3},
    )
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT artifact_descriptor FROM publish_attempt "
            "WHERE release_id = $1",
            release_id,
        )
    desc = json.loads(row["artifact_descriptor"])
    assert desc["states"] == ["S1", "S2"]
    assert desc["version"] == 3


async def test_set_traffic_rejects_wrong_release_id(db_pool):
    from cortex_runtime.repository import RuntimeRepository

    repo = RuntimeRepository(db_pool)

    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO campaigns(campaign_id, name) "
            "VALUES('camp-traffic', 'Traffic Test')"
        )
        rv_id = await conn.fetchval(
            """
            INSERT INTO runtime_version(
                release_id, campaign_id,
                yaml_sha256, yaml_blob, decision_rules_version,
                status, validation_passed, validation_report
            )
            VALUES(
                'real-release-id', 'camp-traffic',
                'sha-t', 'yaml: {}', 1,
                'active', TRUE, '{}'
            )
            RETURNING runtime_version_id
            """,
        )
        await conn.execute(
            """
            INSERT INTO campaign_activation_registry(
                campaign_id, active_runtime_version_id,
                ready_for_traffic, activated_by
            )
            VALUES('camp-traffic', $1, FALSE, 'test')
            """,
            rv_id,
        )

    with pytest.raises(ValueError, match="RELEASE_ID_MISMATCH"):
        await repo.set_traffic(
            "camp-traffic",
            "wrong-release-id",
            True,
        )

    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT ready_for_traffic FROM campaign_activation_registry "
            "WHERE campaign_id = 'camp-traffic'"
        )
    assert row["ready_for_traffic"] is False

    await repo.set_traffic("camp-traffic", "real-release-id", True)

    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT ready_for_traffic FROM campaign_activation_registry "
            "WHERE campaign_id = 'camp-traffic'"
        )
    assert row["ready_for_traffic"] is True


async def test_activation_registry_fk_prevents_cross_campaign(db_pool):
    async with db_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO campaigns(campaign_id, name) "
            "VALUES('camp-a', 'A'), ('camp-b', 'B')"
        )
        rv_a = await conn.fetchval(
            """
            INSERT INTO runtime_version(
                release_id, campaign_id,
                yaml_sha256, yaml_blob, decision_rules_version, status,
                validation_passed, validation_report
            )
            VALUES('rel-a', 'camp-a', 'sha-a', 'yaml: {}', 1,
                   'active', TRUE, '{}')
            RETURNING runtime_version_id
            """,
        )
        with pytest.raises(Exception):
            await conn.execute(
                """
                INSERT INTO campaign_activation_registry(
                    campaign_id, active_runtime_version_id,
                    ready_for_traffic, activated_by
                )
                VALUES('camp-b', $1, FALSE, 'test')
                """,
                rv_a,
            )
