from __future__ import annotations

import json
from typing import Any

import asyncpg


class RuntimeRepository:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    async def fetch_by_release_id(self, release_id: str) -> asyncpg.Record | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                "SELECT * FROM runtime_version WHERE release_id = $1",
                release_id,
            )

    async def fetch_by_id(self, runtime_version_id: int) -> asyncpg.Record | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                "SELECT * FROM runtime_version WHERE runtime_version_id = $1",
                runtime_version_id,
            )

    async def prepare_runtime(
        self,
        *,
        release_id: str,
        campaign_id: str,
        yaml_blob: str,
        yaml_sha256: str,
        descriptor: dict[str, Any],
        renderer_version: str | None,
        decision_rules_version: int,
        actor: str | None,
        validation_report: dict[str, Any],
        validation_passed: bool,
        policies: list[dict[str, Any]],
        mappings: list[dict[str, Any]],
    ) -> asyncpg.Record:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO campaigns(campaign_id, name)
                    VALUES($1, $1)
                    ON CONFLICT (campaign_id) DO NOTHING
                    """,
                    campaign_id,
                )
                existing = await conn.fetchrow(
                    "SELECT * FROM runtime_version WHERE release_id = $1",
                    release_id,
                )
                if existing:
                    return existing

                row = await conn.fetchrow(
                    """
                    INSERT INTO runtime_version(
                        release_id, campaign_id,
                        yaml_sha256, yaml_blob, descriptor, renderer_version,
                        decision_rules_version,
                        status, validation_passed, validation_report, created_by,
                        validated_at
                    )
                    VALUES(
                        $1, $2, $3, $4, $5::jsonb, $6, $7,
                        $8, $9, $10::jsonb, $11,
                        CASE WHEN $9 THEN now() ELSE NULL END
                    )
                    RETURNING *
                    """,
                    release_id,
                    campaign_id,
                    yaml_sha256,
                    yaml_blob,
                    json.dumps(descriptor),
                    renderer_version,
                    decision_rules_version,
                    "validated" if validation_passed else "invalid",
                    validation_passed,
                    json.dumps(validation_report),
                    actor,
                )

                for policy in policies:
                    await conn.execute(
                        """
                        INSERT INTO campaign_state_resolution_policy(
                            runtime_version_id, state, resolution_mode, llm_config
                        )
                        VALUES($1, $2, $3, $4::jsonb)
                        """,
                        row["runtime_version_id"],
                        policy["state"],
                        policy["resolution_mode"],
                        json.dumps(policy.get("llm_config") or {}),
                    )

                for mapping in mappings:
                    await conn.execute(
                        """
                        INSERT INTO campaign_intent_mapping(
                            runtime_version_id, state, router_intent, engine_intent
                        )
                        VALUES($1, $2, $3, $4)
                        """,
                        row["runtime_version_id"],
                        mapping["state"],
                        mapping["router_intent"],
                        mapping["engine_intent"],
                    )
                return row

    async def mark_invalid(self, release_id: str, reason: str) -> None:
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE runtime_version
                SET status = 'invalid',
                    validation_report = validation_report || jsonb_build_object(
                        'cancelled', true, 'reason', $2::text
                    )
                WHERE release_id = $1
                  AND status IN ('draft', 'validated')
                """,
                release_id,
                reason,
            )

    async def rule_exists(
        self,
        *,
        campaign_id: str,
        version: int,
        state: str,
        intent: str,
    ) -> bool:
        async with self._pool.acquire() as conn:
            value = await conn.fetchval(
                """
                SELECT 1
                FROM decision_rules
                WHERE campaign_id = $1
                  AND version = $2
                  AND state = $3
                  AND intent = $4
                  AND enabled = TRUE
                LIMIT 1
                """,
                campaign_id,
                version,
                state,
                intent,
            )
            return value == 1

    async def activate(
        self,
        token: str,
        release_id: str,
    ) -> tuple[asyncpg.Record, int | None, str | None, str | None]:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                runtime = await conn.fetchrow(
                    "SELECT * FROM runtime_version WHERE runtime_version_id = $1",
                    int(token),
                )
                if runtime is None:
                    raise ValueError("UNKNOWN_RUNTIME_VERSION")
                if runtime["release_id"] != release_id:
                    raise ValueError("RELEASE_ID_MISMATCH")
                if not runtime["validation_passed"] or runtime["status"] not in ("validated", "active"):
                    raise ValueError("NOT_VALIDATED")

                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext($1))",
                    runtime["campaign_id"],
                )
                current = await conn.fetchrow(
                    """
                    SELECT active_runtime_version_id
                    FROM campaign_activation_registry
                    WHERE campaign_id = $1
                    """,
                    runtime["campaign_id"],
                )
                previous_id = current["active_runtime_version_id"] if current else None
                previous_release_id: str | None = None
                previous_yaml_sha256: str | None = None
                if previous_id is not None:
                    prev_row = await conn.fetchrow(
                        """
                        SELECT release_id, yaml_sha256
                        FROM runtime_version
                        WHERE runtime_version_id = $1
                        """,
                        previous_id,
                    )
                    if prev_row:
                        previous_release_id = prev_row["release_id"]
                        previous_yaml_sha256 = prev_row["yaml_sha256"]
                if previous_id == runtime["runtime_version_id"]:
                    return runtime, None, None, None

                if previous_id is not None:
                    await conn.execute(
                        """
                        UPDATE runtime_version
                        SET status = 'retired'
                        WHERE runtime_version_id = $1
                        """,
                        previous_id,
                    )

                row = await conn.fetchrow(
                    """
                    UPDATE runtime_version
                    SET status = 'active', activated_at = now()
                    WHERE runtime_version_id = $1
                    RETURNING *
                    """,
                    runtime["runtime_version_id"],
                )
                await conn.execute(
                    """
                    INSERT INTO campaign_activation_registry(
                        campaign_id, active_runtime_version_id, ready_for_traffic,
                        activated_by
                    )
                    VALUES($1, $2, FALSE, $3)
                    ON CONFLICT (campaign_id)
                    DO UPDATE SET
                        active_runtime_version_id = EXCLUDED.active_runtime_version_id,
                        ready_for_traffic = FALSE,
                        activated_at = now(),
                        activated_by = EXCLUDED.activated_by
                    """,
                    runtime["campaign_id"],
                    runtime["runtime_version_id"],
                    release_id,
                )
                return row, previous_id, previous_release_id, previous_yaml_sha256

    async def rollback(
        self,
        *,
        campaign_id: str,
        expected_runtime_version_id: int | None,
        to_runtime_version_id: int | None,
    ) -> int | None:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext($1))",
                    campaign_id,
                )
                current = await conn.fetchrow(
                    """
                    SELECT active_runtime_version_id
                    FROM campaign_activation_registry
                    WHERE campaign_id = $1
                    """,
                    campaign_id,
                )
                current_id = current["active_runtime_version_id"] if current else None
                if current_id is None:
                    return None

                target_id = to_runtime_version_id
                if target_id is None:
                    target_id = await conn.fetchval(
                        """
                        SELECT runtime_version_id
                        FROM campaign_activation_history
                        WHERE campaign_id = $1
                          AND runtime_version_id <> $2
                        ORDER BY activated_at DESC
                        LIMIT 1
                    """,
                        campaign_id,
                        current_id,
                    )

                if target_id is not None:
                    target_campaign = await conn.fetchval(
                        """
                        SELECT campaign_id
                        FROM runtime_version
                        WHERE runtime_version_id = $1
                        """,
                        target_id,
                    )
                    if target_campaign != campaign_id:
                        raise ValueError("ROLLBACK_TARGET_CAMPAIGN_MISMATCH")

                if target_id is not None and current_id == target_id:
                    return target_id

                if (
                    expected_runtime_version_id is not None
                    and current_id != expected_runtime_version_id
                ):
                    raise ValueError("ROLLBACK_CURRENT_MISMATCH")

                await conn.execute(
                    """
                    UPDATE runtime_version
                    SET status = 'retired'
                    WHERE runtime_version_id = $1
                    """,
                    current_id,
                )

                if target_id is None:
                    await conn.execute(
                        "DELETE FROM campaign_activation_registry WHERE campaign_id = $1",
                        campaign_id,
                    )
                    return None

                await conn.execute(
                    """
                    UPDATE runtime_version
                    SET status = 'active', activated_at = now()
                    WHERE runtime_version_id = $1
                    """,
                    target_id,
                )
                await conn.execute(
                    """
                    UPDATE campaign_activation_registry
                    SET active_runtime_version_id = $2,
                        ready_for_traffic = FALSE,
                        activated_at = now(),
                        activated_by = 'rollback'
                    WHERE campaign_id = $1
                    """,
                    campaign_id,
                    target_id,
                )
                return target_id

    async def resolve_active_mapping(
        self,
        *,
        campaign_id: str,
        state: str,
        router_intent: str,
    ) -> asyncpg.Record | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                """
                SELECT rv.runtime_version_id,
                       rv.decision_rules_version,
                       rv.status,
                       rv.validation_passed,
                       ar.ready_for_traffic,
                       m.engine_intent
                FROM campaign_activation_registry ar
                JOIN runtime_version rv
                  ON rv.campaign_id = ar.campaign_id
                 AND rv.runtime_version_id = ar.active_runtime_version_id
                JOIN campaign_intent_mapping m
                  ON m.runtime_version_id = rv.runtime_version_id
                 AND m.state = $2
                 AND m.router_intent = $3
                WHERE ar.campaign_id = $1
                """,
                campaign_id,
                state,
                router_intent,
            )

    async def set_traffic(
        self,
        campaign_id: str,
        release_id: str,
        enabled: bool,
    ) -> asyncpg.Record:
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext($1))",
                    campaign_id,
                )
                row = await conn.fetchrow(
                    """
                    UPDATE campaign_activation_registry ar
                    SET ready_for_traffic = $3
                    FROM runtime_version rv
                    WHERE ar.campaign_id = $1
                      AND rv.campaign_id = ar.campaign_id
                      AND rv.runtime_version_id = ar.active_runtime_version_id
                      AND rv.release_id = $2
                    RETURNING ar.ready_for_traffic, ar.activated_at
                    """,
                    campaign_id,
                    release_id,
                    enabled,
                )
                if row is None:
                    raise ValueError("RELEASE_ID_MISMATCH_OR_NO_ACTIVE_RUNTIME")
                return row

    async def get_active(self, campaign_id: str) -> asyncpg.Record | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                """
                SELECT ar.campaign_id, rv.runtime_version_id, rv.release_id,
                       rv.yaml_sha256, rv.yaml_blob, ar.ready_for_traffic,
                       ar.activated_at
                FROM campaign_activation_registry ar
                JOIN runtime_version rv
                  ON rv.runtime_version_id = ar.active_runtime_version_id
                WHERE ar.campaign_id = $1
                """,
                campaign_id,
            )

    async def list_active(self) -> list[asyncpg.Record]:
        async with self._pool.acquire() as conn:
            return await conn.fetch(
                """
                SELECT ar.campaign_id, rv.runtime_version_id, rv.release_id,
                       rv.yaml_sha256, ar.ready_for_traffic, ar.activated_at
                FROM campaign_activation_registry ar
                JOIN runtime_version rv
                  ON rv.runtime_version_id = ar.active_runtime_version_id
                ORDER BY ar.campaign_id
                """
            )
