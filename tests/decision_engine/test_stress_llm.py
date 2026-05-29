"""
Stress test de carga concurrente Engine + LLM real (Ollama).

Replica el patrón del Adapter: ThreadPoolExecutor como bridge async→sync.
Cada worker ejecuta los 3 escenarios reales (promesa rota, crédito, tarjeta).

Escenarios de carga: 20, 50, 100 workers → 60, 150, 300 requests totales.

Tiempo esperado (depende de OLLAMA_NUM_PARALLEL y hardware):
  - Con GPU y num_parallel=4: ~10-15 min total
  - Con CPU y num_parallel=1: ~40-60 min total
  - Saltalo con: SKIP_LLM_STRESS=1 pytest ...

Métricas reportadas por nivel de carga:
  - Throughput (req/s)
  - Engine latency p50/p99
  - LLM latency p50/p95/p99/max
  - Cola LLM estimada (exceso sobre baseline)
  - Errores (timeouts, excepciones)
  - Delta memoria (via tracemalloc)

PASS si: 0 errores + engine_p99 < 10ms + sin memory leaks.

Ejecutar:
    pytest tests/test_stress_llm.py -v -s
"""
from __future__ import annotations

import gc
import os
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError, as_completed
from decimal import Decimal
import pytest

try:
    import ollama
except ImportError:
    ollama = None

try:
    import psycopg2
except ImportError:
    psycopg2 = None

from src.decision_engine.engine import (
    DecisionEngine,
    KnowledgeStore,
    Rule,
    SessionContext,
)


# ── Config ──────────────────────────────────────────────────

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
REQUEST_TIMEOUT = 120.0
ENGINE_P99_LIMIT_MS = 10.0
MEMORY_GROWTH_LIMIT_MB = 20.0

# Base de datos — el store se carga desde acá si está disponible
DATABASE_URL = os.getenv(
    "STRESS_DATABASE_URL",
    "postgresql://de_user:de_pass@localhost:5433/decision_engine",
)

LLM_OPTIONS = {"temperature": 0.4, "num_predict": 300}
FORBIDDEN_WORDS = ["no califica", "rechazado", "lástima", "desafortunadamente"]

LOAD_LEVELS = [20, 50, 100]

# Skip completo si el usuario no quiere correr el suite (muy caro)
SKIP_STRESS = os.getenv("SKIP_LLM_STRESS") == "1"

# Recolector global para la tabla final
RESULTS: list[dict] = []

# Cache del store base (DB o en memoria) — se construye una sola vez
_BASE_STORE: KnowledgeStore | None = None
_STORE_SOURCE: str = ""


# ── psycopg2 → adapter con interfaz conn.execute() (psycopg3-like) ──

class _Psycopg2ConnAdapter:
    """
    El engine usa `db_conn.execute(sql) → cursor` (estilo psycopg3).
    Este wrapper adapta una conexión psycopg2 a esa interfaz.
    """
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=None):
        cur = self._conn.cursor()
        cur.execute(sql, params)
        return cur

    def close(self):
        self._conn.close()


# ── Fixture: cliente Ollama con timeout y verificación ──────

@pytest.fixture(scope="module")
def ollama_client():
    if SKIP_STRESS:
        pytest.skip("Saltado por SKIP_LLM_STRESS=1")
    if ollama is None:
        pytest.skip("Librería 'ollama' no instalada")

    client = ollama.Client(host=OLLAMA_HOST, timeout=REQUEST_TIMEOUT)
    try:
        models = client.list()
    except Exception as exc:
        pytest.skip(f"Ollama no reachable en {OLLAMA_HOST}: {exc}")

    names = [getattr(m, "model", "") or getattr(m, "name", "") for m in models.models]
    if not any(OLLAMA_MODEL.split(":")[0] in n for n in names):
        pytest.skip(
            f"Modelo '{OLLAMA_MODEL}' no disponible. Disponibles: {names}"
        )
    return client


# ── Escenarios reales ───────────────────────────────────────

