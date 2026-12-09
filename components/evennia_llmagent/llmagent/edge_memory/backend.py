from __future__ import annotations

from importlib import import_module
from typing import Protocol, runtime_checkable

from django.conf import settings

from .types import HealthResult, MemoryEpisode, MemoryQuery, MemoryReceipt, RecallResult


class MemoryBackendError(RuntimeError):
    pass


class MemoryBackendConfigurationError(MemoryBackendError):
    pass


@runtime_checkable
class MemoryBackend(Protocol):
    key: str

    def retain(self, space, episode: MemoryEpisode, *, operation_id: str):
        ...

    def recall(self, space, query: MemoryQuery):
        ...

    def health(self):
        ...

    def operation(self, space, operation_id: str):
        ...

    def seal(self, space):
        ...


DEFAULT_BACKENDS = {
    "hindsight": "llmagent.edge_memory.hindsight.HindsightBackend",
}


def get_backend(key: str | None = None) -> MemoryBackend:
    backend_key = str(
        key or getattr(settings, "LLMAGENT_MEMORY_BACKEND", "hindsight")
    ).strip().lower()
    configured = dict(
        getattr(settings, "LLMAGENT_MEMORY_BACKENDS", {}) or {}
    )
    dotted = configured.get(backend_key) or DEFAULT_BACKENDS.get(backend_key)
    if not dotted:
        raise MemoryBackendConfigurationError(
            f"Unknown edge-memory backend: {backend_key or '<empty>'}"
        )
    module_name, attr_name = str(dotted).rsplit(".", 1)
    backend_type = getattr(import_module(module_name), attr_name)
    backend = backend_type()
    required = ("retain", "recall", "health", "operation", "seal")
    if any(not callable(getattr(backend, name, None)) for name in required):
        raise MemoryBackendConfigurationError(
            f"Edge-memory backend {backend_key} does not implement the backend contract"
        )
    return backend
