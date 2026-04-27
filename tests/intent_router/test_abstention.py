"""Tests de apply_abstention."""
from __future__ import annotations

import numpy as np

from src.intent_router import ABSTAIN_LABEL, apply_abstention


def test_no_abstention_when_confident():
    probs = np.array([[0.9, 0.05, 0.05], [0.85, 0.10, 0.05]])
    preds = np.array(["a", "a"])
    out, max_p, margins, abstain, by_t, by_m = apply_abstention(probs, preds, 0.4, 0.2)

    assert not abstain.any()
    assert list(out) == ["a", "a"]
    assert np.allclose(max_p, [0.9, 0.85])
    assert np.allclose(margins, [0.85, 0.75])
    assert not by_t.any()
    assert not by_m.any()


def test_abstain_on_low_threshold():
    probs = np.array([[0.35, 0.33, 0.32]])
    preds = np.array(["a"])
    out, _, _, abstain, by_t, by_m = apply_abstention(probs, preds, 0.4, 0.0)

    assert abstain[0]
    assert out[0] == ABSTAIN_LABEL
    assert by_t[0]
    assert not by_m[0]


def test_abstain_on_low_margin():
    probs = np.array([[0.50, 0.45, 0.05]])
    preds = np.array(["a"])
    out, _, margins, abstain, by_t, by_m = apply_abstention(probs, preds, 0.4, 0.2)

    assert abstain[0]
    assert out[0] == ABSTAIN_LABEL
    assert not by_t[0]
    assert by_m[0]
    assert np.isclose(margins[0], 0.05)


def test_abstain_by_both_reasons():
    probs = np.array([[0.39, 0.38, 0.23]])
    preds = np.array(["a"])
    _, _, _, abstain, by_t, by_m = apply_abstention(probs, preds, 0.4, 0.2)

    assert abstain[0]
    assert by_t[0]
    assert by_m[0]


def test_margin_computation_is_top1_minus_top2():
    probs = np.array([[0.6, 0.3, 0.1], [0.4, 0.35, 0.25]])
    preds = np.array(["a", "b"])
    _, max_p, margins, _, _, _ = apply_abstention(probs, preds, 0.0, 0.0)

    assert np.allclose(max_p, [0.6, 0.4])
    assert np.allclose(margins, [0.3, 0.05])


def test_preds_not_mutated():
    probs = np.array([[0.3, 0.7]])
    preds = np.array(["a"])
    original = preds.copy()
    apply_abstention(probs, preds, 0.5, 0.0)
    assert np.array_equal(preds, original)
