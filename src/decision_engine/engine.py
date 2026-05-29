"""
Decision Engine v2 — Alineado con el contrato del YAML de campaña.

Cambios vs v1:
  1. DecisionResult habla el idioma del YAML: next_state obligatorio,
     script_override, strategy_prompt, variables, events, escalation
  2. Rule y ObjectionHandler incluyen next_state y strategy_prompt
  3. _safe_compute reemplaza eval() con parser aritmético seguro
  4. Schema de DB actualizado con nuevos campos
"""
from __future__ import annotations

import operator
import random
import re
import time
import logging
import threading
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Any

logger = logging.getLogger("decision_engine")


# ── Data Models ──────────────────────────────────────────────

@dataclass(frozen=True)
class Rule:
    rule_id: str
    campaign_id: str
    state: str
    intent: str
    conditions: dict[str, Any]
    action: str
    action_params: dict[str, Any]
    product_code: str | None
    priority: int
    version: int

    # Destino: obligatorio para transiciones @decision_engine
    next_state: str | None

    # Modo fast_path: templates para respuesta directa
    templates: list[str]

    # Modo LLM acotado: strategy_prompt se inyecta al system prompt
    needs_llm: bool
    strategy_prompt: str | None

    # Eventos a disparar (CallEventNotification, etc.)
    events: list[dict[str, Any]] | None

    # Escalación humana
    escalation: dict[str, Any] | None


@dataclass(frozen=True)
class ObjectionHandler:
    objection_id: str
    campaign_id: str
    objection_type: str
    segment_filter: list[str] | None
    conditions: dict[str, Any]
    action: str
    action_params: dict[str, Any]
    response_templates: list[str]
    priority: int

    next_state: str | None
    strategy_prompt: str | None
    needs_llm: bool
    events: list[dict[str, Any]] | None


@dataclass
class SessionContext:
    """Lo que GoldenBridge pasa al decision engine en cada turno."""
    campaign_id: str
    customer_id: str | None
    state: str
    intent: str
    intent_confidence: float
    decision_rules_version: int | None = None

    # Datos del cliente (precargados al inicio de la llamada)
    days_past_due: int = 0
    outstanding_balance: Decimal = Decimal("0")
    segment: str = ""
    product_code: str = ""
    client_name: str = ""
    previous_attempts: int = 0

    # Historial de conversación
    turn_count: int = 0
    conversation_history: list[str] = field(default_factory=list)

    # Extensible
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class DecisionResult:
    """
    Contrato alineado con response_schema del YAML.
    GoldenBridge consume este objeto directamente.
    """
    # ── Qué hacer ──
    action: str
    next_state: str | None              # OBLIGATORIO en transiciones @decision_engine
    variables: dict[str, Any]           # Se setean en session.variables (agreed_amount, etc.)

    # ── Modo fast_path (needs_llm=False) ──
    script_override: str | None         # Reemplaza script_base del estado destino

    # ── Modo LLM acotado (needs_llm=True) ──
    needs_llm: bool
    strategy_prompt: str | None         # Se inyecta al system prompt del LLM
    filler_response: str | None         # TTS inmediato mientras LLM trabaja

    # ── Eventos y escalación ──
    events: list[dict[str, Any]] | None # CallEventNotification a disparar
    escalation: dict[str, Any] | None   # {reason, target_queue, priority}

    # ── Auditoría ──
    path: str                           # 'fast_path' | 'llm_fallback' | 'escalation'
    rule_id: str | None
    rule_version: int | None
    template_variant: int | None
    resolve_ms: float


# ── Condition Evaluator ──────────────────────────────────────

_OPS = {
    "==":     lambda a, b: a == b,
    "!=":     lambda a, b: a != b,
    "<":      lambda a, b: a < b,
    "<=":     lambda a, b: a <= b,
    ">":      lambda a, b: a > b,
    ">=":     lambda a, b: a >= b,
    "in":     lambda a, b: a in b,
    "not_in": lambda a, b: a not in b,
}


def _evaluate_conditions(conditions: dict[str, Any], ctx: SessionContext) -> bool:
    """Evalúa condiciones contra el contexto. Todas deben cumplirse (AND)."""
    for field_name, condition in conditions.items():
        ctx_value = _get_ctx_value(ctx, field_name)
        if ctx_value is None:
            return False

        op = condition.get("op", "==")
        expected = condition["value"]

        evaluator = _OPS.get(op)
        if evaluator is None:
            logger.warning(f"Unknown operator: {op}")
            return False

        # Normalizar tipos para comparación numérica
        if isinstance(expected, (int, float)) and isinstance(ctx_value, Decimal):
            expected = Decimal(str(expected))

        if not evaluator(ctx_value, expected):
            return False

    return True


