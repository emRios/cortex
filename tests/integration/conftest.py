import os

import asyncpg
import pytest_asyncio

TEST_DSN = os.getenv(
    "CORTEX_TEST_DATABASE_URL",
    "postgresql://cortex_test:cortex_test@localhost:5433/cortex_test",
)

SCHEMA_FILES = [
    "db/schema/001_initial.sql",
    "db/schema/002_runtime_release.sql",
]


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def db_pool():
    pool = await asyncpg.create_pool(TEST_DSN)
    yield pool
    await pool.close()


@pytest_asyncio.fixture(scope="session", autouse=True, loop_scope="session")
async def apply_schema(db_pool):
    async with db_pool.acquire() as conn:
        for path in SCHEMA_FILES:
            sql = open(path).read()
            await conn.execute(sql)


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def clean_tables(db_pool):
    yield
    async with db_pool.acquire() as conn:
        await conn.execute("""
            TRUNCATE TABLE
                publish_attempt,
                campaign_activation_registry,
                campaign_intent_mapping,
                campaign_state_resolution_policy,
                runtime_version,
                decision_rules,
                response_templates,
                objection_handlers,
                campaigns,
                products
            RESTART IDENTITY CASCADE
        """)