SCENARIOS = [
    {
        "name": "Promesa rota",
        "strategy": (
            "El cliente {client_name} te prometió pagar el día {promise_date} "
            "y no cumplió. Recuérdale con empatía la fecha y el saldo Q{outstanding_balance}. "
            "Ofrece dos opciones: pago total hoy o plan a 3 cuotas."
        ),
        "state": "ESCUCHA_CLIENTE",
        "intent": "explica_situacion",
        "ctx": {
            "customer_id": "C001",
            "days_past_due": 45,
            "outstanding_balance": Decimal("3500"),
            "segment": "A",
            "product_code": "TC-BAM-GOLD",
            "client_name": "María López",
            "previous_attempts": 2,
            "turn_count": 3,
            "extra": {"promise_date": "15 de marzo"},
        },
    },
    {
        "name": "Crédito ajustado",
        "strategy": (
            "El cliente {client_name} solicitó Q{amount_requested} pero se aprobó "
            "Q{amount_approved}. Presenta el monto aprobado como una aprobación POSITIVA, "
            "disponible hoy. NO digas 'no califica' ni 'rechazado'."
        ),
        "state": "EVALUACION",
        "intent": "pide_credito",
        "ctx": {
            "customer_id": "C002",
            "days_past_due": 0,
            "outstanding_balance": Decimal("0"),
            "segment": "B",
            "product_code": "PREST-PERSONAL",
            "client_name": "Carlos Méndez",
            "previous_attempts": 0,
            "turn_count": 2,
            "extra": {"amount_requested": 50000, "amount_approved": 30000},
        },
    },
    {
        "name": "Tarjeta recomendada",
        "strategy": (
            "El cliente {client_name} pidió una {tarjeta_solicitada}. Recomienda la "
            "{tarjeta_aprobada} destacando dos beneficios: sin anualidad el primer año "
            "y cashback 2%. NO digas que fue rechazado ni que no califica."
        ),
        "state": "VENTA_CRUZADA",
        "intent": "pide_tarjeta",
        "ctx": {
            "customer_id": "C003",
            "days_past_due": 0,
            "outstanding_balance": Decimal("0"),
            "segment": "C",
            "product_code": "TC-BAM-CLASICA",
            "client_name": "Ana Ramírez",
            "previous_attempts": 0,
            "turn_count": 2,
            "extra": {
                "tarjeta_solicitada": "Tarjeta Platinum",
                "tarjeta_aprobada": "Tarjeta Gold",
            },
        },
    },
]


def _load_base_store() -> tuple[KnowledgeStore, str]:
    """
    Intenta cargar el KnowledgeStore desde PostgreSQL. Si falla por cualquier
    motivo (psycopg2 ausente, BD no reachable, credenciales, etc.), cae a
    un store vacío en memoria.

    Retorna (store, source_label) para el reporte.
    """
    store = KnowledgeStore()

    if psycopg2 is None:
        return store, "memory (psycopg2 no instalado)"

    try:
        raw = psycopg2.connect(DATABASE_URL, connect_timeout=3)
        raw.autocommit = True
        conn = _Psycopg2ConnAdapter(raw)
        store.load_from_db(conn)
        raw.close()
        return store, f"db ({store.rule_count} reglas)"
    except Exception as exc:
        # Fallback silencioso: el caller verá el label y decide
        return KnowledgeStore(), f"memory (fallback: {type(exc).__name__})"


def _get_base_store() -> tuple[KnowledgeStore, str]:
    """Cache module-level: una sola carga para todo el módulo."""
    global _BASE_STORE, _STORE_SOURCE
    if _BASE_STORE is None:
        _BASE_STORE, _STORE_SOURCE = _load_base_store()
    return _BASE_STORE, _STORE_SOURCE


def _clone_store(store: KnowledgeStore) -> KnowledgeStore:
    """
    Compatibilidad hacia atrás:
    - Si KnowledgeStore ya expone clone(), úsalo.
    - Si no, clona manualmente su estado interno.
    """
    clone_method = getattr(store, "clone", None)
    if callable(clone_method):
        return clone_method()

    clone = KnowledgeStore()
    clone._rules = {
        key: list(value)
        for key, value in getattr(store, "_rules", {}).items()
    }
    clone._objections = {
        key: list(value)
        for key, value in getattr(store, "_objections", {}).items()
    }
    clone._products = {
        code: dict(product)
        for code, product in getattr(store, "_products", {}).items()
    }
    clone._fillers = {
        campaign_id: list(fillers)
        for campaign_id, fillers in getattr(store, "_fillers", {}).items()
    }
    clone._version = getattr(store, "_version", "")
    clone._loaded_at = getattr(store, "_loaded_at", 0)
    clone._rule_count = getattr(store, "_rule_count", 0)
    return clone


