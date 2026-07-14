"""Helpers de bootstrap (Plano 2) para el clasificador lite.

La inferencia de arquetipo por estado ocurre AQUÍ, una vez, al cargar la
campaña — nunca en el turno (RUNTIME_TURN_PATH_BOUNDARY.md; CORTEX_ACUERDOS §3:
inyección de dependencias, no inspección de `transitions` en runtime). El
adapter recibe el mapa ya materializado y por turno solo hace un dict lookup.
"""
from __future__ import annotations

from typing import Any, Mapping

from intent_router_lite.classifier import Archetype, infer_archetype


def build_state_archetypes(flow: Mapping[str, Any]) -> dict[str, Archetype]:
    """Materializa `{estado: arquetipo}` desde el `flow` parseado del YAML.

    Fase 1 del enganche lite: solo estados donde el lite puede resolver la
    transición sin contradecir el acuerdo de consumo de GB
    ("`extract_fields` presente → clasificador no puede, LLM obligatorio",
    CORTEX_ACUERDOS §3). Por eso se EXCLUYEN:

    - estados terminales (no clasifican al cliente);
    - estados con `extract_fields` (extracción LLM obligatoria — cubre
      escala, sino, conformidad y comentario en las campañas ADMOSA);
    - estados cuyo arquetipo no es inferible (los atiende el camino heavy/LLM).

    En la práctica (motos_v1, taller_v3) quedan los estados de identidad y
    aceptación: SALUDO, ACLARACION_SALUDO, MOTIVO_LLAMADA, ACLARACION_MOTIVO.

    Args:
        flow: dict `flow` del YAML de campaña ya parseado (yaml.safe_load).

    Returns:
        Mapa estado → Archetype listo para inyectar al adapter.
    """
    result: dict[str, Archetype] = {}
    for state_name, state_body in flow.items():
        if not isinstance(state_body, dict):
            continue
        if state_body.get("is_terminal"):
            continue
        if state_body.get("extract_fields"):
            continue
        transitions = state_body.get("transitions") or {}
        archetype = infer_archetype(transitions.keys())
        if archetype is not None:
            result[state_name] = archetype
    return result
