"""V0.7 edge-memory control plane.

The public facade and dataclasses deliberately hide Hindsight client payloads
from Agency, Scene Authority, ContextEngine, and host-game code.
"""

from .facade import EdgeMemoryFacade, facade
from .types import (
    HealthResult,
    MemoryAddress,
    MemoryEpisode,
    MemoryHit,
    MemoryQuery,
    MemoryReceipt,
    RecallResult,
)

__all__ = [
    "EdgeMemoryFacade",
    "HealthResult",
    "MemoryAddress",
    "MemoryEpisode",
    "MemoryHit",
    "MemoryQuery",
    "MemoryReceipt",
    "RecallResult",
    "facade",
]
