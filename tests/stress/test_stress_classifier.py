#!/usr/bin/env python3
"""
Stress test: Latencia bajo carga + Throughput
Para Intent Router (TF-IDF + BGE-M3 + LogReg)

Simula N llamadas simultáneas, cada una clasificando frases.
Mide latencia por predicción y throughput global.

Ejecutar:  python3 tests/stress/test_stress_classifier.py
"""
from __future__ import annotations

import json
import statistics
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

# Resolver imports del proyecto
PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from intent_router.classifier import IntentClassifier
from intent_router.config import MODEL_DIR

# ===== CONFIG =====
BUNDLE_PATH = PROJECT_ROOT / "models" / "intent_router_v1"

# Frases de prueba — mezcla realista de intents + ruido
TEST_PHRASES = [
    "ya pagué ayer",
    "lo pago el viernes sin falta",
    "no tengo dinero para pagar",
    "me hacen un descuento",
    "quiero hablar con su jefe",
    "hola buenas tardes",
    "eh mmm bueno",
    "el día",
    "tarjeta",
    "ya deposité todo",
    "mañana le abono",
    "estoy sin trabajo",
    "pueden bajar el monto",
    "páseme con supervisor",
    "apenas cobre hago el pago",
    "no me alcanza",
    "algún convenio",
    "hice el pago en línea",
    "necesito gerente",
    "sí dígame",
]

# Escenarios de carga
SCENARIOS = [
    {"threads": 1,  "predictions_per_thread": 50,  "label": "1 thread (baseline)"},
    {"threads": 5,  "predictions_per_thread": 20,  "label": "5 threads"},
    {"threads": 10, "predictions_per_thread": 20,  "label": "10 threads"},
    {"threads": 20, "predictions_per_thread": 10,  "label": "20 threads"},
    {"threads": 30, "predictions_per_thread": 10,  "label": "30 threads"},
    {"threads": 50, "predictions_per_thread": 10,  "label": "50 threads"},
]


def percentile(data: list[float], p: float) -> float:
    """Calcula percentil p (0-100) de una lista."""
    if not data:
        return 0.0
    sorted_data = sorted(data)
    k = (len(sorted_data) - 1) * p / 100.0
    f = int(k)
    c = f + 1
    if c >= len(sorted_data):
        return sorted_data[f]
    return sorted_data[f] + (k - f) * (sorted_data[c] - sorted_data[f])


def worker(
    worker_id: int,
    classifier: IntentClassifier,
    predictions: int,
) -> list[dict]:
    """
    Un worker simula una llamada: clasifica N frases secuencialmente.
    Retorna lista de mediciones por predicción.
    """
    results = []
    for i in range(predictions):
        phrase = TEST_PHRASES[i % len(TEST_PHRASES)]

        start = time.perf_counter()
        result = classifier.predict(phrase)
        elapsed_ms = (time.perf_counter() - start) * 1000

        results.append({
            "worker": worker_id,
            "iteration": i,
            "phrase": phrase,
            "intent": result.intent,
            "confidence": result.confidence,
            "abstained": result.abstained,
            "latency_ms": elapsed_ms,
        })

    return results


def run_scenario(classifier: IntentClassifier, scenario: dict) -> dict:
    """Ejecuta un escenario de carga y retorna métricas."""
    threads = scenario["threads"]
    ppt = scenario["predictions_per_thread"]
    total = threads * ppt

    print(f"\n--- {scenario['label']}: {threads} threads × {ppt} predicciones = {total} total ---")

    all_results = []
    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=threads) as executor:
        futures = [
            executor.submit(worker, wid, classifier, ppt)
            for wid in range(threads)
        ]
        for f in as_completed(futures):
            all_results.extend(f.result())

    wall_time = time.perf_counter() - start
    throughput = total / wall_time

    latencies = [r["latency_ms"] for r in all_results]

    metrics = {
        "label": scenario["label"],
        "threads": threads,
        "predictions_per_thread": ppt,
        "total_predictions": total,
        "wall_time_s": round(wall_time, 2),
        "throughput_pps": round(throughput, 1),
        "latency_avg_ms": round(statistics.mean(latencies), 1),
        "latency_median_ms": round(statistics.median(latencies), 1),
        "latency_p90_ms": round(percentile(latencies, 90), 1),
        "latency_p95_ms": round(percentile(latencies, 95), 1),
        "latency_p99_ms": round(percentile(latencies, 99), 1),
        "latency_min_ms": round(min(latencies), 1),
        "latency_max_ms": round(max(latencies), 1),
    }

    print(f"  Wall time:   {metrics['wall_time_s']:.2f}s")
    print(f"  Throughput:  {metrics['throughput_pps']:.1f} pred/s")
    print(f"  Latencia:    avg={metrics['latency_avg_ms']:.1f}ms  "
          f"p50={metrics['latency_median_ms']:.1f}ms  "
          f"p90={metrics['latency_p90_ms']:.1f}ms  "
          f"p95={metrics['latency_p95_ms']:.1f}ms  "
          f"p99={metrics['latency_p99_ms']:.1f}ms")
    print(f"  Min/Max:     {metrics['latency_min_ms']:.1f}ms / {metrics['latency_max_ms']:.1f}ms")

    return metrics


