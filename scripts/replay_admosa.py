# -*- coding: utf-8 -*-
"""Replay de llamadas reales ADMOSA contra el clasificador lite (v1.5.0).

Reproduce los turnos de docs/admosa_turns_gt.csv en el estado real donde
ocurrieron y compara lo que el lite habría hecho vs lo que el sistema
(LLM/router de entonces) hizo. Cero cambios a código: consume el adapter real
en modo lite y el YAML real de producción (taller_v3).

Uso:
    python scripts/replay_admosa.py --list           # las 40 llamadas
    python scripts/replay_admosa.py --call 7         # una llamada, turno a turno
    python scripts/replay_admosa.py --call 5b1b13d3  # también por prefijo de call_id
    python scripts/replay_admosa.py --resumen        # estadística global
    python scripts/replay_admosa.py --dif            # solo discrepancias [DIF]
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import yaml  # noqa: E402

from intent_classifier_adapter import IntentClassifierAdapter  # noqa: E402

CSV_TURNS = ROOT / "docs" / "admosa_turns_gt.csv"
YAML_TALLER = ROOT / "data" / "test_admosa_taller_encuesta_v3.yaml"

# El console de Windows suele venir en cp1252; forzamos utf-8 para acentos.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def load_campaign():
    doc = yaml.safe_load(YAML_TALLER.read_text(encoding="utf-8"))
    flow = doc["flow"]
    field_lookup = {f["name"]: f for f in doc["extraction"]["fields"]}
    raw = (doc.get("flow_config") or {}).get("intent_threshold", 0.7)
    threshold = raw / 100 if raw > 1 else float(raw)
    return flow, field_lookup, threshold


def state_ctx(flow, field_lookup, state_name):
    """(transitions, extract_fields) del estado, como los construye GB."""
    st = flow.get(state_name)
    if not st or st.get("is_terminal"):
        return None
    transitions = st.get("transitions") or {}
    if not transitions:
        return None
    efi = None
    if st.get("extract_fields"):
        efi = []
        for fname in st["extract_fields"]:
            fc = field_lookup.get(fname)
            if fc:
                info = {"name": fc["name"], "description": fc.get("description", ""),
                        "type": fc["type"]}
                if fc.get("choices"):
                    info["choices"] = fc["choices"]
                efi.append(info)
    return transitions, efi


def load_calls():
    calls: dict[str, list[dict]] = {}
    with open(CSV_TURNS, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            calls.setdefault(row["call_id"], []).append(row)
    return calls


async def eval_turn(adapter, flow, field_lookup, threshold, row):
    """Evalúa un turno. Retorna (tag, detalle_lite, detalle_sistema)."""
    state = row["state"]
    text = row["user_text"].strip()
    sys_key = row["system_transition"].strip()
    sys_extr = row["system_extracted"].strip()

    ctx = state_ctx(flow, field_lookup, state)
    if ctx is None:
        return "skip", "estado terminal o fuera del YAML", sys_key or "-"
    transitions, efi = ctx

    if not text:
        return "vacío", "(buzón/silencio)", sys_key or "-"

    res = await adapter.classify_intent(
        transcript=text, current_state=state, transitions=transitions,
        extract_fields=efi)

    lite_ok = bool(res.transition and res.confidence >= threshold)
    lite_extr = next(iter(res.extracted.values())) if res.extracted else ""
    lite_det = (f"→{res.transition} {('[' + str(lite_extr) + ']') if lite_extr else ''}"
                f" c={res.confidence:.2f}" if lite_ok else f"abstiene c={res.confidence:.2f}")
    sys_target = transitions.get(sys_key) if sys_key else None
    sys_det = (f"→{sys_target or sys_key} {('[' + sys_extr + ']') if sys_extr else ''}"
               if sys_key else ("[" + sys_extr + "]" if sys_extr else "no actuó"))

    if lite_ok and sys_key:
        same_transition = (res.transition == sys_target)
        same_extraction = True
        if lite_extr and sys_extr:
            same_extraction = str(lite_extr).strip().lower() == sys_extr.lower()
        return ("OK" if same_transition and same_extraction else "DIF"), lite_det, sys_det
    if lite_ok and not sys_key:
        return "LITE+", lite_det, sys_det
    if not lite_ok and sys_key:
        return "LLM", lite_det, sys_det
    return "----", lite_det, sys_det


TAG_FMT = {"OK": "[OK]  ", "DIF": "[DIF] ", "LLM": "[LLM] ", "LITE+": "[LITE+]",
           "----": "[----]", "vacío": "[vacío]", "skip": "[skip] "}

# --- Juez humano: gt_label (cuando existe) adjudica lite y sistema ---
# Sinónimos usados en la revisión humana → intent canónico del lite.
_GT_SYN = {
    ("identidad", "acepta"): "confirma_identidad",
    ("identidad", "rechaza"): "no_es_persona",
    ("comentario", "ninguna sugerencia"): "no_tiene_comentarios",
    ("comentario", "rechaza"): "no_tiene_comentarios",
    ("sino", "no_conforme"): "no_conforme",
}


async def judge_with_gt(adapter, flow, field_lookup, threshold, row):
    """Adjudica un turno con gt_label. Retorna (lite_ok, sys_ok, detalle) o None."""
    gt = (row.get("gt_label") or "").strip()
    if not gt:
        return None
    ctx = state_ctx(flow, field_lookup, row["state"])
    if ctx is None:
        return None
    transitions, efi = ctx
    text = row["user_text"].strip()
    gt_canon = _GT_SYN.get((row["archetype"], gt.lower()), gt).lower()

    res = await adapter.classify_intent(
        transcript=text, current_state=row["state"], transitions=transitions,
        extract_fields=efi) if text else None
    lite_fired = bool(res and res.transition and res.confidence >= threshold)
    lite_intent = (res.intent or "").lower() if res else ""

    sys_answer = (row["system_extracted"].strip() or row["system_transition"].strip()).lower()

    if gt_canon in ("ambigua", "respuesta_ambigua", "buzon de voz"):
        # Correcto = no disparar una respuesta de contenido. También cuenta:
        # rutear explícitamente a la transición respuesta_ambigua (contra-
        # pregunta determinista) o, para buzón, colgar (no_es_persona).
        ambigua_target = transitions.get("respuesta_ambigua")
        lite_ok = (
            (not lite_fired)
            or (res is not None and ambigua_target and res.transition == ambigua_target)
            or (gt_canon == "buzon de voz" and lite_intent == "no_es_persona")
        )
        sys_ok = sys_answer in ("", "respuesta_ambigua", "no_es_persona")
    else:
        lite_ok = lite_fired and lite_intent == gt_canon
        sys_ok = bool(sys_answer) and sys_answer == gt_canon
    return lite_ok, sys_ok, (row["state"], text[:40], gt, lite_intent or "(abstiene)", sys_answer or "(nada)")


async def replay_call(adapter, flow, field_lookup, threshold, call_id, rows):
    print(f"\n=== Llamada {call_id} ({len(rows)} turnos) ===")
    counts = Counter()
    for i, row in enumerate(rows, 1):
        tag, lite_det, sys_det = await eval_turn(adapter, flow, field_lookup, threshold, row)
        counts[tag] += 1
        text = row["user_text"].strip()[:52] or "(sin texto)"
        print(f"  {i:2d}. {TAG_FMT[tag]} {row['state']:28s} \"{text}\"")
        if tag not in ("vacío", "skip"):
            print(f"      lite: {lite_det:55s} sistema: {sys_det}")
    print(f"  --- {dict(counts)}")
    return counts


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--list", action="store_true", help="listar llamadas")
    ap.add_argument("--call", help="replay de una llamada (índice 1-N o prefijo de call_id)")
    ap.add_argument("--resumen", action="store_true", help="estadística global")
    ap.add_argument("--dif", action="store_true", help="solo discrepancias [DIF] de todo el dataset")
    args = ap.parse_args()

    calls = load_calls()
    ids = list(calls)

    if args.list or not any([args.call, args.resumen, args.dif]):
        print(f"{len(ids)} llamadas en {CSV_TURNS.name}:")
        for i, cid in enumerate(ids, 1):
            print(f"  {i:2d}. {cid}  ({len(calls[cid])} turnos)")
        if not args.list:
            print("\nUsa --call N, --resumen o --dif.")
        return

    flow, field_lookup, threshold = load_campaign()
    adapter = IntentClassifierAdapter(intent_backend="lite")

    if args.call:
        if args.call.isdigit():
            cid = ids[int(args.call) - 1]
        else:
            matches = [c for c in ids if c.startswith(args.call)]
            if len(matches) != 1:
                print(f"prefijo ambiguo o sin match: {matches}")
                return
            cid = matches[0]
        await replay_call(adapter, flow, field_lookup, threshold, cid, calls[cid])
        return

    total = Counter()
    difs = []
    for cid, rows in calls.items():
        for row in rows:
            tag, lite_det, sys_det = await eval_turn(adapter, flow, field_lookup, threshold, row)
            total[tag] += 1
            if tag == "DIF":
                difs.append((cid[:8], row["state"], row["user_text"].strip()[:45],
                             lite_det, sys_det))

    if args.dif:
        print(f"{len(difs)} discrepancias [DIF] en {sum(total.values())} turnos:\n")
        for cid, state, text, lite_det, sys_det in difs:
            print(f"  {cid} {state:26s} \"{text}\"")
            print(f"           lite: {lite_det:52s} sistema: {sys_det}")
        return

    n = sum(total.values())
    actuados = total["OK"] + total["DIF"] + total["LLM"]
    print(f"Turnos: {n}  (llamadas: {len(calls)})")
    for tag in ("OK", "DIF", "LLM", "LITE+", "----", "vacío", "skip"):
        print(f"  {TAG_FMT[tag]} {total[tag]:4d}  ({total[tag]/n:5.1%})")
    if actuados:
        print(f"\nDonde el sistema actuó ({actuados} turnos):")
        print(f"  lite coincide       : {total['OK']:4d}  ({total['OK']/actuados:5.1%})")
        print(f"  lite difiere        : {total['DIF']:4d}  ({total['DIF']/actuados:5.1%})")
        print(f"  lite delega al LLM  : {total['LLM']:4d}  ({total['LLM']/actuados:5.1%})")

    # Juez humano: turnos con gt_label (los casos difíciles revisados a mano).
    lite_ok = sys_ok = n_gt = 0
    lite_err = []
    for cid, rows in calls.items():
        for row in rows:
            verdict = await judge_with_gt(adapter, flow, field_lookup, threshold, row)
            if verdict is None:
                continue
            n_gt += 1
            l_ok, s_ok, det = verdict
            lite_ok += l_ok
            sys_ok += s_ok
            if not l_ok:
                lite_err.append(det)
    if n_gt:
        print(f"\nJuez humano — {n_gt} turnos difíciles con gt_label:")
        print(f"  lite acierta    : {lite_ok:3d}/{n_gt}  ({lite_ok/n_gt:5.1%})")
        print(f"  sistema acierta : {sys_ok:3d}/{n_gt}  ({sys_ok/n_gt:5.1%})")
        if lite_err:
            print("  errores del lite según el humano:")
            for state, text, gt, lite_i, sys_a in lite_err:
                print(f"    [{state[:22]:22s}] \"{text}\" gt={gt} lite={lite_i} sistema={sys_a}")


if __name__ == "__main__":
    asyncio.run(main())
