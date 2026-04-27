"""Tests de IntentClassifier (con embed_batch mockeado)."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from src.intent_router import ABSTAIN_LABEL, ClassificationResult, IntentClassifier


def _make(classifier_kwargs=None):
    kwargs = {"tokenizer": MagicMock(), "session": MagicMock()}
    if classifier_kwargs:
        kwargs.update(classifier_kwargs)
    return IntentClassifier(**kwargs)


def test_train_and_predict_returns_classification_result(patch_embed_batch, simple_dataset):
    texts, labels = simple_dataset
    clf = _make()
    clf.train(texts, labels)

    r = clf.predict("pago mañana pagar pronto")
    assert isinstance(r, ClassificationResult)
    assert 0.0 <= r.confidence <= 1.0
    assert r.margin >= 0.0
    assert r.top2_intent
    assert isinstance(r.abstained, bool)


def test_predict_batch_same_shape(patch_embed_batch, simple_dataset):
    texts, labels = simple_dataset
    clf = _make()
    clf.train(texts, labels)

    results = clf.predict_batch(["pago mañana", "no tengo dinero", "quiero supervisor"])
    assert len(results) == 3
    assert all(isinstance(r, ClassificationResult) for r in results)


def test_predict_equals_predict_batch_single(patch_embed_batch, simple_dataset):
    texts, labels = simple_dataset
    clf = _make()
    clf.train(texts, labels)

    single = clf.predict("pago mañana")
    batched = clf.predict_batch(["pago mañana"])[0]
    assert single == batched


def test_abstain_when_threshold_impossibly_high(patch_embed_batch, simple_dataset):
    texts, labels = simple_dataset
    clf = _make({"threshold": 0.999, "margin": 0.999})
    clf.train(texts, labels)

    r = clf.predict("algo")
    assert r.abstained
    assert r.intent == ABSTAIN_LABEL


def test_save_load_roundtrip(patch_embed_batch, simple_dataset, tmp_path):
    texts, labels = simple_dataset
    clf = _make()
    clf.train(texts, labels)

    bundle = tmp_path / "bundle_v1"
    clf.save(bundle)

    assert (bundle / "logreg.joblib").exists()
    assert (bundle / "tfidf.joblib").exists()
    assert (bundle / "metadata.json").exists()

    pred_before = clf.predict("pago mañana pagar pronto")

    # Nueva instancia con thresholds basura que deben ser sobreescritos al load()
    clf2 = _make({"threshold": 0.99, "margin": 0.99})
    clf2.load(bundle)

    assert clf2.threshold == clf.threshold
    assert clf2.margin == clf.margin

    pred_after = clf2.predict("pago mañana pagar pronto")
    assert pred_before == pred_after


def test_metadata_contents(patch_embed_batch, simple_dataset, tmp_path):
    texts, labels = simple_dataset
    clf = _make({"threshold": 0.55, "margin": 0.15})
    clf.train(texts, labels)

    bundle = tmp_path / "bundle"
    clf.save(bundle)

    meta = json.loads((bundle / "metadata.json").read_text(encoding="utf-8"))
    assert meta["threshold"] == 0.55
    assert meta["margin"] == 0.15
    assert set(meta["classes"]) == set(labels)
    assert "created_at" in meta
    assert meta["clf_kwargs"]["solver"] == "lbfgs"


def test_tokenizer_and_session_injected_skip_load_onnx():
    """Si se pasan tokenizer+session, NO se intenta cargar ONNX."""
    fake_tok = MagicMock(name="tok")
    fake_sess = MagicMock(name="sess")
    clf = IntentClassifier(tokenizer=fake_tok, session=fake_sess)
    assert clf.tokenizer is fake_tok
    assert clf.session is fake_sess


def test_predict_intent_is_top1_when_not_abstained(patch_embed_batch, simple_dataset):
    """Cuando no se abstiene, result.intent debe coincidir con top1 (y con top2_intent distinto)."""
    texts, labels = simple_dataset
    clf = _make({"threshold": 0.0, "margin": 0.0})  # nunca abstiene
    clf.train(texts, labels)

    for text in texts:
        r = clf.predict(text)
        assert not r.abstained
        assert r.intent != r.top2_intent
        assert r.confidence >= r.top2_confidence
