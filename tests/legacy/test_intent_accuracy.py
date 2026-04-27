"""
Intent classification accuracy + consistency test.

Reads a labeled corpus (corpus_intent_testing_500.csv, 501 phrases), builds
the same prompt used by intent_router.py (GoldenBridge), queries Ollama
(qwen2.5:7b, temperature=0.0) 3 times per phrase, and reports accuracy +
consistency metrics.

Run:
    pytest tests/test_intent_accuracy.py -v -s
"""
from __future__ import annotations

import csv
import json
import os
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest
import requests
import yaml


REPO_ROOT = Path(__file__).resolve().parent.parent


def _find_file(env_var: str, candidates: List[Path]) -> Path:
    override = os.getenv(env_var)
    if override:
        p = Path(override)
        if p.is_file():
            return p
        raise FileNotFoundError(f"{env_var}={override} no existe")
    for c in candidates:
        if c.is_file():
            return c
    tried = "\n  ".join(str(c) for c in candidates)
    raise FileNotFoundError(
        f"No se encontró el archivo. Set {env_var} o coloca el archivo en una de:\n  {tried}"
    )


CORPUS_CANDIDATES = [
    REPO_ROOT / "tests" / "corpus_intent_testing_500.csv",
    REPO_ROOT / "docs" / "corpus_intent_testing_500.csv",
    REPO_ROOT / "tests" / "corpus_intent_testing.csv",
    REPO_ROOT / "docs" / "corpus_intent_testing.csv",
]
YAML_CANDIDATES = [
    REPO_ROOT / "docs" / "bam_mora30_primer_contacto.yaml",
    REPO_ROOT / "tests" / "bam_mora30_primer_contacto.yaml",
    REPO_ROOT / "bam_mora30_primer_contacto.yaml",
]

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
OLLAMA_TIMEOUT = float(os.getenv("OLLAMA_TIMEOUT", "60"))
NUM_RUNS = int(os.getenv("INTENT_NUM_RUNS", "3"))
EST_SEC_PER_REQUEST = float(os.getenv("INTENT_EST_SEC_PER_REQUEST", "2.0"))
HIGH_CONFIDENCE_THRESHOLD = float(
    os.getenv("INTENT_HIGH_CONFIDENCE_THRESHOLD", "0.80")
)
RESULTS_JSON_PATH = os.getenv("INTENT_RESULTS_JSON", "").strip()

# Mirror the _INTENT_DESCRIPTIONS map used by intent_router.py so the prompt
# is byte-for-byte comparable. Any intent not in this dict is auto-described
# via _generate_intent_description, same fallback logic as the router.
_INTENT_DESCRIPTIONS = {
    "acepta": "User agrees or accepts",
    "rechaza": "User declines or refuses",
    "responde": "User provides a response or answer to the question asked",
    "respuesta_positiva": "Affirmative response (yes, ok, sure, sí, claro, bueno)",
    "respuesta_negativa": "Negative response (no, not interested, no gracias)",
    "respuesta_confusa": "Response is unclear or needs clarification",
    "conforme": "User is satisfied or in agreement",
    "no_conforme": "User is dissatisfied or disagrees",
    "es_titular": "User confirms they are the account holder or intended person (sí, yo soy, él/ella habla)",
    "no_es_titular": "Someone else answered; the intended person is not available or wrong number",
    "no_disponible": "User cannot talk right now or is busy",
    "acepta_escuchar": "User agrees to hear the offer or continue (sí, cuénteme, dígame, claro)",
    "no_tiene_tiempo": "User says they don't have time but does not firmly reject",
    "rechazo_directo": "User firmly and directly rejects (no me interesa, no gracias)",
    "interes": "User shows interest in the product or offer",
    "quiere_mas_info": "User wants more information or details",
    "quiere_personalizar": "User wants a personalized recommendation",
    "desinteres": "User shows lack of interest",
    "objecion": "User raises a concern, doubt, or objection",
    "resuelve_duda": "User's objection has been addressed, they seem satisfied",
    "sigue_con_dudas": "User still has unresolved concerns",
    "tiene_dudas": "User has questions or concerns about the offer",
    "insiste_rechazo": "User insists on their refusal after initial objection handling",
    "rechazo_final": "User gives a definitive final refusal",
    "rechazo": "User rejects the offer",
    "no_quiere_reagendar": "User does not want to schedule a callback",
    "da_horario": "User provides a preferred time or schedule for callback",
    "comparte_habitos": "User shares their spending habits, preferences, or lifestyle",
    "no_quiere_compartir": "User prefers not to share personal information",
    "new_intent": "User provides any response that indicates willingness to continue",
    "cierre": "User has answered the question; ready to close or move to next step",
}


