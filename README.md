# Cortex

Intelligence layer para **GoldenBridge**. Unifica tres componentes que antes vivían en repos separados:

- **`src/intent_router/`** — clasificador TF-IDF + BGE-M3 + LogReg con abstención.
- **`src/decision_engine/`** — motor de reglas determinístico (fast path + LLM acotado).
- **`src/rag/`** — retrieval augmented generation (stub, por implementar).

## Estructura

```
src/       → código de producción (intent_router, decision_engine, rag)
tests/     → unit + integration por componente + stress + legacy
experiments/ → scripts de exploración y tuning (no forman parte del build)
scripts/   → train.py, evaluate.py
db/        → schema + seeds SQL del decision engine
data/      → CSVs de utterances para entrenar el intent router
models/    → artefactos entrenados (joblib / ONNX)
docs/      → contexto, prompts y YAMLs de campaña
examples/  → casos de uso documentados
```

## Setup

```bash
python -m venv .venv
source .venv/bin/activate          # o .venv\Scripts\activate en Windows
pip install -r requirements.txt
cp .env.example .env               # completar credenciales DB
```

## Correr tests

```bash
# Decision engine
pytest tests/decision_engine -v

# Intent router
pytest tests/intent_router -v

# Stress
pytest tests/stress -v
```

## Deploy al servidor

```bash
rsync -av --exclude '.venv' --exclude '__pycache__' \
    ./ eraxiom@16.58.43.143:~/cortex/
```

El modelo ONNX vive fuera del repo, en `/opt/models/bge-m3-onnx/` en el servidor.
