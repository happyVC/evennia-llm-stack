from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class GoalTruth(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class GoalCheck:
    truth: GoalTruth
    evidence: str = ""
    facts: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GoalCandidate:
    key: str
    text: str
    checker_key: str
    checker_args: dict[str, Any] = field(default_factory=dict)
    motive_keys: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


class GoalChecker:
    """Read-only host seam for proving whether one current goal is true."""

    def check(self, *, npc, args: dict[str, Any]) -> GoalCheck:
        raise NotImplementedError
