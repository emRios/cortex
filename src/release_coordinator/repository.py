from __future__ import annotations

import json
from datetime import timezone
from typing import Any

import asyncpg


_JSONB_FIELDS = frozenset({"artifact_descriptor", "golden_validation_report"})


IN_FLIGHT_STATUSES = ("requested", "in_progress")
TERMINAL_STATUSES = ("published", "failed", "recovery_required", "cancelled")


class ActivePublishInProgress(Exception):
    def __init__(self, release_id: str):
        super().__init__("ACTIVE_PUBLISH_IN_PROGRESS")
        self.release_id = release_id


class ReleaseRepository:
    def __init__(self, pool: asyncpg.Pool):
        self._pool = pool

    async def create(
        self,
        *,
        release_id: str,
        campaign_id: str,
        snapshot_ref: str | None,
        snapshot_sha256: str | None,
        golden_campaign_name: str | None = None,
    ) -> asyncpg.Record:
        async with self._pool.acquire() as conn:
            existing = await conn.fetchrow(
                """
                SELECT release_id FROM publish_attempt
                WHERE campaign_id = $1
                  AND status IN ('requested', 'in_progress')
                LIMIT 1
                """,
                campaign_id,
            )
            if existing:
                raise ActivePublishInProgress(str(existing["release_id"]))
            await conn.execute(
                """
                INSERT INTO campaigns (campaign_id, name)
                VALUES ($1, $2)
                ON CONFLICT (campaign_id) DO NOTHING
                """,
                campaign_id,
                golden_campaign_name or campaign_id,
            )
            return await conn.fetchrow(
                """
                INSERT INTO publish_attempt(
                    release_id, campaign_id, status, checkpoint,
                    snapshot_ref, snapshot_sha256, golden_campaign_name
                )
                VALUES($1, $2, 'requested', 'requested', $3, $4, $5)
                RETURNING *
                """,
                release_id,
                campaign_id,
                snapshot_ref,
                snapshot_sha256,
                golden_campaign_name,
            )

    async def get(self, release_id: str) -> asyncpg.Record | None:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                "SELECT * FROM publish_attempt WHERE release_id = $1",
                release_id,
            )

    async def list_incomplete(self) -> list[asyncpg.Record]:
        async with self._pool.acquire() as conn:
            return await conn.fetch(
                """
                SELECT * FROM publish_attempt
                WHERE status IN ('requested', 'in_progress')
                ORDER BY created_at
                """
            )

    async def advance(
        self,
        release_id: str,
        checkpoint: str,
        **fields: Any,
    ) -> asyncpg.Record:
        updates = {"checkpoint": checkpoint, "status": fields.pop("status", "in_progress")}
        updates.update({k: v for k, v in fields.items() if v is not None})
        assignments = []
        values: list[Any] = []
        for idx, (key, value) in enumerate(updates.items(), start=2):
            if key in _JSONB_FIELDS:
                assignments.append(f"{key} = ${idx}::jsonb")
                values.append(
                    value if isinstance(value, str) else json.dumps(value)
                )
            else:
                assignments.append(f"{key} = ${idx}")
                values.append(value)
        sql = f"""
            UPDATE publish_attempt
            SET {", ".join(assignments)}, updated_at = now()
            WHERE release_id = $1
            RETURNING *
        """
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(sql, release_id, *values)

    async def complete(self, release_id: str, status: str, checkpoint: str) -> asyncpg.Record:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                """
                UPDATE publish_attempt
                SET status = $2, checkpoint = $3,
                    updated_at = now(), completed_at = now()
                WHERE release_id = $1
                RETURNING *
                """,
                release_id,
                status,
                checkpoint,
            )

    async def fail(
        self,
        release_id: str,
        *,
        code: str,
        message: str,
        status: str = "failed",
        checkpoint: str | None = None,
    ) -> asyncpg.Record:
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(
                """
                UPDATE publish_attempt
                SET status = $2,
                    checkpoint = COALESCE($3, checkpoint),
                    last_error_code = $4,
                    last_error_message = $5,
                    updated_at = now(),
                    completed_at = CASE
                        WHEN $2 IN ('failed', 'recovery_required', 'cancelled')
                        THEN now()
                        ELSE completed_at
                    END
                WHERE release_id = $1
                RETURNING *
                """,
                release_id,
                status,
                checkpoint,
                code,
                message,
            )


def record_to_response(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "release_id": str(row["release_id"]),
        "campaign_id": row["campaign_id"],
        "status": row["status"],
        "checkpoint": row["checkpoint"],
        "last_error_code": row["last_error_code"],
        "last_error_message": row["last_error_message"],
        "created_at": _iso(row["created_at"]),
        "updated_at": _iso(row["updated_at"]),
        "completed_at": _iso(row["completed_at"]),
    }


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "astimezone"):
        return value.astimezone(timezone.utc).isoformat()
    return str(value)
