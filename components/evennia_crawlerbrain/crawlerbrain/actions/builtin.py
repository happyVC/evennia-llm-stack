from __future__ import annotations

from .schema import ActionSpec, ExecutionSpec, ScoringSpec


ACTIONS = (
    ActionSpec(
        id="movement.wander",
        label="Wander",
        tags=("movement", "idle"),
        scoring=ScoringSpec(base=0.45, trait_weights={"curious": 0.4}, affordances=()),
        execution=ExecutionSpec(kind="command", command="$exit"),
        effects={"energy": -1, "fun": 1},
        cooldown_seconds=20,
    ),
    ActionSpec(
        id="idle.look",
        label="Look around",
        tags=("idle",),
        scoring=ScoringSpec(base=0.05),
        execution=ExecutionSpec(kind="command", command="look"),
        effects={"fun": 0.2},
        cooldown_seconds=10,
    ),
)