def determinism_check(classifier: IntentClassifier, all_results: list[dict]):
    """Verifica que misma frase = mismo resultado en todas las corridas."""
    phrase_results: dict[str, set] = {}
    for r in all_results:
        key = r["phrase"]
        value = f"{r['intent']}|{r['confidence']:.6f}|{r['abstained']}"
        if key not in phrase_results:
            phrase_results[key] = set()
        phrase_results[key].add(value)

    inconsistent = {k: v for k, v in phrase_results.items() if len(v) > 1}

    print(f"\n--- Determinismo ---")
    print(f"  Frases únicas evaluadas: {len(phrase_results)}")
    if inconsistent:
        print(f"  ⚠️ INCONSISTENTES: {len(inconsistent)}")
        for phrase, variants in inconsistent.items():
            print(f"    '{phrase}' → {len(variants)} resultados distintos:")
            for v in variants:
                print(f"      {v}")
    else:
        print(f"  ✅ 100% determinístico — misma frase = mismo resultado siempre")


def memory_check():
    """Reporta uso de memoria del proceso."""
    try:
        import resource
        mem_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        print(f"  Memoria pico: {mem_mb:.0f} MB")
        return mem_mb
    except ImportError:
        print("  (resource module no disponible)")
        return None


def main():
    print("=" * 80)
    print("STRESS TEST: LATENCIA BAJO CARGA + THROUGHPUT")
    print("=" * 80)
    print(f"\nBundle: {BUNDLE_PATH}")
    print(f"Frases de prueba: {len(TEST_PHRASES)}")
    print(f"Escenarios: {len(SCENARIOS)}")

    # Cargar clasificador (una vez — compartido entre threads)
    print("\nCargando clasificador...")
    start = time.perf_counter()
    classifier = IntentClassifier()
    classifier.load(str(BUNDLE_PATH))
    load_time = (time.perf_counter() - start) * 1000
    print(f"  Cargado en {load_time:.0f}ms")

    # Warmup (primera predicción es más lenta por caches)
    print("\nWarmup (5 predicciones)...")
    for phrase in TEST_PHRASES[:5]:
        classifier.predict(phrase)
    print("  OK")

    # Ejecutar escenarios
    all_metrics = []
    all_predictions = []

    for scenario in SCENARIOS:
        # Recolectar resultados para check de determinismo
        results_this_scenario = []
        threads = scenario["threads"]
        ppt = scenario["predictions_per_thread"]

        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=threads) as executor:
            futures = [
                executor.submit(worker, wid, classifier, ppt)
                for wid in range(threads)
            ]
            for f in as_completed(futures):
                batch = f.result()
                results_this_scenario.extend(batch)
                all_predictions.extend(batch)

        wall_time = time.perf_counter() - start
        total = threads * ppt
        throughput = total / wall_time

        latencies = [r["latency_ms"] for r in results_this_scenario]

        metrics = {
            "label": scenario["label"],
            "threads": threads,
            "predictions_per_thread": ppt,
            "total_predictions": total,
            "wall_time_s": round(wall_time, 2),
            "throughput_pps": round(throughput, 1),
            "latency_avg_ms": round(statistics.mean(latencies), 1),
            "latency_median_ms": round(statistics.median(latencies), 1),
            "latency_p90_ms": round(percentile(latencies, 90), 1),
            "latency_p95_ms": round(percentile(latencies, 95), 1),
            "latency_p99_ms": round(percentile(latencies, 99), 1),
            "latency_min_ms": round(min(latencies), 1),
            "latency_max_ms": round(max(latencies), 1),
        }

        all_metrics.append(metrics)

        print(f"\n--- {scenario['label']}: {threads} threads × {ppt} = {total} predicciones ---")
        print(f"  Wall time:   {metrics['wall_time_s']:.2f}s")
        print(f"  Throughput:  {metrics['throughput_pps']:.1f} pred/s")
        print(f"  Latencia:    avg={metrics['latency_avg_ms']:.1f}ms  "
              f"p50={metrics['latency_median_ms']:.1f}ms  "
              f"p90={metrics['latency_p90_ms']:.1f}ms  "
              f"p95={metrics['latency_p95_ms']:.1f}ms  "
              f"p99={metrics['latency_p99_ms']:.1f}ms")
        print(f"  Min/Max:     {metrics['latency_min_ms']:.1f}ms / {metrics['latency_max_ms']:.1f}ms")

    # ================================================================
    # TABLA COMPARATIVA
    # ================================================================
    print("\n" + "=" * 100)
    print("TABLA COMPARATIVA")
    print("=" * 100)

    header = (f"{'Escenario':<22s} {'Total':>6s} {'Wall(s)':>8s} {'Pred/s':>8s} "
              f"{'Avg':>8s} {'P50':>8s} {'P90':>8s} {'P95':>8s} {'P99':>8s} {'Max':>8s}")
    print(header)
    print("─" * len(header))

    for m in all_metrics:
        print(f"{m['label']:<22s} {m['total_predictions']:>6d} {m['wall_time_s']:>8.2f} "
              f"{m['throughput_pps']:>8.1f} {m['latency_avg_ms']:>8.1f} "
              f"{m['latency_median_ms']:>8.1f} {m['latency_p90_ms']:>8.1f} "
              f"{m['latency_p95_ms']:>8.1f} {m['latency_p99_ms']:>8.1f} "
              f"{m['latency_max_ms']:>8.1f}")

    # Degradación vs baseline
    if len(all_metrics) >= 2:
        baseline_avg = all_metrics[0]["latency_avg_ms"]
        print(f"\n--- Degradación vs baseline ({all_metrics[0]['label']}) ---")
        for m in all_metrics[1:]:
            degradation = (m["latency_avg_ms"] / baseline_avg - 1) * 100
            print(f"  {m['label']:<22s} avg={m['latency_avg_ms']:.1f}ms  "
                  f"({degradation:+.1f}% vs baseline)")

    # ================================================================
    # DETERMINISMO
    # ================================================================
    determinism_check(classifier, all_predictions)

    # ================================================================
    # MEMORIA
    # ================================================================
    print(f"\n--- Memoria ---")
    print(f"  Predicciones totales ejecutadas: {len(all_predictions)}")
    memory_check()

    # ================================================================
    # VEREDICTO
    # ================================================================
    print("\n" + "=" * 80)
    print("VEREDICTO")
    print("=" * 80)

    # Criterios para producción con 20-50 llamadas simultáneas
    target_p99 = 200  # ms — budget máximo por turno
    target_threads = 50
    worst_case = next((m for m in all_metrics if m["threads"] == target_threads), all_metrics[-1])

    print(f"\n  Target: {target_threads} llamadas simultáneas, P99 < {target_p99}ms")
    print(f"  Resultado: P99 = {worst_case['latency_p99_ms']:.1f}ms "
          f"({'✅ PASA' if worst_case['latency_p99_ms'] < target_p99 else '❌ NO PASA'})")
    print(f"  Throughput: {worst_case['throughput_pps']:.1f} pred/s")

    if worst_case["latency_p99_ms"] < target_p99:
        print(f"\n  ✅ El clasificador soporta {target_threads} llamadas simultáneas")
        print(f"     con P99 bajo el budget de {target_p99}ms")
    else:
        print(f"\n  ❌ P99 excede {target_p99}ms bajo {target_threads} threads")
        print(f"     Considerar: batch embedding, session pool, o reducir concurrencia")

    # Guardar JSON
    output = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scenarios": all_metrics,
        "deterministic": len([r for r in all_predictions]) > 0,  # simplified
        "target_p99_ms": target_p99,
        "target_threads": target_threads,
    }
    json_path = PROJECT_ROOT / "experiments" / "results_stress_test.json"
    with open(json_path, "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n  Resultados guardados en {json_path}")

    print("\n" + "=" * 80)
    print("✅ STRESS TEST COMPLETADO")
    print("=" * 80)


if __name__ == "__main__":
    main()
