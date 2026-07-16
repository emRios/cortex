"""Registry de léxicos compilados por campaña (diseño §7).

Caché a nivel proceso de `CompiledCampaignLexicon`, con identidad por
CONTENIDO: la key es `(campaign_id, schema_version, content_sha256)` — nunca
solo `campaign_id` (hallazgo 1: un republish produce un sha nuevo → entrada
nueva; las sesiones activas retienen su referencia al objeto viejo).

Lazy-compile: la compilación ocurre en la primera vista de una key
(`get_or_compile`), fuera del turn path en hits. `compile_lexicon` garantiza
cero I/O; el registry garantiza que NUNCA se llama en hit.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

from intent_router_lite.lexicon import CompiledCampaignLexicon, compile_lexicon


@dataclass(frozen=True)
class LexiconCacheKey:
    """Identidad inmutable del léxico compilado (diseño §4, hallazgo 1)."""
    campaign_id: str
    schema_version: int
    content_sha256: str


class LexiconRegistry:
    """Caché thread-safe de léxicos compilados, uno por proceso.

    Concurrencia (diseño §7): el hit lee sin compilar; el miss compila FUERA
    del lock (CPU-only, acotada) y publica con put_if_absent (`setdefault`
    bajo lock). Una doble compilación en carrera es benigna — ambos hilos
    producen el mismo value object inmutable y gana el primero en publicar;
    nunca se expone un objeto a medio construir.
    """

    def __init__(self) -> None:
        self._cache: dict[LexiconCacheKey, CompiledCampaignLexicon] = {}
        self._lock = threading.Lock()

    def get_or_compile(
        self,
        *,
        campaign_id: str,
        schema_version: int,
        content_sha256: str,
        raw_lexicon: dict | str | None,
    ) -> CompiledCampaignLexicon:
        key = LexiconCacheKey(campaign_id, schema_version, content_sha256)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        compiled = compile_lexicon(raw_lexicon, schema_version=schema_version)
        with self._lock:
            return self._cache.setdefault(key, compiled)
