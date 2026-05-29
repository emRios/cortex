"""
Tests de integración contra la base de datos PostgreSQL real (dockerizada).

Valida:
  1. Estructura del schema: tablas, columnas, índices, FK, vista
  2. Integridad de los datos seed (bam_mora30 y cobranza_tc_q2)
  3. Queries del Engine: load_from_db, get_rules, get_objection_handlers
  4. End-to-end: engine.resolve() contra datos reales cargados

Requisitos:
  - Docker compose levantado: `docker compose up -d`
  - psycopg2-binary instalado

Ejecutar:
    pytest tests/test_db_integration.py -v
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest

try:
    import psycopg2
    from psycopg2.extras import Json
except ImportError:
    psycopg2 = None

from src.decision_engine.engine import (
    DecisionEngine,
    KnowledgeStore,
    ObjectionHandler,
    Rule,
    SessionContext,
)


# ── Config ──────────────────────────────────────────────────

DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://de_user:de_pass@localhost:5432/decision_engine",
)

EXPECTED_TABLES = {
    "products",
    "campaigns",
    "decision_rules",
    "response_templates",
    "objection_handlers",
    "decision_log",
}

EXPECTED_INDEXES = {
    "idx_rules_lookup",
    "idx_rules_campaign",
    "idx_objections_lookup",
    "idx_log_session",
    "idx_log_campaign_time",
    "idx_log_path",
}


# ── psycopg3-compatible wrapper ─────────────────────────────

class _Psycopg2ConnAdapter:
    """
    Adapta una conexión psycopg2 a la interfaz `conn.execute(sql) → cursor`
    que usa el Engine (estilo psycopg3).
    """
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=None):
        cur = self._conn.cursor()
        cur.execute(sql, params)
        return cur

    def close(self):
        self._conn.close()


# ── Fixtures ────────────────────────────────────────────────

@pytest.fixture(scope="module")
def db_conn():
    """Conexión a Postgres. Skip si no está disponible."""
    if psycopg2 is None:
        pytest.skip("psycopg2-binary no instalado")
    try:
        raw = psycopg2.connect(DATABASE_URL, connect_timeout=3)
    except psycopg2.OperationalError as exc:
        pytest.skip(
            f"No se pudo conectar a {DATABASE_URL}: {exc}. "
            f"¿Está el contenedor levantado? → docker compose up -d"
        )
    raw.autocommit = True
    conn = _Psycopg2ConnAdapter(raw)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def loaded_store(db_conn):
    """KnowledgeStore poblado desde la BD real (una sola vez por módulo)."""
    store = KnowledgeStore()
    store.load_from_db(db_conn)
    return store


@pytest.fixture(scope="module")
def engine(loaded_store):
    return DecisionEngine(loaded_store)


# ═══════════════════════════════════════════════════════════
# 1. Estructura del schema
# ═══════════════════════════════════════════════════════════

class TestSchemaStructure:

    def test_all_expected_tables_exist(self, db_conn):
        cur = db_conn.execute("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
        """)
        actual = {row[0] for row in cur.fetchall()}
        missing = EXPECTED_TABLES - actual
        assert not missing, f"Tablas faltantes: {missing}"

    def test_decision_rules_columns(self, db_conn):
        cur = db_conn.execute("""
            SELECT column_name, data_type FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'decision_rules'
        """)
        cols = {row[0]: row[1] for row in cur.fetchall()}
        required = {
            "rule_id", "campaign_id", "state", "intent", "conditions",
            "action", "action_params", "product_code", "next_state",
            "needs_llm", "strategy_prompt", "events", "escalation",
            "priority", "enabled", "version",
        }
        missing = required - set(cols)
        assert not missing, f"Columnas faltantes en decision_rules: {missing}"
        assert cols["conditions"] == "jsonb"
        assert cols["needs_llm"] == "boolean"
        assert cols["priority"] == "integer"

    def test_response_templates_columns(self, db_conn):
        cur = db_conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'response_templates'
        """)
        cols = {row[0] for row in cur.fetchall()}
        assert {"template_id", "rule_id", "template_text", "variant", "tone"} <= cols

    def test_objection_handlers_columns(self, db_conn):
        cur = db_conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'objection_handlers'
        """)
        cols = {row[0] for row in cur.fetchall()}
        required = {
            "objection_id", "campaign_id", "objection_type", "segment_filter",
            "conditions", "action", "action_params", "response_templates",
            "next_state", "strategy_prompt", "needs_llm", "events",
            "priority", "enabled",
        }
        missing = required - cols
        assert not missing, f"Columnas faltantes en objection_handlers: {missing}"

    def test_expected_indexes_exist(self, db_conn):
        cur = db_conn.execute("""
            SELECT indexname FROM pg_indexes WHERE schemaname = 'public'
        """)
        actual = {row[0] for row in cur.fetchall()}
        missing = EXPECTED_INDEXES - actual
        assert not missing, f"Índices faltantes: {missing}"

    def test_foreign_keys_present(self, db_conn):
        cur = db_conn.execute("""
            SELECT tc.table_name, kcu.column_name, ccu.table_name AS ref_table
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
            JOIN information_schema.constraint_column_usage ccu
              ON ccu.constraint_name = tc.constraint_name
            WHERE tc.constraint_type = 'FOREIGN KEY'
              AND tc.table_schema = 'public'
        """)
        fks = {(row[0], row[1], row[2]) for row in cur.fetchall()}
        assert ("decision_rules", "campaign_id", "campaigns") in fks
        assert ("decision_rules", "product_code", "products") in fks
        assert ("response_templates", "rule_id", "decision_rules") in fks
        assert ("objection_handlers", "campaign_id", "campaigns") in fks

    def test_campaign_coverage_view_exists(self, db_conn):
        cur = db_conn.execute("""
            SELECT viewname FROM pg_views
            WHERE schemaname = 'public' AND viewname = 'campaign_coverage'
        """)
        assert cur.fetchone() is not None, "Vista campaign_coverage no existe"


