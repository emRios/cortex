"""intent_router_lite: clasificador de opción cerrada sin modelo.

Alternativa determinista a `intent_router` para campañas de respuesta cerrada
(encuestas, confirmaciones). Contrato de salida espejo de `RouterResult`.
"""
from intent_router_lite.bootstrap import build_state_archetypes
from intent_router_lite.classifier import (
    Archetype,
    LiteClassificationContext,
    LiteClassifier,
    LiteResult,
    infer_archetype,
)
from intent_router_lite.extraction import (
    build_extracted,
    map_enum_value,
    match_choice,
)
from intent_router_lite.lexicon import (
    BASE_LEXICON,
    CompiledCampaignLexicon,
    CompiledPhrase,
    compile_lexicon,
    normalize,
)
from intent_router_lite.registry import LexiconCacheKey, LexiconRegistry

__all__ = [
    "Archetype",
    "BASE_LEXICON",
    "CompiledCampaignLexicon",
    "CompiledPhrase",
    "LexiconCacheKey",
    "LexiconRegistry",
    "LiteClassificationContext",
    "LiteClassifier",
    "LiteResult",
    "build_extracted",
    "build_state_archetypes",
    "compile_lexicon",
    "infer_archetype",
    "map_enum_value",
    "match_choice",
    "normalize",
]
