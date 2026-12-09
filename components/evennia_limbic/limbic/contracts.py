"""Small immutable inputs for the database-independent decision core."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    key: str
    features: tuple[tuple[str, int], ...] = ()
    relationships: tuple[tuple[str, int], ...] = ()
    cost: int = 0
    goal: int = 0
    affect: int = 0
    preferences: tuple[tuple[str, int], ...] = ()


@dataclass(frozen=True)
class Contribution:
    category: str
    rule: str
    value: int
    reason: str


@dataclass(frozen=True)
class Evaluation:
    key: str
    score: int
    contributions: tuple[Contribution, ...]


@dataclass(frozen=True)
class Resolution:
    outcome: str
    candidate: str | None
    probability: float | None = None


class LimbicError(ValueError):
    """Invalid configuration or a stale psychological decision."""