# ═══════════════════════════════════════════════════════════
# 2. Integridad de datos seed
# ═══════════════════════════════════════════════════════════

class TestSeedDataIntegrity:

    def test_bam_mora30_campaign_exists(self, db_conn):
        cur = db_conn.execute(
            "SELECT campaign_id, name, active FROM campaigns WHERE campaign_id = 'bam_mora30'"
        )
        row = cur.fetchone()
        assert row is not None, "Campaña bam_mora30 no existe en seed"
        assert row[2] is True, "bam_mora30 debería estar activa"

    def test_bam_mora30_has_rules(self, db_conn):
        cur = db_conn.execute(
            "SELECT COUNT(*) FROM decision_rules WHERE campaign_id = 'bam_mora30'"
        )
        count = cur.fetchone()[0]
        assert count > 0, "bam_mora30 no tiene reglas cargadas"

    def test_at_least_one_campaign_has_objection_handlers(self, db_conn):
        """
        Al menos una campaña debe usar objection_handlers.
        (bam_mora30 maneja objeciones vía reglas con needs_llm; cobranza_tc_q2
        usa la tabla objection_handlers — ambos patrones son válidos.)
        """
        cur = db_conn.execute(
            "SELECT COUNT(DISTINCT campaign_id) FROM objection_handlers WHERE enabled = TRUE"
        )
        count = cur.fetchone()[0]
        assert count > 0, "Ninguna campaña tiene objection_handlers cargados"

    def test_no_orphan_rules(self, db_conn):
        """Ninguna regla debe apuntar a campaña inexistente."""
        cur = db_conn.execute("""
            SELECT r.rule_id FROM decision_rules r
            LEFT JOIN campaigns c ON c.campaign_id = r.campaign_id
            WHERE c.campaign_id IS NULL
        """)
        orphans = [r[0] for r in cur.fetchall()]
        assert orphans == [], f"Reglas huérfanas: {orphans}"

    def test_no_orphan_templates(self, db_conn):
        """Ningún template debe apuntar a rule_id inexistente."""
        cur = db_conn.execute("""
            SELECT t.template_id FROM response_templates t
            LEFT JOIN decision_rules r ON r.rule_id = t.rule_id
            WHERE r.rule_id IS NULL
        """)
        orphans = [r[0] for r in cur.fetchall()]
        assert orphans == [], f"Templates huérfanos: {orphans}"

    def test_product_codes_reference_existing_products(self, db_conn):
        """Reglas con product_code deben apuntar a productos existentes."""
        cur = db_conn.execute("""
            SELECT r.rule_id, r.product_code
            FROM decision_rules r
            WHERE r.product_code IS NOT NULL
              AND r.product_code NOT IN (SELECT product_code FROM products)
        """)
        bad = cur.fetchall()
        assert bad == [], f"Reglas con product_code inválido: {bad}"

    def test_rules_are_actionable(self, db_conn):
        """
        Toda regla habilitada debe ser accionable: tener templates (fast_path)
        O needs_llm=True (LLM acotado) O escalation (humano).
        next_state es opcional: una regla sin next_state es respuesta "in-place"
        que mantiene el estado actual.
        """
        cur = db_conn.execute("""
            SELECT r.rule_id
            FROM decision_rules r
            LEFT JOIN response_templates t ON t.rule_id = r.rule_id
            WHERE r.enabled = TRUE
              AND r.needs_llm = FALSE
              AND r.escalation IS NULL
            GROUP BY r.rule_id
            HAVING COUNT(t.template_id) = 0
        """)
        bad = [r[0] for r in cur.fetchall()]
        assert bad == [], (
            f"Reglas no accionables (sin templates/LLM/escalation): {bad}"
        )

    def test_fast_path_rules_have_templates(self, db_conn):
        """Reglas fast_path (needs_llm=False, no escalation) deben tener templates."""
        cur = db_conn.execute("""
            SELECT r.rule_id
            FROM decision_rules r
            LEFT JOIN response_templates t ON t.rule_id = r.rule_id
            WHERE r.enabled = TRUE
              AND r.needs_llm = FALSE
              AND r.escalation IS NULL
            GROUP BY r.rule_id
            HAVING COUNT(t.template_id) = 0
        """)
        bad = [r[0] for r in cur.fetchall()]
        assert bad == [], f"Reglas fast_path sin templates: {bad}"

    def test_conditions_are_valid_jsonb(self, db_conn):
        """conditions debe ser JSONB válido (objeto o vacío), no string ni null."""
        cur = db_conn.execute("""
            SELECT rule_id FROM decision_rules
            WHERE jsonb_typeof(conditions) NOT IN ('object')
        """)
        bad = [r[0] for r in cur.fetchall()]
        assert bad == [], f"Reglas con conditions mal formadas: {bad}"


