#!/usr/bin/env python3
"""Evalúa un bundle ya entrenado del intent router.

Uso:
    python3 scripts/evaluate_intent_router.py models/intent_router_v1
    python3 scripts/evaluate_intent_router.py models/intent_router_v1 --csv otro.csv
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd
from sklearn.metrics import accuracy_score, classification_report, f1_score

from src.intent_router import CSV_PATH, IntentClassifier


def parse_args():
    p = argparse.ArgumentParser(description="Evalúa un bundle entrenado del intent router.")
    p.add_argument(
        "bundle", type=Path,
        help="Directorio con el bundle (logreg.joblib + tfidf.joblib + metadata.json).",
    )
    p.add_argument("--csv", type=Path, default=CSV_PATH, help="Dataset CSV a evaluar.")
    return p.parse_args()


def main():
    args = parse_args()

    print("=" * 70)
    print("EVALUACIÓN INTENT ROUTER")
    print("=" * 70)
    print(f"Bundle: {args.bundle}")
    print(f"CSV:    {args.csv}")

    print("\nCargando clasificador (ONNX + bundle)...")
    classifier = IntentClassifier()
    classifier.load(args.bundle)
    print(f"  Threshold: {classifier.threshold}   Margin: {classifier.margin}")
    print(f"  Clases:    {list(classifier.clf.classes_)}")

    df = pd.read_csv(args.csv)
    print(f"\nDataset: {len(df)} ejemplos, {df['intent'].nunique()} intents")

    X = df["text"].tolist()
    y = df["intent"].tolist()

    print("\nPrediciendo...")
    results = classifier.predict_batch(X)
    y_pred = [r.intent for r in results]

    acc = accuracy_score(y, y_pred)
    macro_f1 = f1_score(y, y_pred, average="macro", zero_division=0)
    abstain_rate = sum(1 for r in results if r.abstained) / len(results)

    print(f"\n  Accuracy:        {acc:.4f}")
    print(f"  Macro F1:        {macro_f1:.4f}")
    print(f"  Abstention rate: {abstain_rate:.2%}")
    print("\n" + classification_report(y, y_pred, zero_division=0))

    abstained = [(X[i], results[i]) for i in range(len(X)) if results[i].abstained]
    if abstained:
        print(f"\nEjemplos abstenidos ({len(abstained)}, mostrando hasta 20):")
        for text, r in abstained[:20]:
            print(
                f"  '{text[:50]:50s}' → p={r.confidence:.3f} "
                f"mrg={r.margin:.3f}  (2do: {r.top2_intent} p={r.top2_confidence:.3f})"
            )


if __name__ == "__main__":
    main()
