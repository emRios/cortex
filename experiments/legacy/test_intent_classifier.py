#!/usr/bin/env python3
# ============================================================================
# LEGACY — no mantenido. Superado por el pipeline híbrido en experiments/.
# Se conserva como evidencia del proceso de experimentación.
# ============================================================================
"""
Test del clasificador de intents para BAM mora30
Baseline: TF-IDF + Logistic Regression
"""

import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion
from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import train_test_split, cross_val_score
import warnings
warnings.filterwarnings('ignore')

# ===== CONFIGURACIÓN =====
CSV_PATH = "utterances_bam_mora30.csv"
TEST_SIZE = 0.2
RANDOM_STATE = 42

# ===== CARGA DE DATOS =====
print("="*60)
print("CLASIFICADOR DE INTENTS - BAM MORA30")
print("="*60)
print()

df = pd.read_csv(CSV_PATH)
print(f"✅ Dataset cargado: {len(df)} ejemplos")
print()

# Distribución por intent
print("📊 Distribución de intents:")
print(df['intent'].value_counts())
print()

# ===== VECTORIZACIÓN =====
print("🔧 Configurando vectorizadores...")

# Word-level TF-IDF (1,2)-grams
word_vectorizer = TfidfVectorizer(
    ngram_range=(1, 2),
    max_features=2000,
    min_df=2,              # Ignora términos raros
    max_df=0.8,            # Ignora stopwords implícitos
    sublinear_tf=True,     # log(tf) suaviza pesos
    strip_accents='unicode',
    lowercase=True
)

# Char-level TF-IDF (3,5)-grams - captura errores STT
char_vectorizer = TfidfVectorizer(
    analyzer='char',
    ngram_range=(3, 5),
    max_features=1000,
    min_df=2,
    sublinear_tf=True
)

# Combinar features
vectorizer = FeatureUnion([
    ('word_tfidf', word_vectorizer),
    ('char_tfidf', char_vectorizer)
])

# ===== TRAIN/TEST SPLIT =====
X_train, X_test, y_train, y_test = train_test_split(
    df['text'], 
    df['intent'],
    test_size=TEST_SIZE,
    stratify=df['intent'],
    random_state=RANDOM_STATE
)

print(f"📦 Train: {len(X_train)} | Test: {len(X_test)}")
print()

# ===== VECTORIZAR =====
print("🔄 Vectorizando textos...")
X_train_vec = vectorizer.fit_transform(X_train)
X_test_vec = vectorizer.transform(X_test)

print(f"✅ Features: {X_train_vec.shape[1]} dimensiones")
print()

# ===== ENTRENAR MODELO =====
print("🎯 Entrenando Logistic Regression...")

model = LogisticRegression(
    C=1.0,                    # Regularización moderada
    class_weight='balanced',  # Compensa desbalance
    max_iter=500,
    solver='lbfgs',
    random_state=RANDOM_STATE
)

model.fit(X_train_vec, y_train)
print("✅ Modelo entrenado")
print()

# ===== EVALUACIÓN SIN ABSTENTION =====
print("="*60)
print("EVALUACIÓN - SIN ABSTENTION")
print("="*60)
print()

y_pred = model.predict(X_test_vec)
print(classification_report(y_test, y_pred, zero_division=0))

# ===== ABSTENTION =====
def predict_with_abstention(model, X, threshold=0.6, margin=0.2):
    """
    Abstención basada en:
    1. Probabilidad máxima < threshold
    2. Margen entre top1 y top2 < margin
    """
    probs = model.predict_proba(X)
    preds = model.predict(X)
    
    max_probs = probs.max(axis=1)
    
    # Margen entre top1 y top2
    top2_probs = np.partition(probs, -2, axis=1)[:, -2:]
    margins = top2_probs[:, 1] - top2_probs[:, 0]
    
    # Marca casos para abstención
    abstain = (max_probs < threshold) | (margins < margin)
    
    # Para casos abstained, forzar 'unknown'
    preds_with_abstention = preds.copy()
    preds_with_abstention[abstain] = 'unknown'
    
    return preds_with_abstention, max_probs, abstain

# ===== EVALUACIÓN CON ABSTENTION =====
print("="*60)
print("EVALUACIÓN - CON ABSTENTION (threshold=0.6, margin=0.2)")
print("="*60)
print()

y_pred_abs, probs, abstained = predict_with_abstention(
    model, X_test_vec,
    threshold=0.6,
    margin=0.2
)

print(f"🔍 Abstained: {abstained.sum()} / {len(abstained)} ({abstained.sum()/len(abstained)*100:.1f}%)")
print()
print(classification_report(y_test, y_pred_abs, zero_division=0))

# ===== CONFUSION MATRIX =====
print("="*60)
print("MATRIZ DE CONFUSIÓN (top 5 confusiones)")
print("="*60)
print()

cm = confusion_matrix(y_test, y_pred_abs)
intents = sorted(df['intent'].unique())

# Encontrar top confusiones (excluyendo diagonal)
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
print("="*60)
print("CROSS-VALIDATION (5 folds) - usando train set")
print("="*60)
print()

cv_scores = cross_val_score(
    model, X_train_vec, y_train, 
    cv=5, 
    scoring='accuracy'
)

print(f"Accuracy por fold: {cv_scores}")
print(f"Media: {cv_scores.mean():.3f} (+/- {cv_scores.std() * 2:.3f})")
print()

# ===== PREDICCIONES EJEMPLO =====
print("="*60)
print("PREDICCIONES EN FRASES NUEVAS")
print("="*60)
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

X_new = vectorizer.transform(test_phrases)
preds_new, probs_new, abs_new = predict_with_abstention(
    model, X_new,
    threshold=0.6,
    margin=0.2
)

for text, pred, prob, abstain in zip(test_phrases, preds_new, probs_new, abs_new):
    flag = " [ABSTAIN]" if abstain else ""
    print(f"{text:35s} → {pred:25s} (p={prob:.3f}){flag}")

print()
print("="*60)
print("✅ PRUEBA COMPLETADA")
print("="*60)