def _generate_intent_description(intent: str, objective: str = "") -> str:
    readable = intent.replace("_", " ")
    if readable.startswith("es "):
        return f"User confirms: {readable}"
    if readable.startswith("no es ") or readable.startswith("no "):
        return f"User denies or declines: {readable}"
    if readable.startswith("acepta") or readable.startswith("quiere"):
        return f"User accepts or wants: {readable}"
    if readable.startswith("insiste") or readable.startswith("rechazo"):
        return f"User firmly declines: {readable}"
    if readable.startswith("da ") or readable.startswith("comparte"):
        return f"User provides or shares: {readable}"
    if objective:
        return f"User's response indicates: {readable} (context: {objective[:100]})"
    return f"User's response indicates: {readable}"


def _build_prompt(
    transcript: str,
    current_state: str,
    transitions: Dict[str, str],
    state_objective: str,
    agent_last_message: str,
    system_prompt_modifier: str,
) -> str:
    """Replicates IntentRouter._build_prompt from GoldenBridge intent_router.py."""
    parts = ["You are classifying user intent in a call center conversation."]
    parts.append(f"\nState: {current_state}")
    if state_objective:
        parts.append(f"Objective: {state_objective}")
    if agent_last_message:
        msg = agent_last_message[:300]
        parts.append(f'Agent just said: "{msg}"')
    parts.append(f'\nUser responded: "{transcript}"')

    parts.append("\nPossible intents:")
    for i, (intent, target) in enumerate(transitions.items(), 1):
        if intent in _INTENT_DESCRIPTIONS:
            desc = _INTENT_DESCRIPTIONS[intent]
        else:
            desc = _generate_intent_description(intent, state_objective)
        parts.append(f"{i}. {intent} — {desc}")
        parts.append(f"   → Transition to {target}")

    if system_prompt_modifier:
        parts.append(f"\nAdditional context:\n{system_prompt_modifier[:500]}")

    response_format = '{"intent": "name", "transition": "STATE", "confidence": 0.0-1.0}'
    parts.append(f"\nRespond ONLY with JSON (no markdown): {response_format}")
    parts.append('If no intent matches clearly: {"intent": null, "transition": null, "confidence": 0.0}')

    return "\n".join(parts)


def _parse_json_response(raw: str) -> Optional[Dict[str, Any]]:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                return json.loads(raw[start:end])
            except json.JSONDecodeError:
                return None
        return None


def _ollama_classify(prompt: str) -> Tuple[Optional[Dict[str, Any]], float, str]:
    """Call Ollama chat endpoint. Returns (parsed_json | None, latency_ms, raw_text)."""
    start = time.time()
    resp = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": OLLAMA_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.0},
        },
        timeout=OLLAMA_TIMEOUT,
    )
    latency_ms = (time.time() - start) * 1000
    resp.raise_for_status()
    raw = resp.json().get("message", {}).get("content", "")
    return _parse_json_response(raw), latency_ms, raw


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if not text:
        return default
    if text in {"1", "true", "t", "yes", "y", "si", "sí"}:
        return True
    if text in {"0", "false", "f", "no", "n"}:
        return False
    return default


def _infer_eval_group(row: Dict[str, str]) -> Tuple[str, bool]:
    eval_group = (row.get("eval_group") or "").strip().lower()
    notas = row.get("notas", "") or ""
    if not eval_group:
        if row.get("state") == "ESCUCHA_CLIENTE" and row.get("intent_correcto") == "pide_tiempo":
            eval_group = "taxonomy_gap"
        elif "AMBIGUO" in notas.upper():
            eval_group = "ambiguous"
        else:
            eval_group = "primary"

    include_primary_kpi = _parse_bool(
        row.get("include_primary_kpi"),
        default=(eval_group == "primary"),
    )
    return eval_group, include_primary_kpi