def _get_ctx_value(ctx: SessionContext, field_name: str) -> Any:
    if hasattr(ctx, field_name):
        return getattr(ctx, field_name)
    return ctx.extra.get(field_name)


# ── Template Renderer ────────────────────────────────────────

_VAR_PATTERN = re.compile(r"\{(\w+)\}")


def _render_template(template: str, ctx: SessionContext, params: dict[str, Any]) -> str:
    """Sustituye {variable} en el template con valores del contexto y params."""

    def _replace(match: re.Match) -> str:
        var = match.group(1)
        # Primero busca en params computados
        if var in params:
            val = params[var]
        # Luego en el contexto
        elif hasattr(ctx, var):
            val = getattr(ctx, var)
        elif var in ctx.extra:
            val = ctx.extra[var]
        else:
            return match.group(0)  # dejar {variable} sin resolver

        # Formateo para voz
        if isinstance(val, Decimal):
            return f"{val:,.0f}" if val == val.to_integral_value() else f"{val:,.2f}"
        if isinstance(val, float):
            return f"{val:,.0f}" if val == int(val) else f"{val:,.2f}"
        return str(val)

    return _VAR_PATTERN.sub(_replace, template)


# ── Safe Arithmetic Parser (reemplaza eval) ──────────────────

_ARITHMETIC_OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
}


def _safe_compute(expr: str, ctx: SessionContext) -> Any:
    """
    Evalúa expresiones aritméticas simples SIN eval().
    Soporta: números, nombres de campo del contexto, +, -, *, /
    Evalúa izquierda a derecha (sin precedencia de operadores).
    """
    tokens = expr.split()
    if not tokens:
        return expr

    # Resolver el primer token a número
    result = _resolve_token(tokens[0], ctx)
    if result is None:
        return expr

    # Procesar pares (operador, operando)
    i = 1
    while i < len(tokens) - 1:
        op_str = tokens[i]
        op_func = _ARITHMETIC_OPS.get(op_str)
        if op_func is None:
            return expr  # operador no reconocido, devolver sin evaluar

        operand = _resolve_token(tokens[i + 1], ctx)
        if operand is None:
            return expr

        if op_str == "/" and operand == 0:
            logger.warning(f"Division by zero in expression: {expr}")
            return expr

        result = op_func(result, operand)
        i += 2

    if isinstance(result, float):
        return round(result, 2)
    return result


def _resolve_token(token: str, ctx: SessionContext) -> float | None:
    """Resuelve un token a un número: literal o campo del contexto."""
    # Intentar como número literal
    try:
        return float(token)
    except ValueError:
        pass

    # Intentar como campo del contexto
    val = _get_ctx_value(ctx, token)
    if val is not None:
        try:
            return float(val)
        except (ValueError, TypeError, InvalidOperation):
            return None

    return None


def _compute_params(action_params: dict[str, Any], ctx: SessionContext) -> dict[str, Any]:
    """Computa params dinámicos. Ej: {"amount": "balance / months"} → {"amount": 500}"""
    computed = {}
    for key, value in action_params.items():
        if isinstance(value, str) and any(op in value for op in ["/", "*", "+", "-"]):
            computed[key] = _safe_compute(value, ctx)
        else:
            computed[key] = value
    return computed


# ── In-Memory Knowledge Store ────────────────────────────────

