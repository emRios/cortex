"""intent_router_lite: clasificador de opción cerrada sin modelo.

Alternativa determinista a `intent_router` para campañas de respuesta cerrada
(encuestas, confirmaciones). Contrato de salida espejo de `RouterResult`.
"""
from intent_router_lite.bootstrap import build_state_archetypes
from intent_router_lite.classifier import (
    Archetype,
    LiteClassifier,
    LiteResult,
    infer_archetype,
    normalize,
)
from intent_router_lite.extraction import (
    build_extracted,
    map_enum_value,
    match_choice,
)

__all__ = [
    "Archetype",
    "LiteClassifier",
    "LiteResult",
    "build_extracted",
    "build_state_archetypes",
    "infer_archetype",
    "map_enum_value",
    "match_choice",
    "normalize",
]
