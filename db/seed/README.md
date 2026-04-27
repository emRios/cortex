# Seed Data — Decision Engine v2

## Orden de carga

Los seeds deben cargarse en orden numérico:

```bash
psql decision_engine < db/seed/001_products.sql
psql decision_engine < db/seed/002_campaigns.sql
psql decision_engine < db/seed/003_bam_mora30.sql
psql decision_engine < db/seed/004_cobranza_q2.sql  # si aplica
```

## Archivos

| Archivo | Descripción |
|---------|-------------|
| `003_bam_mora30.sql` | Reglas campaña BAM mora30 |
| `004_cobranza_q2.sql` | Reglas campaña cobranza Q2 |

## Notas

- Los seeds de `001_products.sql` y `002_campaigns.sql` son placeholders para datos base compartidos.
- Cada campaña tiene su propio seed file numerado a partir del 003.
