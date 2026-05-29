#!/usr/bin/env python3
"""Entrena y serializa el intent router.

Uso:
    python3 scripts/train_intent_router.py
    python3 scripts/train_intent_router.py --output models/intent_router_v2
    python3 scripts/train_intent_router.py --threshold 0.45 --margin 0.15
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
from sklearn.metrics import accuracy_score, classification_report, f1_score
from sklearn.model_selection import train_test_split

from src.intent_router import (
    CSV_PATH,
    DEFAULT_MARGIN,
    DEFAULT_THRESHOLD,
    RANDOM_STATE,
    TEST_SIZE,
    IntentClassifier,
)
from src.intent_router.config import MODELS_DIR


def parse_args():
    p = argparse.ArgumentParser(description="Entrena y serializa el intent router.")
    p.add_argument(
        "--output", type=Path,
        default=MODELS_DIR / "intent_router_v1",
        help="Directorio de salida para el bundle del modelo.",
    )
    p.add_argument("--csv", type=Path, default=CSV_PATH, help="Dataset CSV con columnas text, intent.")
    p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    p.add_argument("--margin", type=float, default=DEFAULT_MARGIN)
    return p.parse_args()


def main():
    args = parse_args()

    print("=" * 70)
    print("ENTRENAMIENTO INTENT ROUTER")
    print("=" * 70)
    print(f"CSV:       {args.csv}")
    print(f"Output:    {args.output}")
    print(f"Threshold: {args.threshold}   Margin: {args.margin}")

    df = pd.read_csv(args.csv)
    print(f"\nDataset: {len(df)} ejemplos, {df['intent'].nunique()} intents")
    print(df["intent"].value_counts().to_string())

    X = df["text"].tolist()
    y = df["intent"].tolist()

    X_tr, X_te, y_tr, y_te = train_test_split(
        X, y, test_size=TEST_SIZE, stratify=y, random_state=RANDOM_STATE,
    )
    print(f"\nTrain: {len(X_tr)}   Test: {len(X_te)}")

    val_path = args.csv.parent / "val.csv"
    pd.DataFrame({"text": X_te, "intent": y_te}).to_csv(val_path, index=False)
    print(f"Validation set guardado en: {val_path}")

    print("\nConstruyendo clasificador (carga ONNX)...")
    classifier = IntentClassifier(threshold=args.threshold, margin=args.margin)

    print("Entrenando...")
    classifier.train(X_tr, y_tr)

    print("\nEvaluando sobre test...")
    results = classifier.predict_batch(X_te)
    y_pred = [r.intent for r in results]
    acc = accuracy_score(y_te, y_pred)
    macro_f1 = f1_score(y_te, y_pred, average="macro", zero_division=0)
    abstain_rate = sum(1 for r in results if r.abstained) / len(results)
    print(f"\n  Accuracy:        {acc:.4f}")
    print(f"  Macro F1:        {macro_f1:.4f}")
    print(f"  Abstention rate: {abstain_rate:.2%}")
    print("\n" + classification_report(y_te, y_pred, zero_division=0))

    print(f"\nGuardando bundle en {args.output}...")
    classifier.save(args.output)
    print(f"✅ Bundle guardado:")
    for f in sorted(args.output.iterdir()):
        print(f"   - {f.name}")


if __name__ == "__main__":
    main()
