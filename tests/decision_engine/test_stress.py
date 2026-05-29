"""
Tests de stress del Decision Engine bajo carga concurrente real.

Replica el patrón del Adapter: GoldenBridge es async pero el engine es sync,
así que el Adapter usa ThreadPoolExecutor para hacer el bridge. Aquí
simulamos N llamadas concurrentes hitting el mismo KnowledgeStore compartido.

Objetivos:
  - 20 threads:  p99 < 5ms
  - 50 threads:  p99 < 10ms
  - 100 threads: p99 < 20ms
  - Sin leak de memoria después de 10,000 resolves
  - Sin deadlocks — todos los threads terminan

Ejecutar:
    pytest tests/test_stress.py -v -s
"""
from __future__ import annotations

import gc
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal

import pytest

from src.decision_engine.engine import (
    DecisionEngine,
    KnowledgeStore,
    Rule,
    SessionContext,
)


# ── Helpers ─────────────────────────────────────────────────

def _make_rule(
    rule_id: str,
    priority: int = 10,
    conditions: dict | None = None,
    product: str | None = None,
    next_state: str = "PAGO_TOTAL",
    needs_llm: bool = False,
) -> Rule:
    return Rule(
        rule_id=rule_id,
        campaign_id="bam_mora30",
        state="ESCUCHA_CLIENTE",
        intent="acepta_pagar",
        conditions=conditions or {},
        action="go_to_payment",
        action_params={"min_amount": "outstanding_balance * 0.10"},
        product_code=product,
        priority=priority,
        version=1,
        next_state=next_state,
        templates=["Puede pagar {outstanding_balance} hoy."],
        needs_llm=needs_llm,
        strategy_prompt=None,
        events=None,
        escalation=None,
    )


def _build_store() -> KnowledgeStore:
    """Store realista con varias reglas (prioridad + producto + condiciones)."""
    store = KnowledgeStore()
    rules = [
        _make_rule("r_high_15", priority=30,
                   conditions={"days_past_due": {"op": "<=", "value": 15}}),
        _make_rule("r_med_30", priority=20,
                   conditions={"days_past_due": {"op": "<=", "value": 30}},
                   next_state="ASEGURAR_FECHA_HORA"),
        _make_rule("r_gold", priority=25, product="TC-BAM-GOLD"),
        _make_rule("r_plat", priority=25, product="TC-BAM-PLAT"),
        _make_rule("r_default", priority=5, next_state="NEGOCIACION"),
    ]
    for r in rules:
        store._rules.setdefault((r.campaign_id, r.state, r.intent), []).append(r)
    store._rule_count = len(rules)
    store._version = "stress-test"
    return store


def _build_ctx() -> SessionContext:
    return SessionContext(
        campaign_id="bam_mora30",
        customer_id="C001",
        state="ESCUCHA_CLIENTE",
        intent="acepta_pagar",
        intent_confidence=0.95,
        days_past_due=10,
        outstanding_balance=Decimal("1200"),
        segment="A",
        product_code="TC-BAM-GOLD",
        client_name="Cliente Prueba",
        previous_attempts=0,
        turn_count=3,
    )


def _percentile(data: list[float], p: float) -> float:
    if not data:
        return 0.0
    s = sorted(data)
    idx = max(0, min(len(s) - 1, int(round(p / 100.0 * (len(s) - 1)))))
    return s[idx]


def _worker(engine: DecisionEngine, ctx: SessionContext, iterations: int) -> list[float]:
    """Ejecuta `iterations` resolves y retorna latencias en ms."""
    latencies: list[float] = []
    append = latencies.append
    perf = time.perf_counter
    resolve = engine.resolve
    for _ in range(iterations):
        t0 = perf()
        resolve(ctx)
        append((perf() - t0) * 1000.0)
    return latencies


def _run_scenario(threads: int, resolves_per_thread: int) -> dict:
    """Corre N threads x M resolves contra un engine compartido."""
    engine = DecisionEngine(_build_store())
    ctx = _build_ctx()

    # Warmup: estabiliza JIT/cache antes de medir
    for _ in range(200):
        engine.resolve(ctx)

    all_latencies: list[float] = []
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=threads) as pool:
        futures = [
            pool.submit(_worker, engine, ctx, resolves_per_thread)
            for _ in range(threads)
        ]
        for fut in as_completed(futures, timeout=60):
            all_latencies.extend(fut.result())
    elapsed = time.perf_counter() - start

    total = threads * resolves_per_thread
    return {
        "threads": threads,
        "total_resolves": total,
        "elapsed_s": elapsed,
        "throughput_rps": total / elapsed,
        "mean_ms": sum(all_latencies) / len(all_latencies),
        "p50_ms": _percentile(all_latencies, 50),
        "p95_ms": _percentile(all_latencies, 95),
        "p99_ms": _percentile(all_latencies, 99),
        "max_ms": max(all_latencies),
    }


# ── Recolector global para la tabla final ───────────────────

RESULTS: list[dict] = []


# ── Escenarios de throughput + latencia ─────────────────────

SCENARIOS = [
    # (threads, resolves_per_thread, target_p99_ms)
    (20, 500, 5.0),
    (50, 200, 10.0),
    (100, 100, 20.0),
]


