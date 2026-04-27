-- ============================================================
-- Decision Engine v2 — Schema
-- Alineado con el contrato del YAML de campaña
-- ============================================================

-- Productos: conocimiento compartido entre campañas
CREATE TABLE products (
    product_code    TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    max_plan_months INT,
    min_payment_pct NUMERIC(5,2),
    interest_rate   NUMERIC(5,2),
    allows_discount BOOLEAN DEFAULT FALSE,
    max_discount_pct NUMERIC(5,2),
    metadata        JSONB DEFAULT '{}',
    updated_at      TIMESTAMPTZ DEFAULT now()
);

-- Campañas
CREATE TABLE campaigns (
    campaign_id     TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    channel         TEXT NOT NULL DEFAULT 'voice',
    active          BOOLEAN DEFAULT TRUE,
    metadata        JSONB DEFAULT '{}',
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);

-- Decision rules: el núcleo
CREATE TABLE decision_rules (
    rule_id         TEXT PRIMARY KEY,
    campaign_id     TEXT NOT NULL REFERENCES campaigns(campaign_id),
    state           TEXT NOT NULL,
    intent          TEXT NOT NULL,
    conditions      JSONB NOT NULL DEFAULT '{}',

    action          TEXT NOT NULL,
    action_params   JSONB DEFAULT '{}',
    product_code    TEXT REFERENCES products(product_code),

    -- v2: destino obligatorio para transiciones @decision_engine
    next_state      TEXT,

    -- v2: strategy_prompt reemplaza a llm_context
    needs_llm       BOOLEAN DEFAULT FALSE,
    strategy_prompt TEXT,

    -- v2: eventos y escalación
    events          JSONB,              -- [{"event_type": "NEGOTIATION_START", "priority": "medium", ...}]
    escalation      JSONB,              -- {"reason": "high_dpd", "target_queue": "supervisor", "priority": "high"}

    priority        INT NOT NULL DEFAULT 10,
    enabled         BOOLEAN DEFAULT TRUE,
    version         INT NOT NULL DEFAULT 1,

    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_rules_lookup ON decision_rules(campaign_id, state, intent)
    WHERE enabled = TRUE;
CREATE INDEX idx_rules_campaign ON decision_rules(campaign_id);

-- Response templates: múltiples variantes por regla
CREATE TABLE response_templates (
    template_id     SERIAL PRIMARY KEY,
    rule_id         TEXT NOT NULL REFERENCES decision_rules(rule_id) ON DELETE CASCADE,
    template_text   TEXT NOT NULL,
    variant         INT NOT NULL DEFAULT 1,
    tone            TEXT DEFAULT 'neutral',

    UNIQUE(rule_id, variant)
);

-- Objection handlers
CREATE TABLE objection_handlers (
    objection_id    TEXT PRIMARY KEY,
    campaign_id     TEXT NOT NULL REFERENCES campaigns(campaign_id),
    objection_type  TEXT NOT NULL,
    segment_filter  TEXT[],
    conditions      JSONB DEFAULT '{}',

    action          TEXT NOT NULL,
    action_params   JSONB DEFAULT '{}',
    response_templates TEXT[] NOT NULL,

    -- v2: campos nuevos
    next_state      TEXT,
    strategy_prompt TEXT,
    needs_llm       BOOLEAN DEFAULT FALSE,
    events          JSONB,

    priority        INT DEFAULT 10,
    enabled         BOOLEAN DEFAULT TRUE,
    updated_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_objections_lookup ON objection_handlers(campaign_id, objection_type)
    WHERE enabled = TRUE;

-- Audit log
CREATE TABLE decision_log (
    log_id          BIGSERIAL PRIMARY KEY,
    trace_id        TEXT NOT NULL,
    session_id      TEXT NOT NULL,
    campaign_id     TEXT NOT NULL,
    customer_id     TEXT,

    state           TEXT NOT NULL,
    intent          TEXT NOT NULL,
    intent_confidence NUMERIC(4,3),

    path            TEXT NOT NULL,
    rule_id         TEXT,
    rule_version    INT,
    action          TEXT,
    next_state      TEXT,
    template_variant INT,

    -- v2: registrar si usó strategy_prompt
    used_strategy_prompt BOOLEAN DEFAULT FALSE,
    events_fired    INT DEFAULT 0,

    customer_context JSONB,
    resolve_ms      NUMERIC(6,2),
    total_turn_ms   NUMERIC(7,2),

    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_log_session ON decision_log(session_id);
CREATE INDEX idx_log_campaign_time ON decision_log(campaign_id, created_at);
CREATE INDEX idx_log_path ON decision_log(path, campaign_id);

-- Vista: cobertura por campaña
CREATE VIEW campaign_coverage AS
SELECT
    campaign_id,
    DATE(created_at) as day,
    COUNT(*) as total_turns,
    COUNT(*) FILTER (WHERE path = 'fast_path') as fast_path_turns,
    COUNT(*) FILTER (WHERE path = 'llm_fallback') as llm_turns,
    COUNT(*) FILTER (WHERE path = 'escalation') as escalation_turns,
    ROUND(100.0 * COUNT(*) FILTER (WHERE path = 'fast_path') / COUNT(*), 1) as fast_path_pct,
    ROUND(AVG(resolve_ms)::numeric, 2) as avg_resolve_ms,
    ROUND(AVG(total_turn_ms)::numeric, 2) as avg_turn_ms
FROM decision_log
GROUP BY campaign_id, DATE(created_at);