def _store_add_rule(store: KnowledgeStore, rule: Rule) -> None:
    """
    Compatibilidad hacia atrás:
    - Si KnowledgeStore ya expone add_rule(), úsalo.
    - Si no, inserta la regla preservando prioridad descendente.
    """
    add_rule_method = getattr(store, "add_rule", None)
    if callable(add_rule_method):
        add_rule_method(rule)
        return

    key = (rule.campaign_id, rule.state, rule.intent)
    bucket = [
        existing
        for existing in store._rules.get(key, [])
        if existing.rule_id != rule.rule_id
    ]
    bucket.append(rule)
    bucket.sort(key=lambda item: item.priority, reverse=True)
    store._rules[key] = bucket
    store._rule_count = sum(len(items) for items in store._rules.values())


def _build_engine() -> DecisionEngine:
    """
    Engine con el store cargado (preferentemente desde BD) + nuestras reglas
    LLM por escenario. Las reglas de test sobreescriben cualquier colisión en
    (state, intent) para garantizar que el strategy_prompt sea el controlado
    por el test.
    """
    base_store, _ = _get_base_store()
    store = _clone_store(base_store)
    for sc in SCENARIOS:
        rule = Rule(
            rule_id=f"stress_{sc['name']}",
            campaign_id="bam_mora30",
            state=sc["state"],
            intent=sc["intent"],
            conditions={},
            action="handle_with_llm",
            action_params={},
            product_code=None,
            priority=999,   # prioridad máxima: gana sobre cualquier regla DB en el mismo tuple
            version=1,
            next_state="NEGOCIACION",
            templates=[],
            needs_llm=True,
            strategy_prompt=sc["strategy"],
            events=None,
            escalation=None,
        )
        _store_add_rule(store, rule)
    return DecisionEngine(store)


def _build_ctx(sc: dict) -> SessionContext:
    return SessionContext(
        campaign_id="bam_mora30",
        state=sc["state"],
        intent=sc["intent"],
        intent_confidence=0.9,
        **sc["ctx"],
    )


def _build_llm_prompt(strategy_prompt: str, variables: dict, ctx: SessionContext) -> str:
    data = {
        "nombre": ctx.client_name,
        "dias_mora": ctx.days_past_due,
        "saldo_pendiente": f"Q{ctx.outstanding_balance:,.0f}",
        "segmento": ctx.segment,
        "producto_actual": ctx.product_code,
    }
    for k, v in (ctx.extra or {}).items():
        if k not in data and not isinstance(v, (dict, list)):
            data[k] = v
    for k, v in (variables or {}).items():
        data[k] = v

    data_block = "\n".join(f"- {k}: {v}" for k, v in data.items())
    forbidden_list = ", ".join(f'"{w}"' for w in FORBIDDEN_WORDS)

    return f"""Eres un agente de cobranza profesional y empático.

DATOS DEL CLIENTE:
{data_block}

ESTRATEGIA PARA ESTE TURNO:
{strategy_prompt}

REGLAS:
- Respuesta CORTA: 2-3 oraciones.
- PROHIBIDO usar: {forbidden_list}.

Respuesta:"""


# ── Worker: ejecuta los 3 escenarios secuencialmente ────────

def _worker(worker_id: int, client, engine: DecisionEngine) -> list[dict]:
    records = []
    for sc in SCENARIOS:
        ctx = _build_ctx(sc)
        record = {
            "worker_id": worker_id,
            "scenario": sc["name"],
            "success": False,
            "engine_ms": 0.0,
            "llm_ms": 0.0,
            "error": None,
        }

        # Engine
        t0 = time.perf_counter()
        try:
            result = engine.resolve(ctx)
            record["engine_ms"] = (time.perf_counter() - t0) * 1000
            if not result.needs_llm or not result.strategy_prompt:
                record["error"] = "engine: needs_llm=False"
                records.append(record)
                continue
        except Exception as exc:
            record["engine_ms"] = (time.perf_counter() - t0) * 1000
            record["error"] = f"engine: {type(exc).__name__}: {exc}"
            records.append(record)
            continue

        # LLM
        t0 = time.perf_counter()
        try:
            prompt = _build_llm_prompt(
                result.strategy_prompt, result.variables or {}, ctx
            )
            response = client.generate(
                model=OLLAMA_MODEL,
                prompt=prompt,
                options=LLM_OPTIONS,
            )
            record["llm_ms"] = (time.perf_counter() - t0) * 1000
            text = (getattr(response, "response", "") or "").strip()
            record["success"] = bool(text)
            if not text:
                record["error"] = "llm: respuesta vacía"
        except Exception as exc:
            record["llm_ms"] = (time.perf_counter() - t0) * 1000
            record["error"] = f"llm: {type(exc).__name__}: {exc}"

        records.append(record)
    return records


