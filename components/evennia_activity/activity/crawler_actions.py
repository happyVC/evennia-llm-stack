from __future__ import annotations

from crawlerbrain.actions.schema import ActionSpec, ExecutionSpec, ParamSpec, ScoringSpec


ACTIONS = (
    ActionSpec(
        id="needs.eat",
        label="Get a cafeteria meal",
        tags=("needs", "food", "activity"),
        scoring=ScoringSpec(base=0.22, need_weights={"hunger": 2.2}, affordances=("cafeteria",), require_affordance=True),
        execution=ExecutionSpec(kind="activity", activity_key="cafeteria_meal"),
        effects={"hunger": -35, "thirst": -5, "energy": 2},
        cooldown_seconds=600,
    ),
    ActionSpec(
        id="needs.drink",
        label="Get a drink",
        tags=("needs", "drink", "activity"),
        scoring=ScoringSpec(base=0.18, need_weights={"thirst": 2.4}, affordances=("cafeteria",), require_affordance=True),
        execution=ExecutionSpec(kind="activity", activity_key="cafeteria_meal"),
        effects={"thirst": -35, "hunger": -5},
        cooldown_seconds=480,
    ),
    ActionSpec(
        id="needs.sleep",
        label="Rest or sleep",
        tags=("needs", "rest", "activity"),
        scoring=ScoringSpec(base=0.2, need_weights={"energy": 2.8, "stress": 0.4}, trait_weights={"lazy": 0.5}),
        execution=ExecutionSpec(kind="activity", activity_key="rest"),
        effects={"energy": 55, "stress": -20, "hunger": 8, "thirst": 8},
        cooldown_seconds=1200,
    ),
    ActionSpec(
        id="activity.deliver_note",
        label="Deliver a note",
        tags=("activity", "errand", "work"),
        params=(
            ParamSpec(name="target", type="character", role="recipient", required=True, resolver="same_room_or_known"),
            ParamSpec(name="note", type="text", role="message", required=False, resolver="literal", default="routine errand"),
        ),
        scoring=ScoringSpec(
            base=0.28,
            need_weights={"duty": 1.2},
            trait_weights={"dutiful": 0.7},
            affordances=("note_source",),
            require_affordance=True,
        ),
        execution=ExecutionSpec(kind="activity", activity_key="deliver_note", target_param="target", note_param="note"),
        effects={"energy": -5, "social": 3, "duty": -10},
        cooldown_seconds=300,
    ),
    ActionSpec(
        id="activity.watch_door",
        label="Watch the entry",
        tags=("activity", "work", "guard"),
        scoring=ScoringSpec(base=0.18, need_weights={"duty": 0.8}, trait_weights={"dutiful": 0.5}),
        execution=ExecutionSpec(kind="activity", activity_key="watch_door"),
        effects={"energy": -3, "duty": -5},
        cooldown_seconds=240,
    ),
)
