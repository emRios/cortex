"""Lógica de abstención por threshold + margin.

Reemplaza predict_with_abstention / apply_abstention en los 3 scripts
de experimento. Versión completa (6-tupla) tomada de test_abstention_tuning.py.
"""
from __future__ import annotations

import numpy as np

from .config import ABSTAIN_LABEL


def apply_abstention(
    probs: np.ndarray,
    preds: np.ndarray,
    threshold: float,
    margin: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Returns (preds_abs, max_probs, margins, abstain_mask, by_threshold, by_margin)."""
    max_probs = probs.max(axis=1)
    top2 = np.partition(probs, -2, axis=1)[:, -2:]
    margins = top2[:, 1] - top2[:, 0]

    by_threshold = max_probs < threshold
    by_margin = margins < margin
    abstain_mask = by_threshold | by_margin

    preds_abs = preds.copy().astype(object)
    preds_abs[abstain_mask] = ABSTAIN_LABEL

    return preds_abs, max_probs, margins, abstain_mask, by_threshold, by_margin
