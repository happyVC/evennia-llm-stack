from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DispatchEnvelope:
    purpose: str = ""
    work_class: str = ""
    parallel_group: str = "default"
    provider_key: str = "default"
    priority: int = 100
    deadline_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class ParallelGroupConfig:
    max_in_flight: int
    max_queue: int
    queue_timeout: float
