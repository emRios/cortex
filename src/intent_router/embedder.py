"""ONNX embedder para BGE-M3.

Reemplaza load_onnx / load_onnx_model + embed_batch / embed_batch_onnx en los
3 scripts de experimento. Asume ONNX disponible; falla explícito si no está.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from .config import MAX_LENGTH, MODEL_DIR

if TYPE_CHECKING:
    import onnxruntime as ort
    from transformers import PreTrainedTokenizerBase


def load_onnx(
    model_dir: str = MODEL_DIR,
) -> tuple[PreTrainedTokenizerBase, ort.InferenceSession]:
    """Carga tokenizer + sesión ONNX. Lanza si no existe el modelo."""
    import onnxruntime as ort
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(model_dir)
    session = ort.InferenceSession(f"{model_dir}/model.onnx")
    return tokenizer, session


def embed_batch(
    texts: list[str],
    tokenizer: PreTrainedTokenizerBase,
    session: ort.InferenceSession,
) -> np.ndarray:
    """Embeddings (N, EMBEDDING_DIM) con mean-pool por attention_mask + L2-norm."""
    encoded = tokenizer(
        texts,
        padding=True,
        truncation=True,
        max_length=MAX_LENGTH,
        return_tensors="np",
    )
    input_names = [inp.name for inp in session.get_inputs()]
    inputs = {k: v for k, v in encoded.items() if k in input_names}
    outputs = session.run(None, inputs)
    emb = outputs[0]
    if emb.ndim == 3:
        mask = encoded["attention_mask"][:, :, None].astype(np.float32)
        emb = (emb * mask).sum(axis=1) / mask.sum(axis=1)
    norms = np.linalg.norm(emb, axis=1, keepdims=True)
    return emb / norms
