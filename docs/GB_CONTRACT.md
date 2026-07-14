# GoldenBridge - Contrato operativo para Coordinator (fase actual)

**Fecha de alineacion:** 2026-04-29  
**Estado:** Canonico para la fase actual acordada.

## 1) Objetivo

Definir el contrato que Coordinator usa hoy contra Golden, manteniendo la semantica actual de Golden:

- `POST /campaigns` crea YAML activo.
- `PUT /campaigns/{name}` actualiza YAML activo.
- `POST /campaigns/{name}/validate` valida estructura del YAML actual.

## 2) Endpoints requeridos

## 2.1 GET /campaigns/{name}

Uso: verificar existencia previa de campana para decidir `POST` o `PUT`.

Respuesta esperada:

- `200`: existe
- `404`: no existe

## 2.2 POST /campaigns

Uso: crear campana cuando no existe.

Semantica:

- Si responde `200/201`, el YAML ya fue materializado en Golden.
- Si responde `4xx/5xx`, no hay exito de publish en Golden.

## 2.3 PUT /campaigns/{name}

Uso: actualizar campana cuando ya existe.

Semantica:

- Si responde `200`, el YAML ya fue actualizado en Golden.
- Si responde `4xx/5xx`, no hay exito de publish en Golden.

## 2.4 POST /campaigns/{name}/validate

Uso: validacion estructural del YAML en Golden.

Semantica:

- Si responde valido, Coordinator puede continuar al paso Cortex.
- Si responde invalido/error, Coordinator falla el intento hacia Lasik.

## 3) Regla de integracion con Coordinator

Coordinator no debe responder exito final a Lasik solo con Golden OK.

Debe:

1. Completar Golden (`POST/PUT` + `validate`).
2. Persistir estado intermedio.
3. Completar Cortex.
4. Responder exito final a Lasik solo si ambos estan OK.

## 4) Regla de falla acordada

Si Golden OK pero Cortex falla:

1. Coordinator responde error final a Lasik.
2. Lasik no activa campana.
3. Rollback aplica solo en Cortex para este acuerdo.
4. El YAML en Golden puede quedar materializado/actualizado.

## 5) Lo que no forma parte de este contrato en esta fase

No se exige en esta fase:

- `prepare`
- `sync_active`
- `abort_prepare`
- `rollback_artifact`
- staging de YAML en Golden

## 6) Invariantes

1. `200` de Golden significa materializacion del YAML.
2. `200` final del Coordinator significa exito integral Golden + Cortex.
3. Si Cortex falla, Lasik no activa campana.