def _engine_only_error_records(worker_id: int, error: str) -> list[dict]:
    return [
        {
            "worker_id": worker_id,
            "scenario": sc["name"],
            "success": False,
            "engine_ms": 0.0,
            "error": error,
            "contamination": False,
        }
        for sc in SCENARIOS
    ]


def _engine_only_worker(worker_id: int, engine: DecisionEngine) -> list[dict]:
    records = []
    for sc in SCENARIOS:
        ctx = _build_ctx(sc)
        original_extra = dict(ctx.extra)
        expected_rule_id = f"stress_{sc['name']}"
        record = {
            "worker_id": worker_id,
            "scenario": sc["name"],
            "success": False,
            "engine_ms": 0.0,
            "error": None,
            "contamination": False,
        }

        t0 = time.perf_counter()
        try:
            result = engine.resolve(ctx)
            record["engine_ms"] = (time.perf_counter() - t0) * 1000

            if ctx.extra != original_extra:
                record["contamination"] = True
                record["error"] = "engine: SessionContext.extra fue mutado"
            elif result.rule_id != expected_rule_id:
                record["error"] = (
                    f"engine: rule_id={result.rule_id!r}, expected={expected_rule_id!r}"
                )
            elif not result.needs_llm:
                record["error"] = "engine: needs_llm=False"
            elif result.next_state != "NEGOCIACION":
                record["error"] = f"engine: next_state={result.next_state!r}"
            elif not result.strategy_prompt:
                record["error"] = "engine: strategy_prompt vacío"
            else:
                record["success"] = True
        except Exception as exc:
            record["engine_ms"] = (time.perf_counter() - t0) * 1000
            record["error"] = f"engine: {type(exc).__name__}: {exc}"

        records.append(record)
    return records


# ── Runner principal por nivel de carga ─────────────────────

def _percentile(data: list[float], p: float) -> float:
    if not data:
        return 0.0
    s = sorted(data)
    idx = max(0, min(len(s) - 1, int(round(p / 100.0 * (len(s) - 1)))))
    return s[idx]


def _run_load_level(workers: int, client) -> dict:
    engine = _build_engine()

    gc.collect()
    tracemalloc.start()
    mem_before, _ = tracemalloc.get_traced_memory()

    start = time.perf_counter()
    all_records: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_worker, i, client, engine) for i in range(workers)]
        for fut in as_completed(futures):
            try:
                all_records.extend(fut.result())
            except Exception as exc:
                all_records.append({
                    "worker_id": -1,
                    "scenario": "?",
                    "success": False,
                    "engine_ms": 0.0,
                    "llm_ms": 0.0,
                    "error": f"worker: {type(exc).__name__}: {exc}",
                })
    elapsed_s = time.perf_counter() - start

    gc.collect()
    mem_after, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    mem_delta_mb = (mem_after - mem_before) / (1024 * 1024)

    total_requests = workers * len(SCENARIOS)
    successful = [r for r in all_records if r["success"]]
    failed = [r for r in all_records if not r["success"]]

    engine_latencies = [r["engine_ms"] for r in all_records if r["engine_ms"] > 0]
    llm_latencies = [r["llm_ms"] for r in successful]

    return {
        "workers": workers,
        "total_requests": total_requests,
        "completed": len(successful),
        "errors": len(failed),
        "error_samples": [r["error"] for r in failed[:3]],
        "elapsed_s": elapsed_s,
        "throughput_rps": len(successful) / elapsed_s if elapsed_s > 0 else 0,
        "engine_p50_ms": _percentile(engine_latencies, 50),
        "engine_p99_ms": _percentile(engine_latencies, 99),
        "llm_p50_ms": _percentile(llm_latencies, 50),
        "llm_p95_ms": _percentile(llm_latencies, 95),
        "llm_p99_ms": _percentile(llm_latencies, 99),
        "llm_max_ms": max(llm_latencies) if llm_latencies else 0.0,
        "mem_delta_mb": mem_delta_mb,
        "peak_mem_mb": peak / (1024 * 1024),
    }


