# ============================================================================
# LEGACY — no mantenido. Superado por el pipeline híbrido en experiments/.
# Se conserva como evidencia del proceso de experimentación.
# ============================================================================
"""
test_similarity.py — Validación de separación de intents con multilingual-e5-small
Ejecutar: python3 test_similarity.py
"""
import onnxruntime as ort
import numpy as np
from tokenizers import Tokenizer
from typing import List, Dict
import time

MODEL_DIR = "/opt/models/multilingual-e5-small-onnx/onnx"
MODEL_FILE = "model_qint8_avx512_vnni.onnx"

# ── Frases de prueba agrupadas por intent ──────────────────────────
# Basadas en cobranza guatemalteca real
INTENTS: Dict[str, List[str]] = {
    "promesa_pago": [
        "voy a pagar mañana",
        "le pago el viernes sin falta",
        "yo lo pago esta semana",
        "mañana hago el depósito",
        "el lunes pago todo",
    ],
    "ya_pague": [
        "ya hice el pago",
        "ya deposité ayer",
        "ya pagué en el banco",
        "hice la transferencia esta mañana",
        "ya quedó cancelado",
    ],
    "no_puedo_pagar": [
        "no tengo dinero ahorita",
        "no me alcanza para pagar",
        "estoy sin trabajo",
        "no puedo pagar nada en este momento",
        "la situación está difícil",
    ],
    "solicita_descuento": [
        "me puede hacer un descuento",
        "hay alguna rebaja que me puedan dar",
        "si me quitan los intereses yo pago",
        "necesito que me bajen el monto",
        "no hay manera de reducir lo que debo",
    ],
    "quiere_hablar_supervisor": [
        "quiero hablar con un supervisor",
        "páseme con su jefe",
        "necesito hablar con alguien más",
        "quiero hablar con otra persona",
        "comuníqueme con un encargado",
    ],
    "saludo": [
        "buenas tardes",
        "hola buenas",
        "aló quién habla",
        "sí dígame",
        "buenas noches",
    ],
}

# Basura del STT (ruido, silencios, auto-flush)
NOISE: List[str] = [
    "el día",
    "ajá",
    "mmm",
    "sí",
    "este",
    "ah bueno",
    "",
    "ok",
]


def load_model():
    tok = Tokenizer.from_file(f"{MODEL_DIR}/tokenizer.json")
    tok.enable_padding()
    tok.enable_truncation(max_length=512)
    session = ort.InferenceSession(f"{MODEL_DIR}/{MODEL_FILE}")
    return tok, session


def embed_batch(texts: List[str], tok: Tokenizer, session: ort.InferenceSession) -> np.ndarray:
    """Embeddea un batch de textos. Retorna matriz (N, 384) normalizada."""
    prefixed = [f"query: {t}" for t in texts]
    encoded_list = tok.encode_batch(prefixed)

    max_len = max(len(e.ids) for e in encoded_list)

    input_ids = np.zeros((len(texts), max_len), dtype=np.int64)
    attention_mask = np.zeros((len(texts), max_len), dtype=np.int64)
    token_type_ids = np.zeros((len(texts), max_len), dtype=np.int64)

    for i, encoded in enumerate(encoded_list):
        length = len(encoded.ids)
        input_ids[i, :length] = encoded.ids
        attention_mask[i, :length] = encoded.attention_mask

    outputs = session.run(None, {
        "input_ids": input_ids,
        "attention_mask": attention_mask,
        "token_type_ids": token_type_ids,
    })

    token_embeddings = outputs[0]  # (N, seq_len, 384)
    mask = attention_mask[:, :, None].astype(np.float32)
    embeddings = (token_embeddings * mask).sum(axis=1) / mask.sum(axis=1)

    # Normalizar
    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    embeddings = embeddings / norms

    return embeddings


def cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity entre dos vectores normalizados = dot product."""
    return float(np.dot(a, b))


def main():
    print("Cargando modelo...")
    tok, session = load_model()

    # ── Embeddear todo ──────────────────────────────────────────
    all_texts: List[str] = []
    text_labels: List[str] = []

    for intent, utterances in INTENTS.items():
        for utt in utterances:
            all_texts.append(utt)
            text_labels.append(intent)

    for noise in NOISE:
        if noise:  # skip empty
            all_texts.append(noise)
            text_labels.append("__noise__")

    start = time.perf_counter()
    embeddings = embed_batch(all_texts, tok, session)
    elapsed_ms = (time.perf_counter() - start) * 1000

    print(f"Embeddings: {len(all_texts)} textos en {elapsed_ms:.0f}ms")
    print(f"Promedio: {elapsed_ms / len(all_texts):.1f}ms por texto")
    print()

    # ── 1. Similaridad INTRA-intent (debe ser alta, >0.7) ──────
    print("=" * 70)
    print("INTRA-INTENT (mismo intent, debe ser > 0.70)")
    print("=" * 70)

    for intent, utterances in INTENTS.items():
        scores = []
        intent_indices = [i for i, lbl in enumerate(text_labels) if lbl == intent]

        for i in range(len(intent_indices)):
            for j in range(i + 1, len(intent_indices)):
                sim = cosine_sim(embeddings[intent_indices[i]], embeddings[intent_indices[j]])
                scores.append(sim)

        avg = np.mean(scores)
        min_s = np.min(scores)
        flag = "  ✓" if min_s > 0.70 else "  ✗ BAJA"
        print(f"  {intent:<25} avg={avg:.3f}  min={min_s:.3f}{flag}")

    print()

    # ── 2. Similaridad INTER-intent (debe ser baja, <0.50) ─────
    print("=" * 70)
    print("INTER-INTENT (intents distintos, debe ser < 0.50)")
    print("=" * 70)

    intent_names = list(INTENTS.keys())
    for i in range(len(intent_names)):
        for j in range(i + 1, len(intent_names)):
            intent_a = intent_names[i]
            intent_b = intent_names[j]

            indices_a = [k for k, lbl in enumerate(text_labels) if lbl == intent_a]
            indices_b = [k for k, lbl in enumerate(text_labels) if lbl == intent_b]

            scores = []
            for ia in indices_a:
                for ib in indices_b:
                    scores.append(cosine_sim(embeddings[ia], embeddings[ib]))

            avg = np.mean(scores)
            max_s = np.max(scores)
            flag = "  ✓" if max_s < 0.50 else "  ✗ ALTA" if max_s > 0.65 else "  ~ GRIS"
            print(f"  {intent_a:<22} vs {intent_b:<22} avg={avg:.3f}  max={max_s:.3f}{flag}")

    print()

    # ── 3. Noise vs todos los intents (debe ser <0.50) ──────────
    print("=" * 70)
    print("NOISE vs INTENTS (basura STT, debe ser < 0.50)")
    print("=" * 70)

    noise_indices = [i for i, lbl in enumerate(text_labels) if lbl == "__noise__"]

    for intent in intent_names:
        intent_indices = [i for i, lbl in enumerate(text_labels) if lbl == intent]

        scores = []
        for ni in noise_indices:
            for ii in intent_indices:
                scores.append(cosine_sim(embeddings[ni], embeddings[ii]))

        avg = np.mean(scores)
        max_s = np.max(scores)
        flag = "  ✓" if max_s < 0.50 else "  ✗ ALTA" if max_s > 0.65 else "  ~ GRIS"
        print(f"  noise vs {intent:<22} avg={avg:.3f}  max={max_s:.3f}{flag}")

    print()

    # ── 4. Detalle del caso "el día" ────────────────────────────
    print("=" * 70)
    print('CASO ESPECÍFICO: "el día" vs cada intent')
    print("=" * 70)

    el_dia_idx = all_texts.index("el día")
    el_dia_emb = embeddings[el_dia_idx]

    for intent, utterances in INTENTS.items():
        intent_indices = [i for i, lbl in enumerate(text_labels) if lbl == intent]
        scores = [cosine_sim(el_dia_emb, embeddings[ii]) for ii in intent_indices]
        max_s = max(scores)
        print(f'  "el día" vs {intent:<22} max={max_s:.3f}  {"✗ CLASIFICARÍA" if max_s > 0.55 else "✓ rechaza"}')


if __name__ == "__main__":
    main()
