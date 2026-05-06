-- ============================================================
-- Cortex runtime activation + thin release coordinator
-- ============================================================

CREATE TABLE IF NOT EXISTS runtime_version (
    runtime_version_id BIGSERIAL PRIMARY KEY,
    release_id TEXT NOT NULL UNIQUE,
    campaign_id TEXT NOT NULL REFERENCES campaigns(campaign_id) ON DELETE RESTRICT,
    yaml_sha256 TEXT NOT NULL,
    yaml_blob TEXT NOT NULL,
    descriptor JSONB NOT NULL DEFAULT '{}'::jsonb,
    renderer_version TEXT,
    decision_rules_version INT NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'validated', 'active', 'retired', 'invalid')),
    validation_passed BOOLEAN NOT NULL DEFAULT FALSE,
    validation_report JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    validated_at TIMESTAMPTZ,
    activated_at TIMESTAMPTZ,
    created_by TEXT,
    UNIQUE (campaign_id, runtime_version_id)
);

CREATE TABLE IF NOT EXISTS campaign_state_resolution_policy (
    runtime_version_id BIGINT NOT NULL
        REFERENCES runtime_version(runtime_version_id)
        ON DELETE CASCADE,
    state TEXT NOT NULL,
    resolution_mode TEXT NOT NULL
        CHECK (resolution_mode IN (
            'router_mapping',
            'llm_extractor',
            'llm_decision',
            'terminal',
            'disabled'
        )),
    llm_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (runtime_version_id, state)
);

CREATE TABLE IF NOT EXISTS campaign_intent_mapping (
    runtime_version_id BIGINT NOT NULL,
    state TEXT NOT NULL,
    router_intent TEXT NOT NULL,
    engine_intent TEXT NOT NULL,
    PRIMARY KEY (runtime_version_id, state, router_intent),
    FOREIGN KEY (runtime_version_id, state)
        REFERENCES campaign_state_resolution_policy(runtime_version_id, state)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS campaign_activation_registry (
    campaign_id TEXT PRIMARY KEY
        REFERENCES campaigns(campaign_id) ON DELETE RESTRICT,
    active_runtime_version_id BIGINT NOT NULL,
    ready_for_traffic BOOLEAN NOT NULL DEFAULT FALSE,
    activated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    activated_by TEXT NOT NULL,
    FOREIGN KEY (campaign_id, active_runtime_version_id)
        REFERENCES runtime_version(campaign_id, runtime_version_id)
        ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS publish_attempt (
    release_id UUID PRIMARY KEY,
    campaign_id TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN (
            'requested',
            'in_progress',
            'published',
            'failed',
            'recovery_required',
            'cancelled'
        )),
    checkpoint TEXT NOT NULL
        CHECK (checkpoint IN (
            'requested',
            'golden_publishing',
            'golden_validating',
            'golden_ok',
            'artifact_preparing',
            'artifact_prepared',
            'runtime_preparing',
            'runtime_prepared',
            'runtime_activating',
            'runtime_activated',
            'artifact_syncing',
            'artifact_synced',
            'notifying_admin',
            'done',
            'rolling_back',
            'rolled_back',
            'cortex_failed',
            'rollback_failed',
            'cancel_cleanup_failed'
        )),
    snapshot_ref TEXT,
    snapshot_sha256 TEXT,
    golden_campaign_name TEXT,
    golden_http_status INT,
    cortex_http_status INT,
    artifact_ref TEXT,
    yaml_sha256 TEXT,
    runtime_prepare_token TEXT,
    runtime_version_id BIGINT,
    previous_runtime_version_id BIGINT,
    last_error_code TEXT,
    last_error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);

ALTER TABLE publish_attempt
    ADD COLUMN IF NOT EXISTS artifact_descriptor JSONB;

ALTER TABLE publish_attempt
    ADD COLUMN IF NOT EXISTS golden_campaign_name TEXT;
ALTER TABLE publish_attempt
    ADD COLUMN IF NOT EXISTS golden_http_status INT;
ALTER TABLE publish_attempt
    ADD COLUMN IF NOT EXISTS cortex_http_status INT;
ALTER TABLE publish_attempt
    ADD COLUMN IF NOT EXISTS golden_validation_report JSONB;

ALTER TABLE publish_attempt
    ADD COLUMN IF NOT EXISTS previous_release_id TEXT;
ALTER TABLE publish_attempt
    ADD COLUMN IF NOT EXISTS previous_yaml_sha256 TEXT;

ALTER TABLE publish_attempt
    DROP CONSTRAINT IF EXISTS publish_attempt_checkpoint_check;

ALTER TABLE publish_attempt
    ADD CONSTRAINT publish_attempt_checkpoint_check
    CHECK (checkpoint IN (
        'requested',
        'golden_publishing',
        'golden_validating',
        'golden_ok',
        'artifact_preparing',
        'artifact_prepared',
        'runtime_preparing',
        'runtime_prepared',
        'runtime_activating',
        'runtime_activated',
        'artifact_syncing',
        'artifact_synced',
        'notifying_admin',
        'done',
        'rolling_back',
        'rolled_back',
        'cortex_failed',
        'rollback_failed',
        'cancel_cleanup_failed'
    ));

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'fk_publish_attempt_campaign'
    ) THEN
        ALTER TABLE publish_attempt
            ADD CONSTRAINT fk_publish_attempt_campaign
            FOREIGN KEY (campaign_id)
            REFERENCES campaigns(campaign_id)
            ON DELETE RESTRICT;
    END IF;
END $$;

COMMENT ON COLUMN publish_attempt.runtime_version_id IS
    'Referencia lógica a runtime_version. FK omitida intencionalmente
     para permitir cleanup de runtimes inválidos sin borrar auditoría.';

COMMENT ON COLUMN publish_attempt.release_id IS
    'UUID en publish_attempt, TEXT en runtime_version. Compatibles
     via conversión a string. Unificar a UUID en runtime_version
     en migración futura.';

CREATE UNIQUE INDEX IF NOT EXISTS uq_publish_in_flight
    ON publish_attempt (campaign_id)
    WHERE status IN ('requested', 'in_progress');

CREATE INDEX IF NOT EXISTS idx_publish_status_updated
    ON publish_attempt (status, updated_at);

CREATE INDEX IF NOT EXISTS idx_runtime_campaign_status
    ON runtime_version (campaign_id, status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_mapping_runtime_state_router
    ON campaign_intent_mapping (runtime_version_id, state, router_intent);

CREATE INDEX IF NOT EXISTS idx_rules_active_version_lookup
    ON decision_rules (campaign_id, version, state, intent)
    WHERE enabled = TRUE;

CREATE OR REPLACE VIEW v_active_runtime AS
SELECT
    ar.campaign_id,
    ar.active_runtime_version_id AS runtime_version_id,
    rv.release_id,
    rv.yaml_sha256,
    rv.decision_rules_version,
    rv.status,
    rv.validation_passed,
    ar.ready_for_traffic,
    ar.activated_at,
    ar.activated_by
FROM campaign_activation_registry ar
JOIN runtime_version rv
  ON rv.runtime_version_id = ar.active_runtime_version_id;