def _run_engine_only_level(workers: int) -> dict:
    engine = _build_engine()

    for _ in range(10):
        for sc in SCENARIOS:
            engine.resolve(_build_ctx(sc))

    gc.collect()
    tracemalloc.start()
    mem_before, _ = tracemalloc.get_traced_memory()

    start = time.perf_counter()
    all_records: list[dict] = []
    deadlocks = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(_engine_only_worker, worker_id, engine): worker_id
            for worker_id in range(workers)
        }
        pending = set(future_map)
        try:
            for fut in as_completed(future_map, timeout=60):
                pending.discard(fut)
                worker_id = future_map[fut]
                try:
                    all_records.extend(fut.result())
                except Exception as exc:
                    all_records.extend(
                        _engine_only_error_records(
                            worker_id,
                            f"worker: {type(exc).__name__}: {exc}",
                        )
                    )
        except FuturesTimeoutError:
            for fut in pending:
                deadlocks += 1
                fut.cancel()
                all_records.extend(
                    _engine_only_error_records(
                        future_map[fut],
                        "worker: timeout/deadlock",
                    )
                )
    elapsed_s = time.perf_counter() - start

    gc.collect()
    mem_after, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    mem_delta_mb = (mem_after - mem_before) / (1024 * 1024)

    total_requests = workers * len(SCENARIOS)
    successful = [r for r in all_records if r["success"]]
    failed = [r for r in all_records if not r["success"]]
    engine_latencies = [r["engine_ms"] for r in all_records if r["engine_ms"] > 0]
    contamination_errors = sum(1 for r in all_records if r["contamination"])

    return {
        "workers": workers,
        "total_requests": total_requests,
        "completed": len(successful),
        "errors": len(failed),
        "deadlocks": deadlocks,
        "contamination_errors": contamination_errors,
        "error_samples": [r["error"] for r in failed[:3]],
        "elapsed_s": elapsed_s,
        "throughput_rps": len(successful) / elapsed_s if elapsed_s > 0 else 0,
        "engine_p50_ms": _percentile(engine_latencies, 50),
        "engine_p95_ms": _percentile(engine_latencies, 95),
        "engine_p99_ms": _percentile(engine_latencies, 99),
        "mem_delta_mb": mem_delta_mb,
        "peak_mem_mb": peak / (1024 * 1024),
    }


def _print_engine_only_summary(results: list[dict]) -> None:
    _, store_source = _get_base_store()
    header = (
        f"{'Workers':>8} {'Reqs':>6} {'OK':>5} {'Err':>4} {'Dead':>5} "
        f"{'Elapsed':>9} {'Throughput':>12} {'Eng p50':>9} {'Eng p95':>9} "
        f"{'Eng p99':>9} {'MemMB':>8} {'Result':>8}"
    )
    line = "=" * len(header)

    print("\n\n" + line)
    print("STRESS TEST — Engine only")
    print(f"Store source: {store_source}")
    print(line)
    print(header)
    print("-" * len(header))
    for r in sorted(results, key=lambda item: item["workers"]):
        result_str = "PASS" if r["pass"] else "FAIL"
        print(
            f"{r['workers']:>8} "
            f"{r['total_requests']:>6} "
            f"{r['completed']:>5} "
            f"{r['errors']:>4} "
            f"{r['deadlocks']:>5} "
            f"{r['elapsed_s']:>8.2f}s "
            f"{r['throughput_rps']:>10.2f}/s "
            f"{r['engine_p50_ms']:>7.2f}ms "
            f"{r['engine_p95_ms']:>7.2f}ms "
            f"{r['engine_p99_ms']:>7.2f}ms "
            f"{r['mem_delta_mb']:>6.2f}MB "
            f"{result_str:>8}"
        )
    print(line)
    print()


# ── Tests ───────────────────────────────────────────────────

@pytest.mark.parametrize("workers", LOAD_LEVELS)
def test_stress_llm_load(ollama_client, workers):
    metrics = _run_load_level(workers, ollama_client)

    # PASS criteria
    checks = {
        "0 errores": metrics["errors"] == 0,
        "engine p99 < 10ms": metrics["engine_p99_ms"] < ENGINE_P99_LIMIT_MS,
        "memoria estable": metrics["mem_delta_mb"] < MEMORY_GROWTH_LIMIT_MB,
    }
    metrics["checks"] = checks
    metrics["pass"] = all(checks.values())
    RESULTS.append(metrics)

    assert metrics["pass"], (
        f"Load {workers} workers FAILED:\n"
        + "\n".join(f"  {k}: {v}" for k, v in checks.items())
        + f"\nerrores: {metrics['errors']} / {metrics['total_requests']}\n"
        + f"engine p99: {metrics['engine_p99_ms']:.2f}ms\n"
        + f"mem delta: {metrics['mem_delta_mb']:.2f}MB\n"
        + (f"muestras de error: {metrics['error_samples']}" if metrics['error_samples'] else "")
    )


