# PROMPT: Extraer Intent Router a proyecto standalone

## CONTEXTO
Tengo un proyecto en:
```
C:\Users\GESTION\Documents\proyectos\desicion engine\rule engine\
```

Contiene dos cosas mezcladas:
1. **Decision Engine** — motor de reglas de negocio (NO tocar)
2. **Intent Router** — clasificador de intents (extraer)

Ya creé la carpeta destino:
```
C:\Users\GESTION\Documents\proyectos\desicion engine\intent_router\
```

## TAREA
Copia todos los archivos relacionados con Intent Router desde `rule engine/` hacia `intent_router/`, organizándolos en la estructura correcta.

## MAPA DE COPIA (origen → destino)

### Módulos del clasificador
```
rule engine/src/intent_router/__init__.py      → intent_router/src/intent_router/__init__.py
rule engine/src/intent_router/config.py        → intent_router/src/intent_router/config.py
rule engine/src/intent_router/schemas.py       → intent_router/src/intent_router/schemas.py
rule engine/src/intent_router/embedder.py      → intent_router/src/intent_router/embedder.py
rule engine/src/intent_router/features.py      → intent_router/src/intent_router/features.py
rule engine/src/intent_router/abstention.py    → intent_router/src/intent_router/abstention.py
rule engine/src/intent_router/classifier.py    → intent_router/src/intent_router/classifier.py
```

### Scripts
```
rule engine/scripts/train_intent_router.py     → intent_router/scripts/train.py
rule engine/scripts/evaluate_intent_router.py  → intent_router/scripts/evaluate.py
```

### Tests unitarios
```
rule engine/tests/unit/conftest.py             → intent_router/tests/unit/conftest.py
rule engine/tests/unit/test_config.py          → intent_router/tests/unit/test_config.py
rule engine/tests/unit/test_schemas.py         → intent_router/tests/unit/test_schemas.py
rule engine/tests/unit/test_abstention.py      → intent_router/tests/unit/test_abstention.py
rule engine/tests/unit/test_embedder.py        → intent_router/tests/unit/test_embedder.py
rule engine/tests/unit/test_features.py        → intent_router/tests/unit/test_features.py
rule engine/tests/unit/test_classifier.py      → intent_router/tests/unit/test_classifier.py
```

### Test de integración
```
rule engine/tests/integration/test_intent_router_e2e.py → intent_router/tests/integration/test_e2e.py
```

### Experiments (scripts históricos)
```
rule engine/experiments/test_hybrid_tfidf_bge.py        → intent_router/experiments/test_hybrid_tfidf_bge.py
rule engine/experiments/test_abstention_tuning.py       → intent_router/experiments/test_abstention_tuning.py
rule engine/experiments/test_expansion_promesa_pago.py  → intent_router/experiments/test_expansion_promesa_pago.py
rule engine/experiments/results_abstention_tuning.json  → intent_router/experiments/results_abstention_tuning.json
rule engine/experiments/results_expansion_pp.json       → intent_router/experiments/results_expansion_pp.json
```

### Experiments legacy
```
rule engine/experiments/legacy/test_intent_classifier.py       → intent_router/experiments/legacy/test_intent_classifier.py
rule engine/experiments/legacy/test_semantic_router_bge_m3.py  → intent_router/experiments/legacy/test_semantic_router_bge_m3.py
rule engine/experiments/legacy/test_similarity.py              → intent_router/experiments/legacy/test_similarity.py
rule engine/experiments/legacy/test_similarity_bge_m3.py       → intent_router/experiments/legacy/test_similarity_bge_m3.py
```

### Data
```
rule engine/data/utterances_bam_mora30.csv     → intent_router/data/utterances_bam_mora30.csv
```

## ARCHIVOS NUEVOS A GENERAR (no existen todavía)

Solo estos 5 archivos. El resto es copia:

### requirements.txt
```
scikit-learn>=1.3
pandas>=2.0
numpy>=1.24
scipy>=1.10
onnxruntime>=1.16
transformers>=4.30
joblib>=1.3
```

### pyproject.toml
- name: intent-router
- version: 0.1.0
- python_requires: >=3.9
- Configurar pytest para tests/

### README.md
- Nombre del proyecto
- Stack: TF-IDF + BGE-M3 + LogReg + abstention
- Cómo entrenar: `python scripts/train.py`
- Cómo evaluar: `python scripts/evaluate.py`
- Cómo correr tests: `pytest tests/unit/`
- Estructura del proyecto

### .gitignore
- __pycache__/, *.pyc, .env, models/*.joblib, *.onnx

### models/.gitkeep
- Archivo vacío (la carpeta se llena al entrenar)

## ESTRUCTURA FINAL ESPERADA

```
intent_router/
├── src/
│   └── intent_router/
│       ├── __init__.py
│       ├── config.py
│       ├── schemas.py
│       ├── embedder.py
│       ├── features.py
│       ├── abstention.py
│       └── classifier.py
├── data/
│   └── utterances_bam_mora30.csv
├── models/
│   └── .gitkeep
├── scripts/
│   ├── train.py
│   └── evaluate.py
├── experiments/
│   ├── test_hybrid_tfidf_bge.py
│   ├── test_abstention_tuning.py
│   ├── test_expansion_promesa_pago.py
│   ├── results_abstention_tuning.json
│   ├── results_expansion_pp.json
│   └── legacy/
│       ├── test_intent_classifier.py
│       ├── test_semantic_router_bge_m3.py
│       ├── test_similarity.py
│       └── test_similarity_bge_m3.py
├── tests/
│   ├── unit/
│   │   ├── conftest.py
│   │   ├── test_config.py
│   │   ├── test_schemas.py
│   │   ├── test_abstention.py
│   │   ├── test_embedder.py
│   │   ├── test_features.py
│   │   └── test_classifier.py
│   └── integration/
│       └── test_e2e.py
├── requirements.txt
├── pyproject.toml
├── README.md
└── .gitignore
```

## NO TOCAR (se quedan en rule engine/)
- src/engine.py
- src/adapter.py
- src/decision_engine/adapter.py
- tests/test_engine.py, test_adapter.py, test_db_integration.py, test_stress*.py, etc.
- db/, docs/, examples/
- Nada del Decision Engine

## INFO DEL SERVIDOR
- Ubuntu 22.04, Python 3.9+
- Sin PyTorch — solo ONNX Runtime
- Modelo BGE-M3 ONNX en /opt/models/bge-m3-onnx/
