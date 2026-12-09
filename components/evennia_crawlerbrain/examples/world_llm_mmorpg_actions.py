from __future__ import annotations

from crawlerbrain.actions.schema import ActionSpec, ExecutionSpec, ParamSpec, ScoringSpec


ACTIONS = (
    ActionSpec(
        id="social.chat",
        label="Chat with someone nearby",
        tags=("social", "command"),
        params=(
            ParamSpec(
                name="target",
                type="character",
                role="recipient",
                required=False,
                resolver="same_room",
            ),
        ),
        scoring=ScoringSpec(base=0.16, need_weights={"social": 1.4, "fun": 0.3}, trait_weights={"social": 0.8}),
        execution=ExecutionSpec(kind="command", command="say The common room is busy today."),
        effects={"social": 8, "fun": 2},
        cooldown_seconds=180,
    ),
)
