# Estructura de Proyecto: Decision Engine (Rule Engine)

## Organización recomendada para C:\Users\GESTION\Documents\proyectos\decision engine\rule_engine

```
rule_engine/
│
├── README.md                           # Documentación del proyecto
├── ARCHITECTURE.md                     # Decisiones arquitectónicas
├── requirements.txt                    # Dependencias Python
├── conftest.py                         # Configuración pytest
│
├── src/                                # Código fuente
│   ├── __init__.py
│   ├── engine.py                       # Core: KnowledgeStore, DecisionEngine
│   ├── adapter.py                      # Boundary canónico con GoldenBridge
│   ├── models.py                       # (opcional) Dataclasses en archivo separado
│   └── utils.py                        # (opcional) Funciones helper
│
├── db/                                 # Base de datos
│   ├── schema/
│   │   ├── 001_initial.sql             # Schema PostgreSQL v2
│   │   ├── 002_migrations.sql          # (futuro) Migraciones
│   │   └── README.md                   # Instrucciones de deploy
│   │
│   └── seed/
│       ├── 001_products.sql            # Datos de base: productos compartidos
│       ├── 002_campaigns.sql           # Definiciones de campaña
│       ├── 003_bam_mora30.sql          # Reglas BAM mora30
│       ├── 004_campaigns_future.sql    # (placeholder) Próximas campañas
│       └── README.md                   # Cómo cargar el seed
│
├── tests/                              # Tests
│   ├── __init__.py
│   ├── test_engine.py                  # 24 tests unitarios
│   ├── test_integration.py             # (futuro) Tests de integración con GoldenBridge
│   ├── test_conditions.py              # (opcional) Tests específicos de evaluación
│   ├── test_safe_compute.py            # (opcional) Tests del parser aritmético
│   ├── fixtures/
│   │   ├── __init__.py
│   │   ├── campaigns.py                # Fixtures de campañas
│   │   ├── rules.py                    # Fixtures de reglas
│   │   └── contexts.py                 # Fixtures de contextos
│   └── conftest.py                     # Configuración de tests
│
├── docs/                               # Documentación
│   ├── YAML_CONTRACT.md                # Especificación del contrato response_schema del YAML
│   ├── DATAFLOW.md                     # Flujo de datos turno a turno
│   ├── DECISION_ENGINE_V2.md           # Cambios v1 → v2
│   ├── TROUBLESHOOTING.md              # Problemas comunes y soluciones
│   └── EXAMPLES.md                     # Ejemplos de reglas reales
│
├── examples/                           # Ejemplos de uso
│   ├── basic_resolve.py                # Ejemplo: resolve() básico
│   ├── load_from_db.py                 # Ejemplo: cargar desde PostgreSQL
│   ├── hot_reload.py                   # Ejemplo: recargar conocimiento
│   └── goldenbrige_integration.py      # Ejemplo: cómo llamar desde GoldenBridge
│
├── scripts/                            # Scripts de operaciones
│   ├── deploy_db.sh                    # Script: deploy schema + seed
│   ├── test_all.sh                     # Script: ejecutar todos los tests
│   ├── benchmark.py                    # Script: medir latencia
│   └── validate_yaml.py                # (futuro) Script: validar YAML de campaña
│
└── .env.example                        # Variables de entorno (template)
```

---

## Cómo estructurar el código actual en esta carpeta

### 1. Crear directorios

```bash
cd C:\Users\GESTION\Documents\proyectos\decision engine\rule_engine

mkdir src db\schema db\seed tests\fixtures docs examples scripts
```

### 2. Mover archivos

```bash
# Código fuente
mv engine.py → src/engine.py
mv adapter.py → src/adapter.py

# Base de datos
mv 001_schema.sql → db/schema/001_initial.sql
mv 002_seed_bam_mora30.sql → db/seed/003_bam_mora30.sql

# Tests
mv test_engine.py → tests/test_engine.py
```

### 3. Crear archivos base faltantes

```
src/__init__.py           # (vacío o con __all__ = ["DecisionEngine", "KnowledgeStore"])
tests/__init__.py         # (vacío)
tests/conftest.py         # (configuración de pytest)
docs/ARCHITECTURE.md      # (documentación)
db/schema/README.md       # (instrucciones de deploy)
db/seed/README.md         # (instrucciones de carga)
requirements.txt          # (dependencias)
README.md                 # (descripción general)
```

---

## Contenido de archivos base

### requirements.txt

```
psycopg2-binary==2.9.9      # PostgreSQL adapter
pytest==7.4.3               # Testing framework
pytest-asyncio==0.21.1      # Async test support (para Fase 2)
pytest-cov==4.1.0           # Coverage reporting
python-dotenv==1.0.0        # Environment variables
```

### src/__init__.py

```python
from src.engine import DecisionEngine, KnowledgeStore, SessionContext, DecisionResult
from src.adapter import DecisionEngineAdapter, AdapterResult

__all__ = [
    "DecisionEngine",
    "KnowledgeStore",
    "SessionContext",
    "DecisionResult",
    "DecisionEngineAdapter",
    "AdapterResult",
]
```

### .env.example

```
# PostgreSQL
DATABASE_URL=postgresql://user:password@localhost:5432/decision_engine
DB_POOL_SIZE=10

# Decision Engine
DECISION_ENGINE_ENABLED=true
DECISION_ENGINE_TIMEOUT_MS=2000

# Logging
LOG_LEVEL=INFO
LOG_FILE=logs/decision_engine.log

# Testing
TEST_DATABASE_URL=postgresql://user:password@localhost:5432/decision_engine_test
```