class KnowledgeStore:
    """
    Conocimiento cargado en memoria. Estructura optimizada para lookup O(1)
    por (campaign, state, intent) y evaluación lineal de condiciones.
    """

    def __init__(self):
        self._lock = threading.RLock()

        # Lookup principal: (campaign_id, state, intent) → [Rule] ordenadas por prioridad desc
        self._rules: dict[tuple[str, str, str], list[Rule]] = {}

        # Objection handlers: (campaign_id, objection_type) → [ObjectionHandler]
        self._objections: dict[tuple[str, str], list[ObjectionHandler]] = {}

        # Productos: product_code → dict con info de producto
        self._products: dict[str, dict[str, Any]] = {}

        # Fillers por campaña
        self._fillers: dict[str, list[str]] = {
            "__default__": [
                "Permítame un momento...",
                "Déjeme revisar eso...",
                "Un segundo por favor...",
            ]
        }

        # Metadata
        self._version: str = ""
        self._loaded_at: float = 0
        self._rule_count: int = 0

    @property
    def version(self) -> str:
        with self._lock:
            return self._version

    @property
    def rule_count(self) -> int:
        with self._lock:
            return self._rule_count

    def load_from_db(self, db_conn) -> None:
        """Carga todo el conocimiento desde PostgreSQL a memoria."""
        start = time.monotonic()

        products = self._load_products(db_conn)
        rules, rule_count = self._load_rules(db_conn)
        objections = self._load_objections(db_conn)

        elapsed = (time.monotonic() - start) * 1000
        loaded_at = time.time()

        with self._lock:
            self._products = products
            self._rules = rules
            self._objections = objections
            self._rule_count = rule_count
            self._loaded_at = loaded_at
            self._version = f"{int(loaded_at)}"

        logger.info(
            f"Knowledge loaded: {rule_count} rules, "
            f"{len(products)} products, "
            f"{sum(len(v) for v in objections.values())} objection handlers "
            f"in {elapsed:.1f}ms"
        )

    def _load_products(self, db_conn) -> dict[str, dict[str, Any]]:
        cur = db_conn.execute("""
            SELECT product_code, name, max_plan_months, min_payment_pct,
                   interest_rate, allows_discount, max_discount_pct, metadata
            FROM products
        """)
        products: dict[str, dict[str, Any]] = {}
        for row in cur.fetchall():
            products[row[0]] = {
                "product_code": row[0], "name": row[1],
                "max_plan_months": row[2], "min_payment_pct": row[3],
                "interest_rate": row[4], "allows_discount": row[5],
                "max_discount_pct": row[6], **row[7],
            }
        return products

    def _load_rules(
        self, db_conn
    ) -> tuple[dict[tuple[str, str, str], list[Rule]], int]:
        cur = db_conn.execute("""
            SELECT r.rule_id, r.campaign_id, r.state, r.intent, r.conditions,
                   r.action, r.action_params, r.product_code, r.priority,
                   r.version, r.next_state, r.needs_llm, r.strategy_prompt,
                   r.events, r.escalation,
                   COALESCE(
                       array_agg(t.template_text ORDER BY t.variant)
                       FILTER (WHERE t.template_text IS NOT NULL),
                       ARRAY[]::TEXT[]
                   ) as templates
            FROM decision_rules r
            LEFT JOIN response_templates t ON t.rule_id = r.rule_id
            WHERE r.enabled = TRUE
            GROUP BY r.rule_id
            ORDER BY r.priority DESC
        """)

        rules: dict[tuple[str, str, str], list[Rule]] = {}
        count = 0
        for row in cur.fetchall():
            rule = Rule(
                rule_id=row[0], campaign_id=row[1], state=row[2], intent=row[3],
                conditions=row[4], action=row[5], action_params=row[6],
                product_code=row[7], priority=row[8], version=row[9],
                next_state=row[10], needs_llm=row[11], strategy_prompt=row[12],
                events=row[13], escalation=row[14], templates=row[15],
            )
            key = (rule.campaign_id, rule.state, rule.intent)
            if key not in rules:
                rules[key] = []
            rules[key].append(rule)
            count += 1

        return rules, count

    def _load_objections(
        self, db_conn
    ) -> dict[tuple[str, str], list[ObjectionHandler]]:
        cur = db_conn.execute("""
            SELECT objection_id, campaign_id, objection_type, segment_filter,
                   conditions, action, action_params, response_templates,
                   priority, next_state, strategy_prompt, needs_llm, events
            FROM objection_handlers
            WHERE enabled = TRUE
            ORDER BY priority DESC
        """)

        objections: dict[tuple[str, str], list[ObjectionHandler]] = {}
        for row in cur.fetchall():
            handler = ObjectionHandler(
                objection_id=row[0], campaign_id=row[1], objection_type=row[2],
                segment_filter=row[3], conditions=row[4], action=row[5],
                action_params=row[6], response_templates=row[7], priority=row[8],
                next_state=row[9], strategy_prompt=row[10], needs_llm=row[11],
                events=row[12],
            )
            key = (handler.campaign_id, handler.objection_type)
            if key not in objections:
                objections[key] = []
            objections[key].append(handler)

        return objections

    def add_rule(self, rule: Rule) -> None:
        key = (rule.campaign_id, rule.state, rule.intent)
        with self._lock:
            candidates = [
                existing
                for existing in self._rules.get(key, [])
                if existing.rule_id != rule.rule_id
            ]
            candidates.append(rule)
            candidates.sort(key=lambda item: item.priority, reverse=True)
            self._rules[key] = candidates
            self._rule_count = sum(len(bucket) for bucket in self._rules.values())

    def clone(self) -> "KnowledgeStore":
        clone = KnowledgeStore()
        with self._lock:
            clone._rules = {key: list(value) for key, value in self._rules.items()}
            clone._objections = {
                key: list(value) for key, value in self._objections.items()
            }
            clone._products = {
                code: dict(product) for code, product in self._products.items()
            }
            clone._fillers = {
                campaign_id: list(fillers)
                for campaign_id, fillers in self._fillers.items()
            }
            clone._version = self._version
            clone._loaded_at = self._loaded_at
            clone._rule_count = self._rule_count
        return clone

    def get_rules(
        self,
        campaign_id: str,
        state: str,
        intent: str,
        version: int | None = None,
    ) -> list[Rule]:
        with self._lock:
            rules = list(self._rules.get((campaign_id, state, intent), ()))
        if version is None:
            return rules
        return [rule for rule in rules if rule.version == version]

    def get_objection_handlers(self, campaign_id: str, objection_type: str) -> list[ObjectionHandler]:
        with self._lock:
            return list(self._objections.get((campaign_id, objection_type), ()))

    def get_product(self, product_code: str) -> dict[str, Any] | None:
        with self._lock:
            product = self._products.get(product_code)
            return dict(product) if product else None

    def get_filler(self, campaign_id: str) -> str:
        with self._lock:
            fillers = tuple(
                self._fillers.get(campaign_id, self._fillers["__default__"])
            )
        return random.choice(fillers)


