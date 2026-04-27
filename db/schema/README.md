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
