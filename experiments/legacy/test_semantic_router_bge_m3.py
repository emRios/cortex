#!/usr/bin/env python3
# ============================================================================
# LEGACY — no mantenido. Superado por el pipeline híbrido en experiments/.
# Se conserva como evidencia del proceso de experimentación.
# ============================================================================
"""
Comparación head-to-head: TF-IDF vs BGE-M3 (ONNX) embeddings
Para clasificación de intents BAM mora30

Usa el modelo ONNX en /opt/models/bge-m3-onnx (mismo que test_similarity_bge_m3.py)
"""

import numpy as np
import pandas as pd
import onnxruntime as ort
from transformers import AutoTokenizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split, cross_val_score
import time
import warnings
warnings.filterwarnings('ignore')

# ===== CONFIGURACIÓN =====
MODEL_DIR = "/opt/models/bge-m3-onnx"
CSV_PATH = "utterances_bam_mora30.csv"
TEST_SIZE = 0.2
RANDOM_STATE = 42

# ===== EMBEDDING CON ONNX (mismo método que test_similarity_bge_m3.py) =====
def load_model():
    tok = AutoTokenizer.from_pretrained(MODEL_DIR)
    session = ort.InferenceSession(f"{MODEL_DIR}/model.onnx")
    return tok, session

def embed_batch(texts, tok, session):
    """Embeddea un batch. Retorna matriz (N, 1024) normalizada."""
    encoded = tok(
        texts,
        padding=True,
        truncation=True,
        max_length=512,
        return_tensors="np",
    )

    input_names = [inp.name for inp in session.get_inputs()]
    inputs = {k: v for k, v in encoded.items() if k in input_names}

    outputs = session.run(None, inputs)
    embeddings = outputs[0]

    if len(embeddings.shape) == 3:
        mask = encoded["attention_mask"][:, :, None].astype(np.float32)
        embeddings = (embeddings * mask).sum(axis=1) / mask.sum(axis=1)

    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    embeddings = embeddings / norms

    return embeddings

# ===== MAIN =====
print("="*70)
print("SEMANTIC ROUTER - BGE-M3 (ONNX) vs TF-IDF BASELINE")
print("="*70)
print()

# Cargar datos
df = pd.read_csv(CSV_PATH)
print(f"✅ Dataset cargado: {len(df)} ejemplos")
print()

print("📊 Distribución de intents:")
print(df['intent'].value_counts())
print()

# Split (mismo seed que baseline)
X_train, X_test, y_train, y_test = train_test_split(
    df['text'], df['intent'],
    test_size=TEST_SIZE,
    stratify=df['intent'],
    random_state=RANDOM_STATE
)
print(f"📦 Train: {len(X_train)} | Test: {len(X_test)}")
print()

# Cargar modelo ONNX
print("🔧 Cargando BGE-M3 ONNX...")
start_load = time.time()
tok, session = load_model()
load_time = time.time() - start_load
print(f"✅ Modelo cargado en {load_time:.2f}s")
print()

# Embeddear train
print("🔄 Generando embeddings para train set...")
start_embed_train = time.time()
embeddings_train = embed_batch(X_train.tolist(), tok, session)
embed_train_time = time.time() - start_embed_train
print(f"✅ Train embeddings: {embeddings_train.shape} en {embed_train_time:.2f}s")
print(f"   ({embed_train_time/len(X_train)*1000:.1f}ms por frase)")
print()

# Embeddear test
print("🔄 Generando embeddings para test set...")
start_embed_test = time.time()
embeddings_test = embed_batch(X_test.tolist(), tok, session)
embed_test_time = time.time() - start_embed_test
print(f"✅ Test embeddings: {embeddings_test.shape} en {embed_test_time:.2f}s")
print()

# Entrenar LogReg
print("🎯 Entrenando Logistic Regression sobre embeddings...")
start_train = time.time()

classifier = LogisticRegression(
    C=1.0,
    class_weight='balanced',
    max_iter=500,
    solver='lbfgs',
    random_state=RANDOM_STATE
)
classifier.fit(embeddings_train, y_train)

train_time = time.time() - start_train
print(f"✅ Modelo entrenado en {train_time:.2f}s")
print()

# ===== EVALUACIÓN SIN ABSTENTION =====
print("="*70)
print("EVALUACIÓN - SIN ABSTENTION")
print("="*70)
print()

y_pred = classifier.predict(embeddings_test)
print(classification_report(y_test, y_pred, zero_division=0))

# ===== ABSTENTION =====
def predict_with_abstention(clf, X_emb, threshold=0.6, margin=0.2):
    probs = clf.predict_proba(X_emb)
    preds = clf.predict(X_emb)

    max_probs = probs.max(axis=1)

    top2_probs = np.partition(probs, -2, axis=1)[:, -2:]
    margins = top2_probs[:, 1] - top2_probs[:, 0]

    abstain = (max_probs < threshold) | (margins < margin)

    preds_with_abstention = preds.copy()
    preds_with_abstention[abstain] = 'unknown'

    return preds_with_abstention, max_probs, abstain

# ===== EVALUACIÓN CON ABSTENTION =====
print("="*70)
print("EVALUACIÓN - CON ABSTENTION (threshold=0.6, margin=0.2)")
print("="*70)
print()

y_pred_abs, probs, abstained = predict_with_abstention(
    classifier, embeddings_test, threshold=0.6, margin=0.2
)

print(f"🔍 Abstained: {abstained.sum()} / {len(abstained)} ({abstained.sum()/len(abstained)*100:.1f}%)")
print()
print(classification_report(y_test, y_pred_abs, zero_division=0))