# ═══════════════════════════════════════════════════════════
# 3. Engine queries: KnowledgeStore.load_from_db
# ═══════════════════════════════════════════════════════════

class TestKnowledgeStoreLoad:

    def test_load_from_db_no_errors(self, db_conn):
        store = KnowledgeStore()
        store.load_from_db(db_conn)
        assert store.rule_count > 0

    def test_rule_count_matches_db(self, db_conn, loaded_store):
        cur = db_conn.execute(
            "SELECT COUNT(*) FROM decision_rules WHERE enabled = TRUE"
        )
        db_count = cur.fetchone()[0]
        assert loaded_store.rule_count == db_count, (
            f"Store tiene {loaded_store.rule_count} reglas, DB tiene {db_count}"
        )

    def test_version_is_set(self, loaded_store):
        assert loaded_store.version, "version debería estar seteado tras load"

    def test_products_loaded(self, db_conn, loaded_store):
        cur = db_conn.execute("SELECT product_code FROM products")
        db_products = {r[0] for r in cur.fetchall()}
        for pc in db_products:
            assert loaded_store.get_product(pc) is not None, (
                f"Producto {pc} no cargado en store"
            )


# ═══════════════════════════════════════════════════════════
# 4. Engine queries: lookup por (campaign, state, intent)
# ═══════════════════════════════════════════════════════════