def _normalize_corpus_row(row: Dict[str, str], idx: int) -> Dict[str, Any]:
    required = ("frase", "state", "intent_correcto")
    missing = [col for col in required if not (row.get(col) or "").strip()]
    if missing:
        raise ValueError(f"Fila {idx} del corpus incompleta; faltan columnas: {', '.join(missing)}")

    eval_group, include_primary_kpi = _infer_eval_group(row)
    return {
        "case_id": (row.get("case_id") or f"{idx:03d}").strip(),
        "frase": (row.get("frase") or "").strip(),
        "state": (row.get("state") or "").strip(),
        "intent_correcto": (row.get("intent_correcto") or "").strip(),
        "dificultad": (row.get("dificultad") or "").strip(),
        "notas": (row.get("notas") or "").strip(),
        "eval_group": eval_group,
        "include_primary_kpi": include_primary_kpi,
    }


def _load_corpus() -> Tuple[List[Dict[str, Any]], Path]:
    path = _find_file("INTENT_CORPUS_PATH", CORPUS_CANDIDATES)
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [_normalize_corpus_row(row, idx) for idx, row in enumerate(rows, 1)], path


def _load_states() -> Tuple[Dict[str, Dict[str, Any]], Path]:
    path = _find_file("INTENT_CAMPAIGN_YAML", YAML_CANDIDATES)
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data["flow"], path


def _check_ollama_alive() -> bool:
    try:
        r = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5)
        return r.status_code == 200
    except requests.RequestException:
        return False