# ===== CONFUSION MATRIX =====
print("="*70)
print("MATRIZ DE CONFUSIÓN (top 5 confusiones)")
print("="*70)
print()

cm = confusion_matrix(y_test, y_pred_abs)
intents = sorted(df['intent'].unique())

confusions = []
for i, intent_true in enumerate(intents):
    for j, intent_pred in enumerate(intents):
        if i != j and cm[i, j] > 0:
            confusions.append((cm[i, j], intent_true, intent_pred))

confusions.sort(reverse=True)
for count, true_intent, pred_intent in confusions[:5]:
    print(f"  {true_intent:20s} → {pred_intent:20s} : {count} veces")

if not confusions:
    print("  ✅ No hay confusiones (100% accuracy)")
print()

# ===== CROSS-VALIDATION =====
print("="*70)
print("CROSS-VALIDATION (5 folds)")
print("="*70)
print()

print("⏳ Generando embeddings para CV...")
start_cv = time.time()
embeddings_all = embed_batch(df['text'].tolist(), tok, session)
cv_embed_time = time.time() - start_cv
print(f"✅ Embeddings generados en {cv_embed_time:.2f}s")
print()

cv_scores = cross_val_score(
    classifier, embeddings_all, df['intent'],
    cv=5, scoring='accuracy'
)

print(f"Accuracy por fold: {cv_scores}")
print(f"Media: {cv_scores.mean():.3f} (+/- {cv_scores.std() * 2:.3f})")
print()

# ===== PREDICCIONES EJEMPLO =====
print("="*70)
print("PREDICCIONES EN FRASES NUEVAS")
print("="*70)
print()

test_phrases = [
    "ya pagué ayer señor",
    "lo pago el viernes sin falta",
    "no tengo dinero para pagar",
    "me hacen un descuento porfa",
    "quiero hablar con su jefe",
    "hola buenas tardes",
    "eh mmm bueno",
    "el día",
    "tarjeta",
    "ya deposité todo",
    "mañana le abono",
    "estoy sin trabajo",
    "pueden bajar el monto",
    "páseme con supervisor",
]

embeddings_new = embed_batch(test_phrases, tok, session)

preds_new, probs_new, abs_new = predict_with_abstention(
    classifier, embeddings_new, threshold=0.6, margin=0.2
)

for text, pred, prob, abstain in zip(test_phrases, preds_new, probs_new, abs_new):
    flag = " [ABSTAIN]" if abstain else ""
    print(f"{text:35s} → {pred:25s} (p={prob:.3f}){flag}")

print()

# ===== COMPARACIÓN CON BASELINE =====
print("="*70)
print("COMPARACIÓN: BGE-M3 vs TF-IDF BASELINE")
print("="*70)
print()

baseline_accuracy = 0.85
baseline_cv_mean = 0.794
baseline_cv_std = 0.153
baseline_abstention = 0.618

bge_accuracy = (y_pred == y_test).mean()
bge_cv_mean = cv_scores.mean()
bge_cv_std = cv_scores.std()
bge_abstention = abstained.sum() / len(abstained)

print(f"{'Métrica':<30s} {'TF-IDF':>12s} {'BGE-M3':>12s} {'Δ':>12s}")
print("-" * 70)
print(f"{'Accuracy (sin abstention)':<30s} {baseline_accuracy:>12.3f} {bge_accuracy:>12.3f} {bge_accuracy-baseline_accuracy:>+12.3f}")
print(f"{'CV mean':<30s} {baseline_cv_mean:>12.3f} {bge_cv_mean:>12.3f} {bge_cv_mean-baseline_cv_mean:>+12.3f}")
print(f"{'CV std':<30s} {baseline_cv_std:>12.3f} {bge_cv_std:>12.3f} {bge_cv_std-baseline_cv_std:>+12.3f}")
print(f"{'Abstention rate':<30s} {baseline_abstention:>12.3f} {bge_abstention:>12.3f} {bge_abstention-baseline_abstention:>+12.3f}")
print()

# ===== VEREDICTO =====
print("="*70)
print("VEREDICTO")
print("="*70)
print()

improvement = bge_accuracy - baseline_accuracy

if improvement >= 0.05:
    verdict = "✅ BGE-M3 GANA - Mejora significativa (+5% o más)"
elif improvement >= 0.02:
    verdict = "⚠️ BGE-M3 MARGINAL - Mejora pequeña (+2-5%)"
elif improvement >= -0.02:
    verdict = "⚪ EMPATE - Diferencia no significativa"
else:
    verdict = "❌ TF-IDF GANA - BGE-M3 no mejora"

print(verdict)
print()
print(f"Mejora absoluta: {improvement:+.1%}")
print(f"Mejora relativa: {(improvement/baseline_accuracy)*100:+.1f}%")
print()

# ===== MÉTRICAS DE RENDIMIENTO =====
print("="*70)
print("MÉTRICAS DE RENDIMIENTO")
print("="*70)
print()

total_embed_time = embed_train_time + embed_test_time
avg_embed_time_ms = (total_embed_time / (len(X_train) + len(X_test))) * 1000

print(f"Carga del modelo:     {load_time:.2f}s (una vez)")
print(f"Embedding promedio:   {avg_embed_time_ms:.1f}ms por frase")
print(f"Entrenamiento:        {train_time:.2f}s")
print(f"Predicción (LogReg):  ~0.1ms por frase")
print()

print("="*70)
print("✅ COMPARACIÓN COMPLETADA")
print("="*70)
