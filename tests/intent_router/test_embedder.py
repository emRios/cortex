"""Tests de embed_batch (con tokenizer y session mockeados)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np

from src.intent_router import embed_batch


def _make_tokenizer(attention_mask: np.ndarray):
    def tok(texts, **kwargs):
        return {
            "input_ids": np.ones_like(attention_mask),
            "attention_mask": attention_mask,
        }
    return tok


def _make_session(output: np.ndarray):
    session = MagicMock()
    session.get_inputs.return_value = [
        SimpleNamespace(name="input_ids"),
        SimpleNamespace(name="attention_mask"),
    ]
    session.run.return_value = [output]
    return session


def test_mean_pool_respects_attention_mask():
    # 2 textos, seq_len=3, hidden=4
    raw = np.array([
        [[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]],
        [[0.0, 1.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0], [9.9, 9.9, 9.9, 9.9]],
    ], dtype=np.float32)
    # Segunda frase: último token enmascarado; su contribución (9.9,...) debe ignorarse.
    attention_mask = np.array([[1, 1, 1], [1, 1, 0]])

    tokenizer = _make_tokenizer(attention_mask)
    session = _make_session(raw)

    emb = embed_batch(["hola", "adios"], tokenizer, session)

    assert emb.shape == (2, 4)
    assert np.allclose(np.linalg.norm(emb, axis=1), 1.0)
    assert np.allclose(emb[0], [1.0, 0.0, 0.0, 0.0])
    assert np.allclose(emb[1], [0.0, 1.0, 0.0, 0.0])


def test_2d_output_skips_pooling():
    # Si el modelo ya entrega (N, hidden), no hay pool por attention
    raw_2d = np.array([[3.0, 4.0], [0.0, 1.0]], dtype=np.float32)
    attention_mask = np.array([[1, 1], [1, 1]])

    tokenizer = _make_tokenizer(attention_mask)
    session = _make_session(raw_2d)

    emb = embed_batch(["a", "b"], tokenizer, session)
    assert emb.shape == (2, 2)
    assert np.allclose(emb[0], [0.6, 0.8])  # [3,4] normalizado
    assert np.allclose(emb[1], [0.0, 1.0])


def test_only_passes_expected_input_names():
    # Si el tokenizer entrega un campo extra que el session no espera, debe filtrarse
    attention_mask = np.array([[1, 1]])
    raw = np.array([[[1.0, 0.0], [1.0, 0.0]]], dtype=np.float32)

    def tok(texts, **kwargs):
        return {
            "input_ids": np.ones_like(attention_mask),
            "attention_mask": attention_mask,
            "token_type_ids": np.zeros_like(attention_mask),  # extra; debe ignorarse
        }

    session = MagicMock()
    session.get_inputs.return_value = [
        SimpleNamespace(name="input_ids"),
        SimpleNamespace(name="attention_mask"),
    ]
    session.run.return_value = [raw]

    embed_batch(["x"], tok, session)

    args, _ = session.run.call_args
    passed = args[1]
    assert set(passed.keys()) == {"input_ids", "attention_mask"}