def test_engine_only_stress():
    engine_results: list[dict] = []
    failures: list[str] = []

    for workers in LOAD_LEVELS:
        metrics = _run_engine_only_level(workers)
        checks = {
            "0 errores": metrics["errors"] == 0,
            "0 deadlocks": metrics["deadlocks"] == 0,
            "0 contaminacion": metrics["contamination_errors"] == 0,
            "engine p99 < 10ms": metrics["engine_p99_ms"] < ENGINE_P99_LIMIT_MS,
        }
        metrics["checks"] = checks
        metrics["pass"] = all(checks.values())
        engine_results.append(metrics)

        if not metrics["pass"]:
            failures.append(
                f"Load {workers} workers FAILED:\n"
                + "\n".join(f"  {name}: {ok}" for name, ok in checks.items())
                + f"\nerrores: {metrics['errors']} / {metrics['total_requests']}"
                + f"\ndeadlocks: {metrics['deadlocks']}"
                + f"\ncontaminacion: {metrics['contamination_errors']}"
                + f"\nengine p99: {metrics['engine_p99_ms']:.2f}ms"
                + (
                    f"\nmuestras de error: {metrics['error_samples']}"
                    if metrics["error_samples"]
                    else ""
                )
            )

    _print_engine_only_summary(engine_results)
    assert not failures, "\n\n".join(failures)


# ── Tabla final ─────────────────────────────────────────────

def test_zzz_print_summary():
    if not RESULTS:
        pytest.skip("Sin resultados")

    # Baseline: el nivel más bajo sirve de referencia para estimar cola LLM
    baseline_llm_p50 = RESULTS[0]["llm_p50_ms"] if RESULTS else 0

    header1 = (
        f"{'Workers':>8} {'Reqs':>6} {'OK':>5} {'Err':>4} {'Elapsed':>9} "
        f"{'Throughput':>12} {'Eng p50':>9} {'Eng p99':>9} "
        f"{'LLM p50':>9} {'LLM p95':>9} {'LLM p99':>9} {'LLM max':>9} "
        f"{'Queue~':>9} {'MemMB':>8} {'Result':>8}"
    )
    line = "=" * len(header1)

    _, store_source = _get_base_store()

    print("\n\n" + line)
    print(f"STRESS TEST — Engine + LLM concurrente ({OLLAMA_MODEL})")
    print(f"Store source: {store_source}")
    print(line)
    print(header1)
    print("-" * len(header1))
    for r in sorted(RESULTS, key=lambda x: x["workers"]):
        queue_est = max(0, r["llm_p50_ms"] - baseline_llm_p50)
        result_str = "PASS" if r["pass"] else "FAIL"
        print(
            f"{r['workers']:>8} "
            f"{r['total_requests']:>6} "
            f"{r['completed']:>5} "
            f"{r['errors']:>4} "
            f"{r['elapsed_s']:>8.1f}s "
            f"{r['throughput_rps']:>10.2f}/s "
            f"{r['engine_p50_ms']:>7.2f}ms "
            f"{r['engine_p99_ms']:>7.2f}ms "
            f"{r['llm_p50_ms']:>7.0f}ms "
            f"{r['llm_p95_ms']:>7.0f}ms "
            f"{r['llm_p99_ms']:>7.0f}ms "
            f"{r['llm_max_ms']:>7.0f}ms "
            f"{queue_est:>7.0f}ms "
            f"{r['mem_delta_mb']:>6.2f}MB "
            f"{result_str:>8}"
        )
    print(line)

    # Detalle de fallos si hay
    for r in RESULTS:
        if not r["pass"]:
            print(f"\n> {r['workers']} workers — FAIL")
            for name, ok in r["checks"].items():
                print(f"    [{('OK' if ok else 'X')}] {name}")
            if r["error_samples"]:
                print("    Errores (primeros 3):")
                for e in r["error_samples"]:
                    print(f"      • {e}")
    print()
