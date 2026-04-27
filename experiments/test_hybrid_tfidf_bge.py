#!/usr/bin/env python3
"""
Experimento 3 (controlado): TF-IDF + BGE-M3 embeddings (HÍBRIDO)

Compara 3 feature spaces con el mismo clasificador:
  TF-IDF:   (N, A)      word+char ngrams
  BGE-M3:   (N, 1024)   embeddings densos normalizados
  HÍBRIDO:  hstack([TF-IDF, csr(embeddings)])  -> (N, A + 1024)

Threshold/margin de este experimento: 0.60 / 0.20 (históricos, NO el default
de config.py que es 0.40/0.20).

Refactorizado: usa src.intent_router para embedder, features y abstention.
Único helper local: Embedder con fallback simulado para correr sin ONNX.

Ejecutar desde la raíz del repo:
    python3 experiments/test_hybrid_tfidf_bge.py
"""
from __future__ import annotations

import sys
import time
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline

from src.intent_router import (
    CLF_KWARGS,
    CSV_PATH,
    EMBEDDING_DIM,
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
# Threshold/margin históricos de ESTE experimento (NO el default de config.py).
THRESHOLD = 0.60
MARGIN = 0.20


# ===== EMBEDDER LOCAL (con fallback simulado) =====
def embed_simulated(texts, dim=EMBEDDING_DIM, seed=RANDOM_STATE):
    """Fallback determinista SOLO para validar el pipeline. NO es representativo."""
    vecs = np.zeros((len(texts), dim), dtype=np.float32)
    for i, t in enumerate(texts):
        h = abs(hash(t)) % (2**31)
        v = np.random.default_rng(h).normal(0, 1, dim).astype(np.float32)
        vecs[i] = v / (np.linalg.norm(v) + 1e-9)
    return vecs


class Embedder:
    def __init__(self):
        self.tokenizer = None
        self.session = None
        self.simulated = False
        try:
            self.tokenizer, self.session = load_onnx()
        except Exception as e:
            print(f"!! No se pudo cargar BGE-M3 ONNX ({e}). Usando embeddings SIMULADOS.")
            print("   Los resultados de BGE-M3 e HÍBRIDO NO son representativos.")
            self.simulated = True

    def __call__(self, texts):
        if self.simulated:
            return embed_simulated(list(texts))
        return embed_batch(list(texts), self.tokenizer, self.session)


# ===== EVALUACIÓN POR MODELO =====
def evaluate_model(name, X_train, X_test, y_train, y_test):
    print("\n" + "=" * 70)
    print(f"MODELO: {name}")
    print("=" * 70)

    clf = LogisticRegression(**CLF_KWARGS)
    t0 = time.time()
    clf.fit(X_train, y_train)
    fit_time = time.time() - t0

    # Sin abstention
    y_pred = clf.predict(X_test)
    acc_raw = accuracy_score(y_test, y_pred)
    print(f"\nAccuracy (sin abstention): {acc_raw:.4f}    fit_time={fit_time:.3f}s")
    print("\nclassification_report (sin abstention):")
    print(classification_report(y_test, y_pred, zero_division=0))

    # Con abstention
    probs = clf.predict_proba(X_test)
    preds = clf.predict(X_test)
    y_pred_abs, max_probs, _, abstained, _, _ = apply_abstention(
        probs, preds, THRESHOLD, MARGIN,
    )
    acc_abs = accuracy_score(y_test, y_pred_abs)
    abstain_rate = abstained.mean()
    print(
        f"Abstention: {abstained.sum()}/{len(abstained)} ({abstain_rate:.2%})    "
        f"Accuracy (con abstention): {acc_abs:.4f}"
    )
    print("\nclassification_report (con abstention):")
    print(classification_report(y_test, y_pred_abs, zero_division=0))

    # Confusion matrix top 5
    labels = sorted(np.unique(np.concatenate([y_test.values, y_pred_abs])))
    cm = confusion_matrix(y_test, y_pred_abs, labels=labels)
    confusions = []
    for i, t_lab in enumerate(labels):
        for j, p_lab in enumerate(labels):
            if i != j and cm[i, j] > 0:
                confusions.append((int(cm[i, j]), t_lab, p_lab))
    confusions.sort(reverse=True)
    print("\nTop 5 confusiones (con abstention):")
    for count, t_lab, p_lab in confusions[:5] or [(0, "-", "-")]:
        print(f"  {t_lab:22s} → {p_lab:22s} : {count}")

    return {
        "name": name,
        "clf": clf,
        "acc_raw": acc_raw,
        "acc_abs": acc_abs,
        "abstain_rate": float(abstain_rate),
        "mean_top_prob": float(max_probs.mean()),
        "median_top_prob": float(np.median(max_probs)),
        "confusions": confusions[:10],
        "fit_time": fit_time,
    }


# ===== CV HELPERS =====
def cv_tfidf(X_text, y, cv):
    pipe = Pipeline([("feat", build_tfidf()), ("clf", LogisticRegression(**CLF_KWARGS))])
    scores = cross_val_score(pipe, X_text, y, cv=cv, scoring="accuracy")
    return scores.mean(), scores.std(), scores


def cv_embed(X_embed_all, y, cv):
    clf = LogisticRegression(**CLF_KWARGS)
    scores = cross_val_score(clf, X_embed_all, y, cv=cv, scoring="accuracy")
    return scores.mean(), scores.std(), scores


def cv_hybrid(X_text, X_embed_all, y, cv):
    """Refit TF-IDF por fold (sin leakage). Embeddings precomputados."""
    accs = []
    for train_idx, test_idx in cv.split(X_text, y):
        union = build_tfidf()
        X_tr_tfidf = union.fit_transform(X_text.iloc[train_idx])
        X_te_tfidf = union.transform(X_text.iloc[test_idx])
        X_tr = build_hybrid_features(X_tr_tfidf, X_embed_all[train_idx])
        X_te = build_hybrid_features(X_te_tfidf, X_embed_all[test_idx])
        clf = LogisticRegression(**CLF_KWARGS)
        clf.fit(X_tr, y.iloc[train_idx])
        accs.append(clf.score(X_te, y.iloc[test_idx]))
    accs = np.array(accs)
    return accs.mean(), accs.std(), accs


# ===== PREDICCIONES MANUALES =====
MANUAL_PHRASES = [
    "ya pagué ayer señor",
    "lo pago el viernes sin falta",
    "no tengo dinero para pagar",
    "me hacen un descuento porfa",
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
]


def predict_manual(name, clf, vectorize_fn):
    X_new = vectorize_fn(MANUAL_PHRASES)
    probs = clf.predict_proba(X_new)
    preds_raw = clf.predict(X_new)
    preds, max_probs, _, abstained, _, _ = apply_abstention(
        probs, preds_raw, THRESHOLD, MARGIN,
    )
    print(f"\n--- Predicciones manuales: {name} ---")
    for text, pred, p, ab in zip(MANUAL_PHRASES, preds, max_probs, abstained):
        flag = " [ABSTAIN]" if ab else ""
        print(f"{text:38s} → {str(pred):25s} (p={p:.3f}){flag}")


# ===== MAIN =====
def main():
    print("=" * 70)
    print("EXPERIMENTO 3: HÍBRIDO TF-IDF + BGE-M3 (controlado)")
    print("=" * 70)

    df = pd.read_csv(CSV_PATH)
    print(f"\nDataset: {len(df)} ejemplos, {df['intent'].nunique()} intents")
    print(df["intent"].value_counts().to_string())

    X_text = df["text"].reset_index(drop=True)
    y = df["intent"].reset_index(drop=True)

    X_train_text, X_test_text, y_train, y_test = train_test_split(
        X_text, y, test_size=TEST_SIZE, stratify=y, random_state=RANDOM_STATE,
    )
    print(f"\nTrain: {len(X_train_text)}   Test: {len(X_test_text)}")

    # ---- Embedder ----
    print("\nCargando BGE-M3 ONNX...")
    embedder = Embedder()

    # ---- TF-IDF ----
    print("\nVectorizando TF-IDF (word+char)...")
    tfidf_union = build_tfidf()
    X_tfidf_tr = tfidf_union.fit_transform(X_train_text)
    X_tfidf_te = tfidf_union.transform(X_test_text)
    print(f"  TF-IDF shape: train={X_tfidf_tr.shape}  test={X_tfidf_te.shape}")

    # ---- Embeddings train/test y dataset completo ----
    print("\nEmbebiendo train...")
    t0 = time.time()
    X_embed_tr = embedder(X_train_text.tolist())
    print(f"  train: {X_embed_tr.shape} en {time.time()-t0:.2f}s")
    print("Embebiendo test...")
    t0 = time.time()
    X_embed_te = embedder(X_test_text.tolist())
    print(f"  test:  {X_embed_te.shape} en {time.time()-t0:.2f}s")
    print("Embebiendo dataset completo (para CV)...")
    t0 = time.time()
    X_embed_all = embedder(X_text.tolist())
    print(f"  all:   {X_embed_all.shape} en {time.time()-t0:.2f}s")

    # ---- Híbrido ----
    X_hybrid_tr = build_hybrid_features(X_tfidf_tr, X_embed_tr)
    X_hybrid_te = build_hybrid_features(X_tfidf_te, X_embed_te)
    print(f"\nHíbrido shape: train={X_hybrid_tr.shape}  test={X_hybrid_te.shape}")

    # ---- Evaluación split ----
    res_tfidf = evaluate_model("TF-IDF", X_tfidf_tr, X_tfidf_te, y_train, y_test)
    res_embed = evaluate_model("BGE-M3", X_embed_tr, X_embed_te, y_train, y_test)
    res_hybrid = evaluate_model("HÍBRIDO", X_hybrid_tr, X_hybrid_te, y_train, y_test)

    # ---- CV 5 folds ----
    print("\n" + "=" * 70)
    print("CROSS-VALIDATION (5 folds, mismo random_state)")
    print("=" * 70)
    skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=RANDOM_STATE)

    cv_t_mean, cv_t_std, _ = cv_tfidf(X_text, y, skf)
    print(f"TF-IDF : {cv_t_mean:.4f} ± {cv_t_std:.4f}")
    cv_e_mean, cv_e_std, _ = cv_embed(X_embed_all, y, skf)
    print(f"BGE-M3 : {cv_e_mean:.4f} ± {cv_e_std:.4f}")
    cv_h_mean, cv_h_std, _ = cv_hybrid(X_text, X_embed_all, y, skf)
    print(f"HÍBRIDO: {cv_h_mean:.4f} ± {cv_h_std:.4f}")

    # ---- Tabla comparativa ----
    print("\n" + "=" * 90)
    print("TABLA COMPARATIVA")
    print("=" * 90)
    header = f"{'Métrica':32s} {'TF-IDF':>10s} {'BGE-M3':>10s} {'Híbrido':>10s} {'Δ(H-TFIDF)':>12s}"
    print(header)
    print("-" * len(header))

    def row(label, a, b, c):
        delta = c - a
        print(f"{label:32s} {a:10.4f} {b:10.4f} {c:10.4f} {delta:+12.4f}")

    row("Accuracy (sin abstention)", res_tfidf["acc_raw"], res_embed["acc_raw"], res_hybrid["acc_raw"])
    row("Accuracy (con abstention)", res_tfidf["acc_abs"], res_embed["acc_abs"], res_hybrid["acc_abs"])
    row("Abstention rate",          res_tfidf["abstain_rate"], res_embed["abstain_rate"], res_hybrid["abstain_rate"])
    row("Mean top proba",           res_tfidf["mean_top_prob"], res_embed["mean_top_prob"], res_hybrid["mean_top_prob"])
    row("Median top proba",         res_tfidf["median_top_prob"], res_embed["median_top_prob"], res_hybrid["median_top_prob"])
    row("CV 5-fold mean",           cv_t_mean, cv_e_mean, cv_h_mean)
    row("CV 5-fold std",            cv_t_std,  cv_e_std,  cv_h_std)

    # ---- Predicciones manuales ----
    def vec_tfidf(texts): return tfidf_union.transform(texts)
    def vec_embed(texts): return embedder(list(texts))
    def vec_hybrid(texts):
        return build_hybrid_features(tfidf_union.transform(texts), embedder(list(texts)))

    print("\n" + "=" * 70)
    print("PREDICCIONES MANUALES (mismo set que baseline)")
    print("=" * 70)
    predict_manual("TF-IDF",  res_tfidf["clf"],  vec_tfidf)
    predict_manual("BGE-M3",  res_embed["clf"],  vec_embed)
    predict_manual("HÍBRIDO", res_hybrid["clf"], vec_hybrid)

    # ---- Veredicto ----
    print("\n" + "=" * 70)
    print("VEREDICTO")
    print("=" * 70)
    delta_acc = res_hybrid["acc_raw"] - res_tfidf["acc_raw"]
    delta_cv = cv_h_mean - cv_t_mean
    delta_abs = res_hybrid["abstain_rate"] - res_tfidf["abstain_rate"]
    if delta_acc >= 0.02 and delta_cv >= 0.0:
        verdict = "HÍBRIDO GANA: +acc en test y no empeora CV"
    elif -0.02 <= delta_acc <= 0.02:
        verdict = "EMPATE: diferencia no significativa; no vale el costo extra"
    else:
        verdict = "TF-IDF GANA: el embedding aporta ruido, no señal"
    print(f"Δ Accuracy (test):  {delta_acc:+.4f}")
    print(f"Δ CV mean:          {delta_cv:+.4f}")
    print(f"Δ Abstention rate:  {delta_abs:+.4f}")
    print(f"→ {verdict}")
    if embedder.simulated:
        print("\n⚠  Embeddings SIMULADOS: el veredicto NO es representativo.")


if __name__ == "__main__":
    main()
