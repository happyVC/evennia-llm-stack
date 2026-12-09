from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class ParamSpec:
    name: str
    type: str = "text"
    role: str = ""
    required: bool = False
    resolver: str = "literal"
    default: Any = None


@dataclass(frozen=True, slots=True)
class ScoringSpec:
    base: float = 0.1
    need_weights: dict[str, float] = field(default_factory=dict)
    trait_weights: dict[str, float] = field(default_factory=dict)
    affordances: tuple[str, ...] = ()
    require_affordance: bool = False


@dataclass(frozen=True, slots=True)
class ExecutionSpec:
    kind: str
    command: str = ""
    activity_key: str = ""
    target_param: str = ""
    note_param: str = ""


@dataclass(frozen=True, slots=True)
class ActionSpec:
    id: str
    label: str
    tags: tuple[str, ...] = ()
    params: tuple[ParamSpec, ...] = ()
    scoring: ScoringSpec = field(default_factory=ScoringSpec)
    execution: ExecutionSpec = field(default_factory=lambda: ExecutionSpec(kind="command", command="look"))
    effects: dict[str, float] = field(default_factory=dict)
    cooldown_seconds: int = 0
    llm_editable: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolvedAction:
    spec: ActionSpec
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ActionScore:
    action_id: str
    label: str
    score: float
    ok: bool = True
    reason: str = ""
    command: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "label": self.label,
            "score": round(float(self.score), 4),
            "ok": bool(self.ok),
            "reason": self.reason,
            "command": self.command,
        }

