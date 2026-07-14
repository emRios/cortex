"""intent_router_lite: clasificador de opción cerrada sin modelo.

Alternativa determinista a `intent_router` para campañas de respuesta cerrada
(encuestas, confirmaciones). Contrato de salida espejo de `RouterResult`.
"""
from intent_router_lite.classifier import (
    Archetype,
    LiteClassifier,
    LiteResult,
    infer_archetype,
    normalize,
)

__all__ = [
    "Archetype",
    "LiteClassifier",
    "LiteResult",
    "infer_archetype",
    "normalize",
]
