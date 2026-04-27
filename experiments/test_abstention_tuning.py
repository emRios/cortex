#!/usr/bin/env python3
"""
Experimento 4: Tuning de abstention + diagnóstico de promesa_pago
Sobre el modelo HÍBRIDO (TF-IDF + BGE-M3 + LogReg).

Refactorizado: usa src.intent_router para embedder, features y abstention.

Ejecutar desde la raíz del repo:
    python3 experiments/test_abstention_tuning.py
"""
from __future__ import annotations

import json
import sys
import time
import warnings
from itertools import product as iterproduct
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    f1_score,
)
from sklearn.model_selection import train_test_split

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

# Grilla con zona fina alrededor de 0.50-0.55
THRESHOLDS = [0.40, 0.45, 0.47, 0.50, 0.52, 0.55, 0.60, 0.65]
MARGINS = [0.05, 0.08, 0.10, 0.12, 0.15, 0.20]

# Threshold/margin de referencia "actual" para comparar contra recomendación.
CURRENT_THRESHOLD = 0.60
CURRENT_MARGIN = 0.20


# ===== MAIN =====
def main():
    print("=" * 80)
    print("EXPERIMENTO 4: TUNING ABSTENTION + DIAGNÓSTICO promesa_pago")
    print("=" * 80)

    # --- Cargar datos ---
    df = pd.read_csv(CSV_PATH)
    print(f"\nDataset: {len(df)} ejemplos, {df['intent'].nunique()} intents")

    X_text = df["text"].reset_index(drop=True)
    y = df["intent"].reset_index(drop=True)

    X_train_text, X_test_text, y_train, y_test = train_test_split(
        X_text, y, test_size=TEST_SIZE, stratify=y, random_state=RANDOM_STATE,
    )
    print(f"Train: {len(X_train_text)}   Test: {len(X_test_text)}")

    # --- Construir features híbridas ---
    print("\nConstruyendo features híbridas...")
    tfidf = build_tfidf()
    X_tfidf_tr = tfidf.fit_transform(X_train_text)
    X_tfidf_te = tfidf.transform(X_test_text)

    print("Cargando BGE-M3 ONNX...")
    tokenizer, session = load_onnx()

    print("Embeddings train...")
    emb_tr = embed_batch(X_train_text.tolist(), tokenizer, session)
    print("Embeddings test...")
    emb_te = embed_batch(X_test_text.tolist(), tokenizer, session)

    X_hybrid_tr = build_hybrid_features(X_tfidf_tr, emb_tr)
    X_hybrid_te = build_hybrid_features(X_tfidf_te, emb_te)
    print(f"Híbrido: train={X_hybrid_tr.shape}  test={X_hybrid_te.shape}")

    # --- Entrenar modelo ---
    print("\nEntrenando LogReg...")
    clf = LogisticRegression(**CLF_KWARGS)
    clf.fit(X_hybrid_tr, y_train)

    # Probabilidades del test set (una sola vez)
    probs = clf.predict_proba(X_hybrid_te)
    preds_raw = clf.predict(X_hybrid_te)
    classes = clf.classes_
    acc_raw = accuracy_score(y_test, preds_raw)
    print(f"Accuracy sin abstention: {acc_raw:.4f}")

    # ================================================================
    # PARTE 1: GRILLA DE ABSTENTION
    # ================================================================
    print("\n" + "=" * 80)
    print("PARTE 1: GRILLA DE ABSTENTION")
    print(f"Combinaciones: {len(THRESHOLDS)} x {len(MARGINS)} = {len(THRESHOLDS) * len(MARGINS)}")
    print("=" * 80)

    results = []
    for thr, mrg in iterproduct(THRESHOLDS, MARGINS):
        y_abs, max_p, mrg_vals, abstained, _, _ = apply_abstention(
            probs, preds_raw, thr, mrg,
        )

        abs_rate = abstained.mean()
        acc_abs = accuracy_score(y_test, y_abs)

        # Per-class metrics
        labels_present = sorted(set(y_test) | set(y_abs))
        macro_f1 = f1_score(y_test, y_abs, average="macro", labels=labels_present, zero_division=0)
        weighted_f1 = f1_score(y_test, y_abs, average="weighted", labels=labels_present, zero_division=0)

        # promesa_pago recall
        mask_pp = y_test.values == TARGET_CLASS
        if mask_pp.sum() > 0:
            pp_correct = ((y_abs[mask_pp] == TARGET_CLASS)).sum()
            pp_to_unknown = ((y_abs[mask_pp] == ABSTAIN_LABEL)).sum()
            pp_to_other = mask_pp.sum() - pp_correct - pp_to_unknown
            pp_recall = pp_correct / mask_pp.sum()
        else:
            pp_correct = pp_to_unknown = pp_to_other = 0
            pp_recall = 0.0

        # unknown precision (cuando dice unknown, ¿realmente es unknown?)
        mask_pred_unk = y_abs == ABSTAIN_LABEL
        if mask_pred_unk.sum() > 0:
            unk_prec = (y_test.values[mask_pred_unk] == ABSTAIN_LABEL).sum() / mask_pred_unk.sum()
        else:
            unk_prec = 0.0

        # Confusiones peligrosas (intent A → intent B, excluyendo →unknown)
        dangerous = 0
        for i in range(len(y_test)):
            if y_test.values[i] != ABSTAIN_LABEL and y_abs[i] != ABSTAIN_LABEL and y_test.values[i] != y_abs[i]:
                dangerous += 1

        results.append({
            "threshold": thr,
            "margin": mrg,
            "accuracy": acc_abs,
            "abstain_rate": abs_rate,
            "macro_f1": macro_f1,
            "weighted_f1": weighted_f1,
            "pp_recall": pp_recall,
            "pp_correct": int(pp_correct),
            "pp_to_unknown": int(pp_to_unknown),
            "pp_to_other": int(pp_to_other),
            "unk_precision": unk_prec,
            "dangerous_errors": dangerous,
        })

    # --- Tabla ordenada por macro_f1 ---
    results.sort(key=lambda r: r["macro_f1"], reverse=True)

    print(f"\n{'thr':>5s} {'mrg':>5s} │ {'acc':>6s} {'abs%':>6s} {'macF1':>6s} {'wF1':>6s} │"
          f" {'pp_rec':>6s} {'pp✓':>3s} {'pp→?':>4s} {'pp→X':>4s} │"
          f" {'unk_P':>6s} {'dang':>4s}")
    print("─" * 85)

    for r in results:
        print(
            f"{r['threshold']:5.2f} {r['margin']:5.2f} │ "
            f"{r['accuracy']:6.3f} {r['abstain_rate']:6.3f} {r['macro_f1']:6.3f} {r['weighted_f1']:6.3f} │ "
            f"{r['pp_recall']:6.3f} {r['pp_correct']:3d} {r['pp_to_unknown']:4d} {r['pp_to_other']:4d} │ "
            f"{r['unk_precision']:6.3f} {r['dangerous_errors']:4d}"
        )

    # Top 5
    print("\n--- TOP 5 por macro F1 ---")
    for i, r in enumerate(results[:5]):
        print(
            f"  #{i+1}: thr={r['threshold']:.2f} mrg={r['margin']:.2f}  "
            f"acc={r['accuracy']:.3f}  abs={r['abstain_rate']:.1%}  "
            f"macF1={r['macro_f1']:.3f}  pp_recall={r['pp_recall']:.3f}  "
            f"dangerous={r['dangerous_errors']}"
        )

    # ================================================================
    # PARTE 2: DIAGNÓSTICO FINO DE promesa_pago
    # ================================================================
    print("\n" + "=" * 80)
    print(f"PARTE 2: DIAGNÓSTICO DE '{TARGET_CLASS}'")
    print("=" * 80)

    mask_pp = y_test.values == TARGET_CLASS
    pp_indices = np.where(mask_pp)[0]

    print(f"\nEjemplos de {TARGET_CLASS} en test: {len(pp_indices)}")
    print(f"Predicción raw (sin abstention):")

    pp_raw_correct = (preds_raw[pp_indices] == TARGET_CLASS).sum()
    pp_raw_wrong = len(pp_indices) - pp_raw_correct
    print(f"  Correctos: {pp_raw_correct}/{len(pp_indices)}")
    print(f"  Errores:   {pp_raw_wrong}/{len(pp_indices)}")
    if pp_raw_wrong > 0:
        wrong_preds = preds_raw[pp_indices][preds_raw[pp_indices] != TARGET_CLASS]
        from collections import Counter
        print(f"  Confusiones: {dict(Counter(wrong_preds))}")

    print(f"\nDetalle por ejemplo (sin abstention):")
    print(f"{'#':>3s} {'texto':40s} {'pred_raw':20s} {'p_top1':>6s} {'class2':15s} {'p_top2':>6s} {'margin':>7s} {'ok':>3s}")
    print("─" * 105)

    pp_details = []
    for idx in pp_indices:
        text = X_test_text.iloc[idx]
        pred = preds_raw[idx]
        p = probs[idx]

        sorted_idx = np.argsort(p)[::-1]
        top1_cls = classes[sorted_idx[0]]
        top1_p = p[sorted_idx[0]]
        top2_cls = classes[sorted_idx[1]]
        top2_p = p[sorted_idx[1]]
        margin_val = top1_p - top2_p

        ok = "✓" if pred == TARGET_CLASS else "✗"
        print(f"{idx:3d} {text:40s} {pred:20s} {top1_p:6.3f} {top2_cls:15s} {top2_p:6.3f} {margin_val:7.3f} {ok:>3s}")

        pp_details.append({
            "idx": int(idx),
            "text": text,
            "pred_raw": pred,
            "top1_cls": top1_cls,
            "top1_p": float(top1_p),
            "top2_cls": top2_cls,
            "top2_p": float(top2_p),
            "margin": float(margin_val),
            "correct": pred == TARGET_CLASS,
        })

    # --- Éxitos frágiles ---
    fragile = [d for d in pp_details if d["correct"] and d["margin"] < 0.15]
    if fragile:
        print(f"\n⚠ ÉXITOS FRÁGILES (correcto pero margin < 0.15):")
        for d in fragile:
            print(f"  '{d['text']}' → margin={d['margin']:.3f} (top2={d['top2_cls']})")
    else:
        print(f"\n✅ No hay éxitos frágiles (todos los correctos tienen margin >= 0.15)")

    # --- Análisis de causa de abstención ---
    print(f"\n--- Efecto de abstention sobre {TARGET_CLASS} ---")
    for thr in [0.45, 0.50, 0.55, 0.60]:
        for mrg in [0.08, 0.10, 0.15, 0.20]:
            survived = 0
            killed_by_thr = 0
            killed_by_mrg = 0
            killed_by_both = 0
            for d in pp_details:
                if not d["correct"]:
                    continue
                fail_thr = d["top1_p"] < thr
                fail_mrg = d["margin"] < mrg
                if fail_thr and fail_mrg:
                    killed_by_both += 1
                elif fail_thr:
                    killed_by_thr += 1
                elif fail_mrg:
                    killed_by_mrg += 1
                else:
                    survived += 1

            total_correct = sum(1 for d in pp_details if d["correct"])
            if total_correct > 0:
                print(
                    f"  thr={thr:.2f} mrg={mrg:.2f}  "
                    f"sobreviven={survived}/{total_correct}  "
                    f"muere_thr={killed_by_thr}  muere_mrg={killed_by_mrg}  muere_ambos={killed_by_both}"
                )

    # ================================================================
    # PARTE 3: CASOS FRONTERA GLOBALES
    # ================================================================
    print("\n" + "=" * 80)
    print("PARTE 3: CASOS FRONTERA (todos los intents)")
    print("=" * 80)

    # Casos donde pred_raw es correcto pero con margin bajo
    print("\n--- Top 10 clasificaciones correctas más frágiles ---")
    all_details = []
    for i in range(len(y_test)):
        text = X_test_text.iloc[i]
        true_label = y_test.values[i]
        pred = preds_raw[i]
        p = probs[i]
        sorted_idx = np.argsort(p)[::-1]
        top1_p = p[sorted_idx[0]]
        top2_cls = classes[sorted_idx[1]]
        top2_p = p[sorted_idx[1]]
        margin_val = top1_p - top2_p

        all_details.append({
            "idx": i,
            "text": text,
            "true": true_label,
            "pred": pred,
            "correct": pred == true_label,
            "top1_p": float(top1_p),
            "top2_cls": top2_cls,
            "top2_p": float(top2_p),
            "margin": float(margin_val),
        })

    fragile_all = sorted(
        [d for d in all_details if d["correct"]],
        key=lambda d: d["margin"]
    )[:10]

    print(f"{'texto':40s} {'true':20s} {'p1':>5s} {'class2':15s} {'p2':>5s} {'mrg':>6s}")
    print("─" * 95)
    for d in fragile_all:
        print(f"{d['text']:40s} {d['true']:20s} {d['top1_p']:5.3f} {d['top2_cls']:15s} {d['top2_p']:5.3f} {d['margin']:6.3f}")

    # Casos incorrectos sin abstention
    wrong = [d for d in all_details if not d["correct"]]
    if wrong:
        print(f"\n--- Errores sin abstention ({len(wrong)} casos) ---")
        print(f"{'texto':40s} {'true':15s} {'pred':15s} {'p1':>5s} {'mrg':>6s}")
        print("─" * 85)
        for d in sorted(wrong, key=lambda d: d["margin"]):
            print(f"{d['text']:40s} {d['true']:15s} {d['pred']:15s} {d['top1_p']:5.3f} {d['margin']:6.3f}")

    # ================================================================
    # PARTE 4: RECOMENDACIÓN
    # ================================================================
    print("\n" + "=" * 80)
    print("PARTE 4: RECOMENDACIÓN")
    print("=" * 80)

    # Buscar mejor config: maximizar macro_f1, con abstention < 40% y dangerous_errors <= 3
    candidates = [
        r for r in results
        if r["abstain_rate"] <= 0.40 and r["dangerous_errors"] <= 3
    ]

    if candidates:
        best = max(candidates, key=lambda r: r["macro_f1"])
        print(f"\nMejor configuración (abs <= 40%, errores peligrosos <= 3):")
        print(f"  threshold = {best['threshold']}")
        print(f"  margin    = {best['margin']}")
        print(f"  accuracy  = {best['accuracy']:.3f}")
        print(f"  abstain   = {best['abstain_rate']:.1%}")
        print(f"  macro F1  = {best['macro_f1']:.3f}")
        print(f"  pp_recall = {best['pp_recall']:.3f}")
        print(f"  dangerous = {best['dangerous_errors']}")
    else:
        print("\nNo hay configuración que cumpla abs <= 40% con <= 3 errores peligrosos.")
        best = results[0]
        print(f"Mejor macro F1 general: thr={best['threshold']} mrg={best['margin']}")

    # Comparar con actual
    current = next(r for r in results if r["threshold"] == CURRENT_THRESHOLD and r["margin"] == CURRENT_MARGIN)
    print(f"\n--- Comparación: actual vs recomendada ---")
    print(f"{'':20s} {'Actual':>10s} {'Recomendada':>12s} {'Δ':>10s}")
    print("─" * 55)
    for key, label in [
        ("accuracy", "Accuracy"),
        ("abstain_rate", "Abstention"),
        ("macro_f1", "Macro F1"),
        ("pp_recall", "PP recall"),
        ("dangerous_errors", "Errores pelig."),
    ]:
        v1 = current[key]
        v2 = best[key]
        delta = v2 - v1
        if isinstance(v1, int):
            print(f"{label:20s} {v1:10d} {v2:12d} {delta:+10d}")
        else:
            print(f"{label:20s} {v1:10.3f} {v2:12.3f} {delta:+10.3f}")

    # --- Guardar JSON ---
    output = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "acc_raw": float(acc_raw),
        "grid_results": results,
        "recommended": {
            "threshold": best["threshold"],
            "margin": best["margin"],
        },
        "current": {
            "threshold": CURRENT_THRESHOLD,
            "margin": CURRENT_MARGIN,
        },
        "promesa_pago_details": pp_details,
    }

    json_path = Path(__file__).parent / "results_abstention_tuning.json"
    with open(json_path, "w") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print(f"\n✅ Resultados guardados en {json_path}")

    print("\n" + "=" * 80)
    print("✅ EXPERIMENTO 4 COMPLETADO")
    print("=" * 80)


if __name__ == "__main__":
    main()