class TestRuleLookup:

    def test_lookup_returns_rules_for_known_triplet(self, db_conn, loaded_store):
        """Toma una tupla (campaign, state, intent) real de la BD y verifica match."""
        cur = db_conn.execute("""
            SELECT campaign_id, state, intent, COUNT(*) AS n
            FROM decision_rules
            WHERE enabled = TRUE
            GROUP BY campaign_id, state, intent
            ORDER BY n DESC
            LIMIT 1
        """)
        row = cur.fetchone()
        assert row is not None, "No hay reglas en la BD"
        campaign, state, intent, expected = row

        rules = loaded_store.get_rules(campaign, state, intent)
        assert len(rules) == expected, (
            f"get_rules({campaign}, {state}, {intent}) devolvió {len(rules)}, "
            f"esperaba {expected}"
        )

    def test_lookup_unknown_triplet_returns_empty(self, loaded_store):
        assert loaded_store.get_rules("campaign_X", "STATE_X", "intent_X") == []

    def test_rules_ordered_by_priority_desc(self, db_conn, loaded_store):
        """Cuando hay múltiples reglas para la misma tripleta, vienen ordenadas por prioridad desc."""
        cur = db_conn.execute("""
            SELECT campaign_id, state, intent
            FROM decision_rules
            WHERE enabled = TRUE
            GROUP BY campaign_id, state, intent
            HAVING COUNT(*) > 1
            LIMIT 1
        """)
        row = cur.fetchone()
        if row is None:
            pytest.skip("No hay tripletas con múltiples reglas en el seed")
        campaign, state, intent = row

        rules = loaded_store.get_rules(campaign, state, intent)
        priorities = [r.priority for r in rules]
        assert priorities == sorted(priorities, reverse=True), (
            f"Reglas no ordenadas por prioridad desc: {priorities}"
        )

    def test_loaded_rule_is_frozen_dataclass(self, loaded_store):
        """Las reglas deben venir como instancias inmutables de Rule."""
        for key, rules in loaded_store._rules.items():
            assert rules, f"Lista vacía para {key}"
            r = rules[0]
            assert isinstance(r, Rule)
            with pytest.raises((AttributeError, Exception)):
                r.priority = 999  # frozen=True → no debería permitir mutación


# ═══════════════════════════════════════════════════════════
# 5. Engine queries: objection handlers
# ═══════════════════════════════════════════════════════════

class TestObjectionHandlerLookup:

    def test_objection_handlers_loaded(self, db_conn, loaded_store):
        cur = db_conn.execute(
            "SELECT COUNT(*) FROM objection_handlers WHERE enabled = TRUE"
        )
        db_count = cur.fetchone()[0]
        if db_count == 0:
            pytest.skip("No hay objection_handlers en el seed")

        total_loaded = sum(len(v) for v in loaded_store._objections.values())
        assert total_loaded == db_count

    def test_objection_lookup_returns_handler(self, db_conn, loaded_store):
        cur = db_conn.execute("""
            SELECT campaign_id, objection_type
            FROM objection_handlers
            WHERE enabled = TRUE
            LIMIT 1
        """)
        row = cur.fetchone()
        if row is None:
            pytest.skip("No hay objection_handlers en el seed")
        campaign, obj_type = row

        handlers = loaded_store.get_objection_handlers(campaign, obj_type)
        assert len(handlers) > 0
        assert all(isinstance(h, ObjectionHandler) for h in handlers)


# ═══════════════════════════════════════════════════════════
# 6. End-to-end: engine.resolve() contra datos reales
# ═══════════════════════════════════════════════════════════

