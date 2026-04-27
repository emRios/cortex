"""Construcción de features: TF-IDF y fusión híbrida con embeddings.

Reemplaza build_tfidf / build_tfidf_union y los hstack inline en los 3
scripts de experimento.
"""
from __future__ import annotations

import numpy as np
from scipy.sparse import csr_matrix, hstack, spmatrix
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion


def build_tfidf() -> FeatureUnion:
    """TF-IDF word(1,2)-grams + char_wb(3,5)-grams, lowercase + strip unicode."""
    return FeatureUnion([
        ("word", TfidfVectorizer(
            analyzer="word",
            ngram_range=(1, 2),
            min_df=1,
            lowercase=True,
            strip_accents="unicode",
        )),
        ("char", TfidfVectorizer(
            analyzer="char_wb",
            ngram_range=(3, 5),
            min_df=1,
            lowercase=True,
            strip_accents="unicode",
        )),
    ])


def build_hybrid_features(
    X_tfidf: spmatrix,
    X_embeddings: np.ndarray,
) -> csr_matrix:
    """hstack([X_tfidf, csr(X_embeddings)]) → CSR sparse."""
    return hstack([X_tfidf, csr_matrix(X_embeddings)]).tocsr()
