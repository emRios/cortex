"""Tests de build_tfidf y build_hybrid_features."""
from __future__ import annotations

import numpy as np
from scipy.sparse import csr_matrix, issparse
from sklearn.pipeline import FeatureUnion

from src.intent_router import build_hybrid_features, build_tfidf


def test_build_tfidf_is_feature_union_with_word_and_char():
    feat = build_tfidf()
    assert isinstance(feat, FeatureUnion)
    names = [n for n, _ in feat.transformer_list]
    assert names == ["word", "char"]


def test_build_tfidf_fit_transform_returns_sparse():
    feat = build_tfidf()
    X = feat.fit_transform(["hola mundo", "buenas tardes", "hola a todos"])
    assert issparse(X)
    assert X.shape[0] == 3


def test_build_tfidf_char_ngrams_catch_substrings():
    # char_wb (3,5)-grams deberían hacer que "pagar" y "pago" compartan features
    feat = build_tfidf()
    X = feat.fit_transform(["pago", "pagar", "correr"])
    # Same-root words should have higher similarity than unrelated words
    sim_pago_pagar = (X[0] @ X[1].T).toarray()[0, 0]
    sim_pago_correr = (X[0] @ X[2].T).toarray()[0, 0]
    assert sim_pago_pagar > sim_pago_correr


def test_build_hybrid_features_concatenates_widths():
    feat = build_tfidf()
    X_tfidf = feat.fit_transform(["a b c", "d e f", "g h i"])
    X_emb = np.random.rand(3, 1024).astype(np.float32)

    X_hybrid = build_hybrid_features(X_tfidf, X_emb)

    assert isinstance(X_hybrid, csr_matrix)
    assert X_hybrid.shape[0] == 3
    assert X_hybrid.shape[1] == X_tfidf.shape[1] + 1024