### README.md (raíz)

```markdown
# Decision Engine v2 — Cobranza/Ventas Voice AI

Motor de decisiones con conocimiento centralizado para campañas conversacionales de voz.

Parte de **GoldenBridge**: servidor de agente de voz en tiempo real.

## Características

- **80-85% fast path**: Turnos determinísticos resueltos sin LLM (~200ms)
- **Conocimiento centralizado**: Reglas en PostgreSQL, cargadas en memoria
- **Alineado con YAML**: Las transiciones `@decision_engine` del YAML usan el engine
- **Seguro**: Sin eval(), parser aritmético validado
- **Rápido**: 1000 resolves en <1ms
- **Auditable**: Trace completo por turno (qué regla, qué template, latencia)

## Quick Start

```python
from src import DecisionEngine, KnowledgeStore, SessionContext

# Inicializar
store = KnowledgeStore()
store.load_from_db(db_conn)
engine = DecisionEngine(store)

# Resolver
ctx = SessionContext(
    campaign_id="bam_mora30",
    state="ESCUCHA_CLIENTE",
    intent="acepta_pagar",
    intent_confidence=0.95,
    days_past_due=10,
    outstanding_balance=1200,
    segment="A",
    ...
)

result = engine.resolve(ctx)

if result.needs_llm:
    # LLM acotado con strategy_prompt
    response = llm.generate(strategy=result.strategy_prompt)
else:
    # Fast path: respuesta directa
    response = result.script_override
```

## Estructura

- `src/` — Código core
- `db/` — Schema y seed PostgreSQL
- `tests/` — Suite de 24 tests
- `docs/` — Documentación
- `examples/` — Ejemplos de uso
- `scripts/` — Utilidades operacionales

## Tests

```bash
pytest tests/ -v                    # Todos los tests
pytest tests/test_engine.py -v      # Solo core
pytest tests/ --cov=src             # Con coverage
```

## Documentación

- [Arquitectura](docs/ARCHITECTURE.md)
- [Contrato YAML](docs/YAML_CONTRACT.md)
- [Dataflow](docs/DATAFLOW.md)
- [Ejemplos](docs/EXAMPLES.md)

## Stack

- Python 3.10+
- PostgreSQL 13+
- Qwen 3.5-27B (LLM)
- Steno (STT)
- Ursula (TTS)

## Roadmap

- **Fase 1** ✅ MVP con v2
- **Fase 2** — Multi-campaña, hot-reload, cobertura dashboard
- **Fase 3** — LLM optimizado (TTFT, prefix caching)
- **Fase 4** — RAG para documentos extensos
- **Fase 5+** — Feedback loop, especulative router, A/B testing
```

### db/schema/README.md

```markdown
# PostgreSQL Schema — Decision Engine v2

## Deploy

1. Crear base de datos:
```bash
createdb decision_engine
```

2. Ejecutar schema:
```bash
psql decision_engine < db/schema/001_initial.sql
```

3. Cargar seed:
```bash
psql decision_engine < db/seed/001_products.sql
psql decision_engine < db/seed/002_campaigns.sql
psql decision_engine < db/seed/003_bam_mora30.sql
```

## Estructura

- `products` — Datos de producto compartidos
- `campaigns` — Definiciones de campaña
- `decision_rules` — Núcleo del engine (campaign, state, intent) → acción
- `response_templates` — Variantes de templates por regla
- `objection_handlers` — Manejo de objeciones reutilizable
- `decision_log` — Auditoría de decisiones
- `campaign_coverage` — Vista: cobertura fast_path por día

## Índices

- `idx_rules_lookup` en `decision_rules(campaign_id, state, intent)` — Critical
- `idx_rules_campaign` en `decision_rules(campaign_id)` — Hot reload
- `idx_log_campaign_time` en `decision_log(campaign_id, created_at)` — Analytics

## Hot Reload

```sql
-- Recargar una campaña completa sin afectar otras
SELECT * FROM decision_rules 
WHERE campaign_id = 'bam_mora30' AND enabled = TRUE;
```

Luego en Python:
```python
store.load_from_db(db_conn)  # Recarga en memoria
```
```

---

## Cómo empezar hoy

1. **Descarga los archivos v2** desde `/mnt/user-data/outputs/rule_engine/`
2. **Crea la estructura de carpetas** según el layout de arriba
3. **Mueve los archivos** (engine.py → src/, etc.)
4. **Crea los archivos base** (README.md, requirements.txt, etc.)
5. **Instala dependencias**: `pip install -r requirements.txt`
6. **Ejecuta tests**: `pytest tests/ -v` — deben pasar 24
7. **Documenta tu setup**: README + ARCHITECTURE

---

## Checklist para pasar a producción (Fase 2)

- [ ] Tests de integración async con GoldenBridge
- [ ] Load test: 100+ RPS en resolve()
- [ ] Backup y recovery de PostgreSQL
- [ ] Logging estructurado (JSON)
- [ ] Métricas: decisiones/seg, % fast_path, latencia p50/p99
- [ ] Alertas: si % fast_path cae <70%
- [ ] Rollback plan para cambios de reglas
- [ ] Documentación de runbooks (qué hacer si...)