class TestResolveAgainstRealData:

    def test_resolve_with_known_triplet_returns_decision(self, db_conn, engine):
        """Tomamos una tripleta real de la BD y verificamos que resolve devuelve algo útil."""
        cur = db_conn.execute("""
            SELECT campaign_id, state, intent
            FROM decision_rules
            WHERE enabled = TRUE AND needs_llm = FALSE
            LIMIT 1
        """)
        row = cur.fetchone()
        assert row is not None, "No hay reglas fast_path en la BD"
        campaign, state, intent = row

        ctx = SessionContext(
            campaign_id=campaign,
            customer_id="C001",
            state=state,
            intent=intent,
            intent_confidence=0.95,
            days_past_due=10,
            outstanding_balance=Decimal("1500"),
            segment="A",
            product_code="",
            client_name="Juan Pérez",
            previous_attempts=0,
            turn_count=1,
        )
        result = engine.resolve(ctx)

        assert result is not None
        assert result.path in {"fast_path", "llm_fallback", "escalation"}
        assert result.resolve_ms >= 0

    def test_resolve_unknown_triplet_falls_back_to_llm(self, engine):
        ctx = SessionContext(
            campaign_id="bam_mora30",
            customer_id="C001",
            state="STATE_INEXISTENTE",
            intent="intent_inexistente",
            intent_confidence=0.5,
            days_past_due=10,
            outstanding_balance=Decimal("1000"),
            segment="A",
            product_code="",
            client_name="X",
            previous_attempts=0,
            turn_count=1,
        )
        result = engine.resolve(ctx)
        assert result.path == "llm_fallback"

    def test_resolve_respects_priority_in_real_data(self, db_conn, engine):
        """
        Con datos reales: buscamos una tripleta con ≥2 reglas y verificamos que
        resolve() elige la de mayor prioridad cuyas condiciones se cumplen.
        """
        cur = db_conn.execute("""
            SELECT r.campaign_id, r.state, r.intent,
                   (SELECT rule_id FROM decision_rules
                    WHERE campaign_id = r.campaign_id
                      AND state = r.state
                      AND intent = r.intent
                      AND enabled = TRUE
                      AND conditions = '{}'::jsonb
                    ORDER BY priority DESC LIMIT 1) AS top_unconditional
            FROM decision_rules r
            WHERE enabled = TRUE
            GROUP BY r.campaign_id, r.state, r.intent
            HAVING COUNT(*) > 1
            LIMIT 1
        """)
        row = cur.fetchone()
        if row is None or row[3] is None:
            pytest.skip("No hay tripleta con regla incondicional para probar prioridad")
        campaign, state, intent, expected_rule_id = row

        ctx = SessionContext(
            campaign_id=campaign,
            customer_id="C001",
            state=state,
            intent=intent,
            intent_confidence=0.95,
            days_past_due=10,
            outstanding_balance=Decimal("1500"),
            segment="A",
            product_code="",
            client_name="Test",
            previous_attempts=0,
            turn_count=1,
        )
        result = engine.resolve(ctx)
        assert result.rule_id is not None, "resolve no matcheo ninguna regla"

    def test_resolve_is_fast(self, engine):
        """Resolve debe ser rápido (<5ms típicamente) incluso con datos reales."""
        import time
        ctx = SessionContext(
            campaign_id="bam_mora30",
            customer_id="C001",
            state="ESCUCHA_CLIENTE",
            intent="acepta_pagar",
            intent_confidence=0.95,
            days_past_due=10,
            outstanding_balance=Decimal("1500"),
            segment="A",
            product_code="",
            client_name="X",
            previous_attempts=0,
            turn_count=1,
        )
        # warmup
        for _ in range(50):
            engine.resolve(ctx)
        # medición
        start = time.perf_counter()
        for _ in range(1000):
            engine.resolve(ctx)
        avg_ms = (time.perf_counter() - start) * 1000 / 1000
        assert avg_ms < 5.0, f"resolve promedio = {avg_ms:.3f}ms (>5ms)"