# ── Decision Engine ──────────────────────────────────────────

class DecisionEngine:
    """
    Punto de entrada principal. GoldenBridge llama a resolve() en cada turno.
    """

    def __init__(self, store: KnowledgeStore):
        self._store = store

    def resolve(self, ctx: SessionContext) -> DecisionResult:
        start = time.monotonic()
        working_ctx = self._build_resolve_context(ctx)

        # Enriquecer contexto con datos de producto
        # 1. Intentar match directo por (campaign, state, intent)
        result = self._try_rules(working_ctx)
        if result:
            result.resolve_ms = (time.monotonic() - start) * 1000
            return result

        # 2. Intentar objection handlers
        result = self._try_objections(working_ctx)
        if result:
            result.resolve_ms = (time.monotonic() - start) * 1000
            return result

        # 3. No hay match → fallback a LLM sin estrategia
        resolve_ms = (time.monotonic() - start) * 1000
        return DecisionResult(
            action="llm_fallback",
            next_state=None,
            variables={"original_intent": working_ctx.intent, "state": working_ctx.state},
            script_override=None,
            needs_llm=True,
            strategy_prompt=(
                f"Estado: {working_ctx.state}. Intent: {working_ctx.intent}. "
                f"No hay regla definida para esta combinación. "
                f"Responde dentro de la política de la campaña. "
                f"No hagas ofertas ni compromisos sin regla explícita."
            ),
            filler_response=self._store.get_filler(working_ctx.campaign_id),
            events=None,
            escalation=None,
            path="llm_fallback",
            rule_id=None,
            rule_version=None,
            template_variant=None,
            resolve_ms=resolve_ms,
        )

    def _build_resolve_context(self, ctx: SessionContext) -> SessionContext:
        if not ctx.product_code:
            return ctx

        product = self._store.get_product(ctx.product_code)
        if not product:
            return ctx

        enriched_extra = dict(ctx.extra)
        enriched_extra.update({
            "product_name": product["name"],
            "max_plan_months": product["max_plan_months"],
            "interest_rate": product["interest_rate"],
            "allows_discount": product.get("allows_discount", False),
            "max_discount_pct": product.get("max_discount_pct", 0),
        })

        if enriched_extra == ctx.extra:
            return ctx

        return replace(
            ctx,
            conversation_history=list(ctx.conversation_history),
            extra=enriched_extra,
        )

    def _try_rules(self, ctx: SessionContext) -> DecisionResult | None:
        candidates = self._store.get_rules(
            ctx.campaign_id,
            ctx.state,
            ctx.intent,
            version=ctx.decision_rules_version,
        )

        for rule in candidates:
            # Filtro por producto si la regla lo requiere
            if rule.product_code and rule.product_code != ctx.product_code:
                continue

            # Evaluar condiciones
            if rule.conditions and not _evaluate_conditions(rule.conditions, ctx):
                continue

            # ── Match encontrado ──
            params = _compute_params(rule.action_params, ctx)

            # Escalación directa
            if rule.escalation:
                return DecisionResult(
                    action=rule.action,
                    next_state=rule.next_state,
                    variables=params,
                    script_override=self._pick_template(rule.templates, ctx, params),
                    needs_llm=False,
                    strategy_prompt=None,
                    filler_response=None,
                    events=rule.events,
                    escalation=rule.escalation,
                    path="escalation",
                    rule_id=rule.rule_id,
                    rule_version=rule.version,
                    template_variant=None,
                    resolve_ms=0,
                )

            # LLM acotado con strategy_prompt
            if rule.needs_llm:
                rendered_strategy = _render_template(
                    rule.strategy_prompt or "", ctx, params
                ) if rule.strategy_prompt else None

                return DecisionResult(
                    action=rule.action,
                    next_state=rule.next_state,
                    variables=params,
                    script_override=None,
                    needs_llm=True,
                    strategy_prompt=rendered_strategy,
                    filler_response=self._store.get_filler(ctx.campaign_id),
                    events=rule.events,
                    escalation=None,
                    path="llm_fallback",
                    rule_id=rule.rule_id,
                    rule_version=rule.version,
                    template_variant=None,
                    resolve_ms=0,
                )

            # Fast path: template directo
            if not rule.templates:
                logger.warning(f"Rule {rule.rule_id} has no templates and needs_llm=False, skipping")
                continue

            variant_idx = random.randrange(len(rule.templates))
            rendered = _render_template(rule.templates[variant_idx], ctx, params)

            return DecisionResult(
                action=rule.action,
                next_state=rule.next_state,
                variables=params,
                script_override=rendered,
                needs_llm=False,
                strategy_prompt=None,
                filler_response=None,
                events=rule.events,
                escalation=None,
                path="fast_path",
                rule_id=rule.rule_id,
                rule_version=rule.version,
                template_variant=variant_idx + 1,
                resolve_ms=0,
            )

        return None

    def _try_objections(self, ctx: SessionContext) -> DecisionResult | None:
        # Mapear intents de objeción a tipos
        objection_map = {
            "cant_pay": "cant_pay",
            "tiene_dificultad": "cant_pay",
            "refuses_payment": "not_interested",
            "rechaza": "not_interested",
            "insiste_rechazo": "not_interested",
            "already_paid": "already_paid",
            "ya_pago": "already_paid",
            "not_interested": "not_interested",
            "pide_tiempo": "call_back_later",
            "call_back_later": "call_back_later",
            "wants_supervisor": "escalate",
            "nueva_objecion": "generic_objection",
        }

        objection_type = objection_map.get(ctx.intent)
        if not objection_type:
            return None

        handlers = self._store.get_objection_handlers(ctx.campaign_id, objection_type)

        for handler in handlers:
            # Filtro por segmento
            if handler.segment_filter and ctx.segment not in handler.segment_filter:
                continue

            # Evaluar condiciones
            if handler.conditions and not _evaluate_conditions(handler.conditions, ctx):
                continue

            # ── Match ──
            params = _compute_params(handler.action_params, ctx)

            # Objeción que necesita LLM (compleja, contextual)
            if handler.needs_llm:
                rendered_strategy = _render_template(
                    handler.strategy_prompt or "", ctx, params
                ) if handler.strategy_prompt else None

                return DecisionResult(
                    action=handler.action,
                    next_state=handler.next_state,
                    variables=params,
                    script_override=None,
                    needs_llm=True,
                    strategy_prompt=rendered_strategy,
                    filler_response=self._store.get_filler(ctx.campaign_id),
                    events=handler.events,
                    escalation=None,
                    path="llm_fallback",
                    rule_id=handler.objection_id,
                    rule_version=1,
                    template_variant=None,
                    resolve_ms=0,
                )

            # Objeción con respuesta directa
            template = random.choice(handler.response_templates)
            rendered = _render_template(template, ctx, params)

            return DecisionResult(
                action=handler.action,
                next_state=handler.next_state,
                variables=params,
                script_override=rendered,
                needs_llm=False,
                strategy_prompt=None,
                filler_response=None,
                events=handler.events,
                escalation=None,
                path="fast_path",
                rule_id=handler.objection_id,
                rule_version=1,
                template_variant=None,
                resolve_ms=0,
            )

        return None

    def _pick_template(
        self, templates: list[str], ctx: SessionContext, params: dict[str, Any]
    ) -> str | None:
        """Selecciona y renderiza un template aleatorio, o None si no hay."""
        if not templates:
            return None
        return _render_template(random.choice(templates), ctx, params)

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "knowledge_version": self._store.version,
            "rules_loaded": self._store.rule_count,
        }