def _truncate(s: str, n: int) -> str:
    s = s.replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _fmt_secs(total_s: float) -> str:
    h = int(total_s // 3600)
    m = int((total_s % 3600) // 60)
    s = int(total_s % 60)
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def _format_case(row: Dict[str, Any]) -> str:
    return (
        f"{row['case_id']} [{row['state']}] esperado={row['intent_correcto']} "
        f'frase="{_truncate(row["frase"], 50)}"'
    )


def _audit_corpus(
    corpus: List[Dict[str, Any]],
    states: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    group_counts: Counter[str] = Counter()
    missing_state_cases: List[Dict[str, Any]] = []
    states_without_transitions: List[Dict[str, Any]] = []
    primary_schema_mismatches: List[Dict[str, Any]] = []
    excluded_schema_mismatches: List[Dict[str, Any]] = []

    for row in corpus:
        group_counts[row["eval_group"]] += 1
        state_def = states.get(row["state"])
        if state_def is None:
            missing_state_cases.append(row)
            continue

        transitions = state_def.get("transitions", {}) or {}
        if not transitions:
            states_without_transitions.append(row)
            continue

        if row["intent_correcto"] not in transitions:
            if row["include_primary_kpi"]:
                primary_schema_mismatches.append(row)
            else:
                excluded_schema_mismatches.append(row)

    return {
        "group_counts": group_counts,
        "missing_state_cases": missing_state_cases,
        "states_without_transitions": states_without_transitions,
        "primary_schema_mismatches": primary_schema_mismatches,
        "excluded_schema_mismatches": excluded_schema_mismatches,
    }


def _build_run_record(
    run_idx: int,
    expected_intent: str,
    transitions: Dict[str, str],
    parsed: Optional[Dict[str, Any]] = None,
    latency_ms: float = 0.0,
    raw_text: str = "",
    error: Optional[str] = None,
) -> Dict[str, Any]:
    parse_ok = isinstance(parsed, dict)
    returned_intent: Optional[str] = None
    confidence = 0.0
    transition = None

    if parse_ok:
        returned_intent = parsed.get("intent")
        if isinstance(returned_intent, str):
            returned_intent = returned_intent.strip() or None
        elif returned_intent is not None:
            returned_intent = str(returned_intent)

        transition = parsed.get("transition")
        try:
            confidence = float(parsed.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0

    schema_valid = returned_intent in transitions if returned_intent is not None else False
    semantic_match = returned_intent == expected_intent if returned_intent is not None else False
    usable_output = (
        error is None and parse_ok and returned_intent is not None and schema_valid
    )

    if error is not None:
        outcome_type = "request_error"
    elif not parse_ok:
        outcome_type = "parse_error"
    elif returned_intent is None:
        outcome_type = "null_intent"
    elif semantic_match and schema_valid:
        outcome_type = "correct"
    elif not schema_valid:
        outcome_type = "off_schema_output"
    else:
        outcome_type = "wrong_valid_intent"

    return {
        "run": run_idx,
        "intent": returned_intent,
        "transition": transition,
        "confidence": confidence,
        "latency_ms": latency_ms,
        "semantic_match": semantic_match,
        "schema_valid": schema_valid,
        "usable_output": usable_output,
        "correct": outcome_type == "correct",
        "outcome_type": outcome_type,
        "error": error,
        "raw_text": _truncate(raw_text, 120) if raw_text else "",
    }


def _format_run_label(run: Dict[str, Any]) -> str:
    intent = run["intent"] if run["intent"] is not None else "None"
    if run["outcome_type"] == "request_error":
        return "REQUEST_ERROR"
    if run["outcome_type"] == "correct":
        return str(intent)
    return f"{intent}/{run['outcome_type']}"


def _completed_runs(results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        run
        for result in results
        for run in result["runs"]
        if run["outcome_type"] != "request_error"
    ]


def _print_accuracy_by_difficulty(
    results: List[Dict[str, Any]],
    title: str,
) -> None:
    print(f"\n-- {title} --")
    by_dif_runs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for result in results:
        for run in result["runs"]:
            if run["outcome_type"] != "request_error":
                by_dif_runs[result["dificultad"]].append(run)

    for dificultad in ("facil", "media", "dificil"):
        rows = by_dif_runs.get(dificultad, [])
        if not rows:
            continue
        ok = sum(1 for run in rows if run["correct"])
        acc = ok / len(rows) * 100
        print(f"  {dificultad:8s} {acc:6.2f}%  ({ok}/{len(rows)})")


def _print_accuracy_by_state(
    results: List[Dict[str, Any]],
    title: str,
) -> None:
    print(f"\n-- {title} --")
    by_state_runs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for result in results:
        for run in result["runs"]:
            if run["outcome_type"] != "request_error":
                by_state_runs[result["state"]].append(run)

    for state in sorted(by_state_runs.keys()):
        rows = by_state_runs[state]
        ok = sum(1 for run in rows if run["correct"])
        acc = ok / len(rows) * 100
        print(f"  {state:30s} {acc:6.2f}%  ({ok}/{len(rows)})")


def _print_consistency_by_state(
    results: List[Dict[str, Any]],
    title: str,
    key: str = "raw_consistent",
) -> None:
    print(f"\n-- {title} --")
    by_state_phrases: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for result in results:
        by_state_phrases[result["state"]].append(result)

    for state in sorted(by_state_phrases.keys()):
        rows = by_state_phrases[state]
        consistent = sum(1 for result in rows if result[key])
        pct = consistent / len(rows) * 100
        print(f"  {state:30s} {pct:6.2f}%  ({consistent}/{len(rows)})")


def _print_outcome_distribution(
    runs: List[Dict[str, Any]],
    title: str,
) -> None:
    print(f"\n-- {title} --")
    dist = Counter(run["outcome_type"] for run in runs)
    ordered = [
        "correct",
        "wrong_valid_intent",
        "off_schema_output",
        "null_intent",
        "parse_error",
        "request_error",
    ]
    for outcome in ordered:
        if dist.get(outcome):
            print(f"  {outcome:18s} {dist[outcome]:4d}")


def _maybe_write_results(
    results: List[Dict[str, Any]],
    elapsed_s: float,
    corpus_size: int,
) -> None:
    if not RESULTS_JSON_PATH:
        return

    output_path = Path(RESULTS_JSON_PATH)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "model": OLLAMA_MODEL,
        "ollama_url": OLLAMA_URL,
        "num_runs": NUM_RUNS,
        "elapsed_seconds": elapsed_s,
        "corpus_size": corpus_size,
        "high_confidence_threshold": HIGH_CONFIDENCE_THRESHOLD,
        "results": results,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"\nResultados JSON: {output_path}")


def test_intent_accuracy_corpus():
    if not _check_ollama_alive():
        pytest.skip(f"Ollama no responde en {OLLAMA_URL}")

    corpus, corpus_path = _load_corpus()
    states, yaml_path = _load_states()
    audit = _audit_corpus(corpus, states)

    assert corpus, "Corpus CSV vacío"
    assert states, "YAML sin estados"
    assert not audit["missing_state_cases"], (
        "Hay estados del corpus que no existen en el YAML: "
        + "; ".join(_format_case(row) for row in audit["missing_state_cases"][:5])
    )
    assert not audit["states_without_transitions"], (
        "Hay filas apuntando a estados sin transitions: "
        + "; ".join(_format_case(row) for row in audit["states_without_transitions"][:5])
    )
    assert not audit["primary_schema_mismatches"], (
        "Hay casos marcados para KPI primario cuyo intent_correcto no existe en el YAML: "
        + "; ".join(_format_case(row) for row in audit["primary_schema_mismatches"][:5])
    )

    total_requests = len(corpus) * NUM_RUNS
    est_total_s = total_requests * EST_SEC_PER_REQUEST

    print(f"\n\nCorpus: {corpus_path}")
    print(f"YAML:   {yaml_path}")
    print(f"Modelo: {OLLAMA_MODEL} @ {OLLAMA_URL}")
    print(
        f"Estimación: {len(corpus)} frases × {NUM_RUNS} repeticiones = "
        f"{total_requests} requests"
    )
    print(
        f"A ~{EST_SEC_PER_REQUEST:.1f}s por request = ~{_fmt_secs(est_total_s)} estimados"
    )
    print("-- Auditoría del corpus --")
    print(f"  primary:        {audit['group_counts'].get('primary', 0)} frases")
    print(f"  taxonomy_gap:   {audit['group_counts'].get('taxonomy_gap', 0)} frases")
    print(f"  ambiguous:      {audit['group_counts'].get('ambiguous', 0)} frases")
    print(
        f"  KPI primario:   {sum(1 for row in corpus if row['include_primary_kpi'])} frases"
    )
    if audit["excluded_schema_mismatches"]:
        print(
            f"  Excluidas por desalineación corpus/YAML: "
            f"{len(audit['excluded_schema_mismatches'])} frases"
        )
    print("=" * 100)

    results: List[Dict[str, Any]] = []
    latencies: List[float] = []
    t0 = time.time()

    for i, row in enumerate(corpus, 1):
        frase = row["frase"]
        state_name = row["state"]
        expected_intent = row["intent_correcto"]
        dificultad = row["dificultad"]
        eval_group = row["eval_group"]
        include_primary_kpi = row["include_primary_kpi"]

        state_def = states.get(state_name)
        if state_def is None:
            print(f"[{i:3d}/{len(corpus)}] SKIP — estado '{state_name}' no existe en YAML")
            continue

        transitions = state_def.get("transitions", {}) or {}
        if not transitions:
            print(f"[{i:3d}/{len(corpus)}] SKIP — estado '{state_name}' sin transitions")
            continue

        prompt = _build_prompt(
            transcript=frase,
            current_state=state_name,
            transitions=transitions,
            state_objective=state_def.get("objetivo", "") or "",
            agent_last_message=state_def.get("script_base", "") or "",
            system_prompt_modifier=state_def.get("system_prompt_modifier", "") or "",
        )

        runs: List[Dict[str, Any]] = []
        for run_idx in range(1, NUM_RUNS + 1):
            try:
                parsed, latency_ms, raw = _ollama_classify(prompt)
                latencies.append(latency_ms)
                runs.append(
                    _build_run_record(
                        run_idx=run_idx,
                        expected_intent=expected_intent,
                        transitions=transitions,
                        parsed=parsed,
                        latency_ms=latency_ms,
                        raw_text=raw,
                    )
                )
            except requests.RequestException as e:
                runs.append(
                    _build_run_record(
                        run_idx=run_idx,
                        expected_intent=expected_intent,
                        transitions=transitions,
                        error=str(e),
                    )
                )

        intents = [r["intent"] for r in runs]
        raw_consistent = len({(r["intent"], r["outcome_type"]) for r in runs}) == 1
        outcome_consistent = len({r["outcome_type"] for r in runs}) == 1
        unique_non_null = {x for x in intents if x is not None}

        runs_str = ", ".join(
            f"run{r['run']}: {_format_run_label(r)}"
            for r in runs
        )
        flag = "✓ CONSISTENTE" if raw_consistent else "✗ INCONSISTENTE"
        print(
            f"[{i:3d}/{len(corpus)}] [{row['case_id']}|{eval_group}] "
            f"\"{_truncate(frase, 55)}\" → "
            f"[{runs_str}] {flag}"
        )

        results.append({
            "case_id": row["case_id"],
            "frase": frase,
            "state": state_name,
            "expected": expected_intent,
            "dificultad": dificultad,
            "notas": row["notas"],
            "eval_group": eval_group,
            "include_primary_kpi": include_primary_kpi,
            "allowed_intents": sorted(transitions.keys()),
            "runs": runs,
            "raw_consistent": raw_consistent,
            "outcome_consistent": outcome_consistent,
            "consistent": raw_consistent,
            "unique_intents": len(unique_non_null),
        })

    elapsed = time.time() - t0
    _report(results, latencies, elapsed)
    _maybe_write_results(results, elapsed, len(corpus))

    assert results, "Ningún caso fue evaluado"


def _report(
    results: List[Dict[str, Any]],
    latencies: List[float],
    elapsed_s: float,
) -> None:
    total_phrases = len(results)
    all_runs = [run for r in results for run in r["runs"]]
    completed_runs = [run for run in all_runs if run["outcome_type"] != "request_error"]
    primary_results = [result for result in results if result["include_primary_kpi"]]
    primary_runs = _completed_runs(primary_results)
    secondary_groups = sorted(
        {result["eval_group"] for result in results if not result["include_primary_kpi"]}
    )
    request_error_runs = [run for run in all_runs if run["outcome_type"] == "request_error"]

    print("\n" + "=" * 100)
    print("REPORTE DE ACCURACY + CONSISTENCIA")
    print("=" * 100)

    print(f"\nTiempo total:        {_fmt_secs(elapsed_s)}")
    print(f"Frases evaluadas:    {total_phrases}")
    print(f"Corridas por frase:  {NUM_RUNS}")
    print(f"Corridas completas:  {len(completed_runs)} / {total_phrases * NUM_RUNS}")
    if request_error_runs:
        print(f"Errores de red:      {len(request_error_runs)}")

    print("\n-- Segmentación del benchmark --")
    eval_group_counts = Counter(result["eval_group"] for result in results)
    for group_name in ("primary", "taxonomy_gap", "ambiguous"):
        if eval_group_counts.get(group_name):
            print(f"  {group_name:12s} {eval_group_counts[group_name]:4d} frases")

    print("\n-- KPI primario (solo casos alineados al YAML) --")
    print(f"  Frases incluidas:  {len(primary_results)}")
    print(f"  Corridas útiles:   {len(primary_runs)}")
    if primary_runs:
        correct_runs = sum(1 for run in primary_runs if run["correct"])
        unusable_runs = sum(1 for run in primary_runs if not run["usable_output"])
        high_conf_errors = sum(
            1
            for run in primary_runs
            if not run["correct"] and run["confidence"] >= HIGH_CONFIDENCE_THRESHOLD
        )
        print(
            f"  Accuracy primaria: {correct_runs / len(primary_runs) * 100:.2f}%  "
            f"({correct_runs}/{len(primary_runs)})"
        )
        print(
            f"  No utilizable:     {unusable_runs / len(primary_runs) * 100:.2f}%  "
            f"({unusable_runs}/{len(primary_runs)})"
        )
        print(
            f"  Error con conf≥{HIGH_CONFIDENCE_THRESHOLD:.2f}: "
            f"{high_conf_errors / len(primary_runs) * 100:.2f}%  "
            f"({high_conf_errors}/{len(primary_runs)})"
        )

    print("\n-- Consistencia primaria --")
    if primary_results:
        raw_consistent_phrases = [result for result in primary_results if result["raw_consistent"]]
        outcome_consistent_phrases = [
            result for result in primary_results if result["outcome_consistent"]
        ]
        print(
            f"  Misma salida en las {NUM_RUNS} corridas: "
            f"{len(raw_consistent_phrases)}/{len(primary_results)}  "
            f"({len(raw_consistent_phrases) / len(primary_results) * 100:.2f}%)"
        )
        print(
            f"  Mismo tipo de resultado: "
            f"{len(outcome_consistent_phrases)}/{len(primary_results)}  "
            f"({len(outcome_consistent_phrases) / len(primary_results) * 100:.2f}%)"
        )
        dist = defaultdict(int)
        for result in primary_results:
            dist[result["unique_intents"]] += 1
        print("  Distribución de intents únicos por frase:")
        for k in sorted(dist.keys()):
            print(f"    {k} intent(s) único(s): {dist[k]} frases")

    _print_outcome_distribution(primary_runs, "Distribución de outcomes primarios")
    _print_accuracy_by_difficulty(
        primary_results,
        "Accuracy primaria por dificultad (sobre todas las corridas)",
    )
    _print_accuracy_by_state(
        primary_results,
        "Accuracy primaria por estado (sobre todas las corridas)",
    )
    _print_consistency_by_state(
        primary_results,
        "Consistencia primaria por estado",
    )

    if secondary_groups:
        print("\n-- Grupos secundarios (fuera del KPI primario) --")
        for group_name in secondary_groups:
            group_results = [result for result in results if result["eval_group"] == group_name]
            group_runs = _completed_runs(group_results)
            print(f"  {group_name}: {len(group_results)} frases")
            if not group_runs:
                continue
            semantic_hits = sum(1 for run in group_runs if run["semantic_match"])
            usable_hits = sum(1 for run in group_runs if run["usable_output"])
            raw_consistent = sum(1 for result in group_results if result["raw_consistent"])
            print(
                f"    semantic match: {semantic_hits / len(group_runs) * 100:.2f}%  "
                f"({semantic_hits}/{len(group_runs)})"
            )
            print(
                f"    usable output:  {usable_hits / len(group_runs) * 100:.2f}%  "
                f"({usable_hits}/{len(group_runs)})"
            )
            print(
                f"    consistencia:   {raw_consistent / len(group_results) * 100:.2f}%  "
                f"({raw_consistent}/{len(group_results)})"
            )

    inconsistent_primary = [
        result for result in primary_results if not result["raw_consistent"]
    ]
    if inconsistent_primary:
        print("\n-- Top 10 frases primarias inconsistentes --")
        top = sorted(
            inconsistent_primary,
            key=lambda result: (-result["unique_intents"], result["state"], result["case_id"]),
        )[:10]
        for result in top:
            intents_per_run = ", ".join(
                f"run{run['run']}={_format_run_label(run)}"
                for run in result["runs"]
            )
            print(
                f"  [{result['case_id']}|{result['state']}] esperado={result['expected']}\n"
                f"    frase:   {result['frase']}\n"
                f"    runs:    {intents_per_run}"
            )

    problematic_primary = [
        result
        for result in primary_results
        if any(not run["usable_output"] for run in result["runs"] if run["outcome_type"] != "request_error")
    ]
    if problematic_primary:
        print("\n-- Top 10 frases primarias no utilizables/off-schema --")
        top = sorted(
            problematic_primary,
            key=lambda result: (
                -sum(
                    1
                    for run in result["runs"]
                    if run["outcome_type"] != "request_error" and not run["usable_output"]
                ),
                result["state"],
                result["case_id"],
            ),
        )[:10]
        for result in top:
            runs_summary = ", ".join(
                f"run{run['run']}={_format_run_label(run)}"
                for run in result["runs"]
            )
            print(
                f"  [{result['case_id']}|{result['state']}] esperado={result['expected']}\n"
                f"    intents válidos: {', '.join(result['allowed_intents'])}\n"
                f"    frase:          {result['frase']}\n"
                f"    runs:           {runs_summary}"
            )

    if latencies:
        print("\n-- Latencia por request --")
        print(f"  Promedio:  {statistics.mean(latencies):7.1f} ms")
        print(f"  Mediana:   {statistics.median(latencies):7.1f} ms")
        print(f"  Min / Max: {min(latencies):7.1f} / {max(latencies):7.1f} ms")

    if request_error_runs:
        print(f"\n-- Errores de red/Ollama: {len(request_error_runs)} corridas fallidas --")
