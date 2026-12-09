from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def _bounded(value: Any, maximum: int) -> str:
    return str(value or "").strip()[:maximum]


@dataclass(frozen=True, slots=True)
class MemoryAddress:
    game_uid: str
    epoch_uid: str
    owner_type: str
    owner_uid: str
    backend: str

    def __post_init__(self):
        values = {
            "game_uid": self.game_uid,
            "epoch_uid": self.epoch_uid,
            "owner_type": self.owner_type,
            "owner_uid": self.owner_uid,
            "backend": self.backend,
        }
        for name, value in values.items():
            if not _bounded(value, 255):
                raise ValueError(f"MemoryAddress.{name} is required")


@dataclass(frozen=True, slots=True)
class MemoryEpisode:
    document_id: str
    text: str
    occurred_at: datetime
    evidence_refs: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not _bounded(self.document_id, 160):
            raise ValueError("MemoryEpisode.document_id is required")
        if not _bounded(self.text, 20000):
            raise ValueError("MemoryEpisode.text is required")
        if self.occurred_at.tzinfo is None:
            raise ValueError("MemoryEpisode.occurred_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class MemoryReceipt:
    backend: str
    external_document_id: str
    external_operation_id: str
    status: str
    trace: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class MemoryQuery:
    text: str
    query_timestamp: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    memory_types: tuple[str, ...] = ("world", "experience", "observation")
    budget: str = "low"
    max_tokens: int = 800
    top_k: int = 6
    tags: tuple[str, ...] = ()

    def __post_init__(self):
        if not _bounded(self.text, 4000):
            raise ValueError("MemoryQuery.text is required")
        if self.query_timestamp.tzinfo is None:
            raise ValueError("MemoryQuery.query_timestamp must be timezone-aware")
        if self.budget not in {"low", "mid", "high"}:
            raise ValueError("MemoryQuery.budget must be low, mid, or high")
        if not 1 <= int(self.max_tokens) <= 4000:
            raise ValueError("MemoryQuery.max_tokens is outside the supported range")
        if not 1 <= int(self.top_k) <= 50:
            raise ValueError("MemoryQuery.top_k is outside the supported range")


@dataclass(frozen=True, slots=True)
class MemoryHit:
    backend: str
    external_memory_id: str
    text: str
    memory_type: str
    score: float | None = None
    occurred_at: str = ""
    evidence_refs: tuple[str, ...] = ()
    trace: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RecallResult:
    backend: str
    hits: tuple[MemoryHit, ...] = ()
    trace: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HealthResult:
    backend: str
    healthy: bool
    status: str
    detail: str = ""
    trace: dict[str, Any] = field(default_factory=dict)
