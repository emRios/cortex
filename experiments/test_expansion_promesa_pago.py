#!/usr/bin/env python3
"""
Experimento 5: Expansión dirigida de promesa_pago + reentrenamiento.
Pipeline HÍBRIDO (TF-IDF + BGE-M3 + LogReg) — misma config.

Compara dos escenarios:
  A: threshold actual (0.60/0.20)
  B: threshold nuevo  (0.40/0.20) — recomendado por experimento 4

Refactorizado: usa src.intent_router para embedder, features y abstention.

Ejecutar desde la raíz del repo:
    python3 experiments/test_expansion_promesa_pago.py
"""
from __future__ import annotations

import json
import sys
import time
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, f1_score
from sklearn.model_selection import StratifiedKFold, train_test_split

from src.intent_router import (
    ABSTAIN_LABEL,
    CLF_KWARGS,
    CSV_PATH,
    RANDOM_STATE,
    TEST_SIZE,
    apply_abstention,
    build_hybrid_features,
    build_tfidf,
    embed_batch,
    load_onnx,
)

warnings.filterwarnings("ignore")

# ===== CONFIG EXPERIMENTO =====
TARGET_CLASS = "promesa_pago"

# Thresholds: actual vs recomendado
OLD_THR, OLD_MRG = 0.60, 0.20
NEW_THR, NEW_MRG = 0.40, 0.20


# ===== PIPELINE COMPLETO =====
def train_and_evaluate(df, tokenizer, session, label, thr, mrg):
    """Entrena híbrido y evalúa. Retorna dict de métricas."""
    X_text = df["text"].reset_index(drop=True)
    y = df["intent"].reset_index(drop=True)

    X_tr_t, X_te_t, y_tr, y_te = train_test_split(
        X_text, y, test_size=TEST_SIZE, stratify=y, random_state=RANDOM_STATE,
    )

    # TF-IDF
    tfidf = build_tfidf()
    X_tfidf_tr = tfidf.fit_transform(X_tr_t)
    X_tfidf_te = tfidf.transform(X_te_t)

    # Embeddings
    emb_tr = embed_batch(X_tr_t.tolist(), tokenizer, session)
    emb_te = embed_batch(X_te_t.tolist(), tokenizer, session)

    # Híbrido
    X_h_tr = build_hybrid_features(X_tfidf_tr, emb_tr)
    X_h_te = build_hybrid_features(X_tfidf_te, emb_te)

    # Entrenar
    clf = LogisticRegression(**CLF_KWARGS)
    clf.fit(X_h_tr, y_tr)

    # Raw
    probs = clf.predict_proba(X_h_te)
    preds_raw = clf.predict(X_h_te)
    acc_raw = accuracy_score(y_te, preds_raw)

    # Con abstention
    y_abs, max_p, margins, abstained, _, _ = apply_abstention(
        probs, preds_raw, thr, mrg,
    )
    acc_abs = accuracy_score(y_te, y_abs)
    abs_rate = abstained.mean()

    labels = sorted(set(y_te) | set(y_abs))
    macro_f1 = f1_score(y_te, y_abs, average="macro", labels=labels, zero_division=0)

    # promesa_pago
    mask_pp = y_te.values == TARGET_CLASS
    pp_total = mask_pp.sum()
    pp_correct = (y_abs[mask_pp] == TARGET_CLASS).sum() if pp_total > 0 else 0
    pp_to_unk = (y_abs[mask_pp] == ABSTAIN_LABEL).sum() if pp_total > 0 else 0
    pp_to_other = pp_total - pp_correct - pp_to_unk
    pp_recall = pp_correct / pp_total if pp_total > 0 else 0

    # Errores peligrosos
    dangerous = sum(
        1 for i in range(len(y_te))
        if y_te.values[i] != ABSTAIN_LABEL and y_abs[i] != ABSTAIN_LABEL and y_te.values[i] != y_abs[i]
    )

    # Mean top proba
    mean_top_p = float(max_p.mean())

    # CV manual para híbrido (refit tfidf por fold; embeddings completos 1x)
    emb_all = embed_batch(X_text.tolist(), tokenizer, session)
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)
    cv_accs = []
    for tr_idx, te_idx in skf.split(X_text, y):
        tf_fold = build_tfidf()
        X_tr_f = build_hybrid_features(tf_fold.fit_transform(X_text.iloc[tr_idx]), emb_all[tr_idx])
        X_te_f = build_hybrid_features(tf_fold.transform(X_text.iloc[te_idx]), emb_all[te_idx])
        c = LogisticRegression(**CLF_KWARGS)
        c.fit(X_tr_f, y.iloc[tr_idx])
        cv_accs.append(c.score(X_te_f, y.iloc[te_idx]))
    cv_mean = np.mean(cv_accs)
    cv_std = np.std(cv_accs)

    # Classification report
    report = classification_report(y_te, y_abs, zero_division=0)

    # Detalle promesa_pago
    classes = clf.classes_
    pp_details = []
    pp_indices = np.where(mask_pp)[0]
    for idx in pp_indices:
        p = probs[idx]
        si = np.argsort(p)[::-1]
        pp_details.append({
            "text": X_te_t.iloc[idx],
            "pred_raw": preds_raw[idx],
            "pred_abs": y_abs[idx],
            "top1": classes[si[0]], "p1": float(p[si[0]]),
            "top2": classes[si[1]], "p2": float(p[si[1]]),
            "margin": float(p[si[0]] - p[si[1]]),
        })

    return {
        "label": label,
        "n_examples": len(df),
        "n_test": len(y_te),
        "acc_raw": acc_raw,
        "acc_abs": acc_abs,
        "abs_rate": abs_rate,
        "macro_f1": macro_f1,
        "pp_total": pp_total,
        "pp_correct": int(pp_correct),
        "pp_to_unk": int(pp_to_unk),
        "pp_to_other": int(pp_to_other),
        "pp_recall": pp_recall,
        "dangerous": dangerous,
        "mean_top_p": mean_top_p,
        "cv_mean": cv_mean,
        "cv_std": cv_std,
        "report": report,
        "pp_details": pp_details,
        "threshold": thr,
        "margin": mrg,
    }


