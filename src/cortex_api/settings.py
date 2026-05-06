from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CortexApiSettings:
    database_url: str
    golden_bridge_api_url: str
    golden_campaigns_dir: str
    admin_release_callback_url: str
    release_snapshot_dir: str
    classifier_bundle_path: str
    request_timeout_s: float = 10.0


def load_settings() -> CortexApiSettings:
    return CortexApiSettings(
        database_url=os.getenv(
            "CORTEX_DATABASE_URL",
            os.getenv(
                "DATABASE_URL",
                "postgresql://de_user:de_pass@localhost:5432/decision_engine",
            ),
        ),
        golden_bridge_api_url=os.getenv(
            "GOLDEN_BRIDGE_API_URL",
            os.getenv("ARTIFACT_SERVICE_API_URL", "http://localhost:8765/api"),
        ).rstrip("/"),
        golden_campaigns_dir=os.getenv(
            "GOLDEN_CAMPAIGNS_DIR",
            str(Path(__file__).resolve().parents[3] / "GoldenBridge" / "campaigns"),
        ),
        admin_release_callback_url=os.getenv(
            "ADMIN_RELEASE_CALLBACK_URL",
            "http://localhost:8000/api/v1/internal/releases/callback",
        ),
        release_snapshot_dir=os.getenv(
            "RELEASE_COORDINATOR_SNAPSHOT_DIR",
            "data/release_snapshots",
        ),
        classifier_bundle_path=os.getenv(
            "CORTEX_CLASSIFIER_BUNDLE_PATH",
            "models/intent_router_v1",
        ),
        request_timeout_s=float(os.getenv("CORTEX_HTTP_TIMEOUT_S", "10")),
    )
