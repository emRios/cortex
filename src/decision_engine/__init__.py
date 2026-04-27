"""Decision Engine — motor de reglas de negocio determinístico."""
from .engine import DecisionEngine, DecisionResult, SessionContext, KnowledgeStore
from .adapter import DecisionEngineAdapter, AdapterResult

__all__ = [
    "DecisionEngine",
    "DecisionResult",
    "SessionContext",
    "KnowledgeStore",
    "DecisionEngineAdapter",
    "AdapterResult",
]