# ===== MAIN =====
def main():
    print("=" * 80)
    print("EXPERIMENTO 5: EVALUACIÓN DATASET EXPANDIDO")
    print("=" * 80)

    # --- Cargar datos (ya integrado) ---
    df = pd.read_csv(CSV_PATH)

    print(f"\nDataset: {len(df)} ejemplos")
    print(f"\nDistribución:")
    print(df["intent"].value_counts().to_string())

    # --- Cargar modelo ONNX ---
    print("\nCargando BGE-M3 ONNX...")
    tokenizer, session = load_onnx()

    # ================================================================
    # ESCENARIO A: threshold ACTUAL (0.60/0.20)
    # ================================================================
    print("\n" + "=" * 80)
    print("ESCENARIO A: threshold actual (0.60/0.20)")
    print("=" * 80)
    res_a = train_and_evaluate(df, tokenizer, session, "thr_0.60", OLD_THR, OLD_MRG)
    print(res_a["report"])

    # ================================================================
    # ESCENARIO B: threshold NUEVO (0.40/0.20)
    # ================================================================
    print("=" * 80)
    print("ESCENARIO B: threshold nuevo (0.40/0.20)")
    print("=" * 80)
    res_b = train_and_evaluate(df, tokenizer, session, "thr_0.40", NEW_THR, NEW_MRG)
    print(res_b["report"])

    # ================================================================
    # TABLA COMPARATIVA
    # ================================================================
    print("\n" + "=" * 90)
    print("TABLA COMPARATIVA")
    print("=" * 90)

    scenarios = [res_a, res_b]
    labels = ["A:thr=0.60", "B:thr=0.40"]

    header = f"{'Métrica':25s}"
    for lb in labels:
        header += f" {lb:>14s}"
    header += f" {'Δ(B-A)':>12s}"
    print(header)
    print("─" * len(header))

    def row(name, key, fmt=".3f"):
        vals = [s[key] for s in scenarios]
        delta = vals[1] - vals[0]
        line = f"{name:25s}"
        for v in vals:
            if isinstance(v, int):
                line += f" {v:>14d}"
            else:
                line += f" {v:>14{fmt}}"
        if isinstance(delta, int):
            line += f" {delta:>+12d}"
        else:
            line += f" {delta:>+12{fmt}}"
        print(line)

    row("Accuracy (raw)", "acc_raw")
    row("Accuracy (abstention)", "acc_abs")
    row("Abstention rate", "abs_rate")
    row("Macro F1", "macro_f1")
    row("PP recall", "pp_recall")
    row("PP correct", "pp_correct", "d")
    row("PP → unknown", "pp_to_unk", "d")
    row("PP → other", "pp_to_other", "d")
    row("Dangerous errors", "dangerous", "d")
    row("Mean top proba", "mean_top_p")
    row("CV mean", "cv_mean")
    row("CV std", "cv_std")
    row("N examples", "n_examples", "d")

    # ================================================================
    # DETALLE PROMESA_PAGO EN CADA ESCENARIO
    # ================================================================
    for s, lb in zip(scenarios, labels):
        print(f"\n--- Detalle promesa_pago: {lb} ---")
        print(f"{'texto':40s} {'pred':20s} {'p1':>5s} {'top2':15s} {'p2':>5s} {'mrg':>6s}")
        print("─" * 95)
        for d in s["pp_details"]:
            print(f"{d['text']:40s} {d['pred_abs']:20s} {d['p1']:5.3f} {d['top2']:15s} {d['p2']:5.3f} {d['margin']:6.3f}")

    # ================================================================
    # ANÁLISIS FINAL
    # ================================================================
    print("\n" + "=" * 80)
    print("ANÁLISIS")
    print("=" * 80)

    # Efecto del threshold
    mejora_thr = res_b["pp_recall"] - res_a["pp_recall"]
    print(f"\n1. Efecto del threshold sobre promesa_pago:")
    print(f"   pp_recall: {res_a['pp_recall']:.3f} → {res_b['pp_recall']:.3f}  (Δ={mejora_thr:+.3f})")

    # Errores peligrosos
    print(f"\n2. Errores peligrosos (confusión entre intents, no →unknown):")
    for s, lb in zip(scenarios, labels):
        print(f"   {lb}: {s['dangerous']}")

    # Confianza
    print(f"\n3. Confianza del modelo (mean top probability):")
    for s, lb in zip(scenarios, labels):
        print(f"   {lb}: {s['mean_top_p']:.3f}")

    # Guardar JSON
    output = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scenarios": {lb: {k: v for k, v in s.items() if k != "report"}
                      for s, lb in zip(scenarios, labels)},
    }
    json_path = Path(__file__).parent / "results_expansion_pp.json"
    with open(json_path, "w") as f:
        json.dump(output, f, indent=2, ensure_ascii=False, default=str)
    print(f"\n✅ Resultados guardados en {json_path}")

    print("\n" + "=" * 80)
    print("✅ EXPERIMENTO 5 COMPLETADO")
    print("=" * 80)


if __name__ == "__main__":
    main()