@pytest.mark.parametrize("threads,resolves_per_thread,target_p99", SCENARIOS)
def test_stress_throughput_and_latency(threads, resolves_per_thread, target_p99):
    """Mide throughput y latencia bajo N threads concurrentes."""
    metrics = _run_scenario(threads, resolves_per_thread)
    metrics["target_p99"] = target_p99
    metrics["pass"] = metrics["p99_ms"] < target_p99
    RESULTS.append(metrics)

    assert metrics["pass"], (
        f"{threads} threads: p99={metrics['p99_ms']:.2f}ms "
        f"excede objetivo <{target_p99}ms "
        f"(p50={metrics['p50_ms']:.2f}ms, p95={metrics['p95_ms']:.2f}ms)"
    )


# ── Memory leak ─────────────────────────────────────────────

def test_no_memory_leak_after_10k_resolves():
    """Tras 10,000 resolves la memoria no debe crecer > 5MB."""
    engine = DecisionEngine(_build_store())
    ctx = _build_ctx()

    # Warmup para estabilizar allocations de primer uso
    for _ in range(500):
        engine.resolve(ctx)
    gc.collect()

    tracemalloc.start()
    current_before, _ = tracemalloc.get_traced_memory()

    for _ in range(10_000):
        engine.resolve(ctx)

    gc.collect()
    current_after, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    growth_mb = (current_after - current_before) / (1024 * 1024)
    peak_mb = peak / (1024 * 1024)

    assert growth_mb < 5.0, (
        f"Memoria creció {growth_mb:.2f}MB tras 10k resolves "
        f"(peak={peak_mb:.2f}MB) — posible leak"
    )


# ── No deadlocks ────────────────────────────────────────────

def test_no_deadlock_under_high_concurrency():
    """100 threads x 100 tasks = 10k resolves completan sin colgarse."""
    engine = DecisionEngine(_build_store())
    ctx = _build_ctx()
    total_tasks = 10_000

    completed = 0
    errors: list[str] = []
    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=100) as pool:
        futures = [pool.submit(engine.resolve, ctx) for _ in range(total_tasks)]
        for fut in as_completed(futures, timeout=30):
            try:
                fut.result()
                completed += 1
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
    elapsed = time.perf_counter() - start

    assert completed == total_tasks, (
        f"Solo {completed}/{total_tasks} completaron, errores: {errors[:3]}"
    )
    assert elapsed < 30, f"Tomó {elapsed:.1f}s (>30s — posible deadlock)"


# ── Contención del KnowledgeStore ───────────────────────────

def test_concurrent_reads_no_degradation():
    """
    Lectura compartida del KnowledgeStore no debe degradarse bajo concurrencia.

    Compara p50 de 1 thread vs p50 de 50 threads concurrentes. Bajo GIL de
    Python la degradación debería ser < 5x (las lecturas a dicts son thread-safe
    y no toman locks en CPython).
    """
    engine = DecisionEngine(_build_store())
    ctx = _build_ctx()

    for _ in range(200):
        engine.resolve(ctx)

    single = _worker(engine, ctx, 1000)
    baseline_p50 = _percentile(single, 50)

    concurrent_lat: list[float] = []
    with ThreadPoolExecutor(max_workers=50) as pool:
        futures = [pool.submit(_worker, engine, ctx, 200) for _ in range(50)]
        for fut in as_completed(futures, timeout=60):
            concurrent_lat.extend(fut.result())
    concurrent_p50 = _percentile(concurrent_lat, 50)

    ratio = concurrent_p50 / baseline_p50 if baseline_p50 > 0 else 0.0
    assert ratio < 5.0, (
        f"KnowledgeStore se degrada bajo concurrencia: "
        f"p50 single={baseline_p50:.3f}ms vs 50-threads={concurrent_p50:.3f}ms "
        f"(ratio={ratio:.2f}x, esperado <5x)"
    )


# ── Resumen final ───────────────────────────────────────────

def test_zzz_print_summary():
    """Imprime la tabla resumen al final. Nombrado zzz para que corra último."""
    if not RESULTS:
        pytest.skip("No hay resultados de escenarios para resumir")

    header = (
        f"{'Threads':>8} {'Total':>8} {'Elapsed':>10} {'Throughput':>13} "
        f"{'Mean':>8} {'p50':>8} {'p95':>8} {'p99':>8} "
        f"{'Target':>9} {'Result':>8}"
    )
    line = "=" * len(header)

    print("\n\n" + line)
    print("STRESS TEST — Decision Engine")
    print(line)
    print(header)
    print("-" * len(header))
    for r in sorted(RESULTS, key=lambda x: x["threads"]):
        status = "PASS" if r["pass"] else "FAIL"
        print(
            f"{r['threads']:>8} {r['total_resolves']:>8} "
            f"{r['elapsed_s']:>9.2f}s {r['throughput_rps']:>11.0f}/s "
            f"{r['mean_ms']:>6.2f}ms {r['p50_ms']:>6.2f}ms "
            f"{r['p95_ms']:>6.2f}ms {r['p99_ms']:>6.2f}ms "
            f"{r['target_p99']:>7.0f}ms {status:>8}"
        )
    print(line + "\n")
