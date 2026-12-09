from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ActivityDefinition:
    key: str
    label: str
    default_duration_seconds: int
    locks: tuple[str, ...] = ()
    allow_offline_completion: bool = True
    description: str = ""


class ActivityRegistry:
    def __init__(self):
        self._definitions: dict[str, ActivityDefinition] = {}

    def register(self, definition: ActivityDefinition) -> ActivityDefinition:
        key = definition.key.strip().lower()
        if not key:
            raise ValueError("Activity key cannot be empty.")
        self._definitions[key] = definition
        return definition

    def get(self, key: str) -> ActivityDefinition:
        normalized = (key or "").strip().lower()
        if normalized not in self._definitions:
            raise KeyError(normalized)
        return self._definitions[normalized]

    def all(self) -> list[ActivityDefinition]:
        return list(self._definitions.values())


registry = ActivityRegistry()

registry.register(
    ActivityDefinition(
        key="rest",
        label="resting in a quiet corner",
        default_duration_seconds=5 * 60,
        locks=("body", "attention"),
        description="rest: rest quietly for 5 minutes",
    )
)
registry.register(
    ActivityDefinition(
        key="cafeteria_meal",
        label="getting a cafeteria meal",
        default_duration_seconds=10 * 60,
        locks=("hands", "attention"),
        description="cafeteria_meal: get a meal in the cafeteria after 10 minutes",
    )
)
registry.register(
    ActivityDefinition(
        key="study",
        label="studying",
        default_duration_seconds=45 * 60,
        locks=("attention",),
        description="study: study for 45 minutes",
    )
)
registry.register(
    ActivityDefinition(
        key="gather_rumor",
        label="gathering campus rumors",
        default_duration_seconds=5 * 60,
        locks=("attention",),
        description="gather_rumor: gather a rumor from a target after 5 minutes",
    )
)
registry.register(
    ActivityDefinition(
        key="deliver_note",
        label="delivering a note",
        default_duration_seconds=4 * 60,
        locks=("hands", "movement"),
        description="deliver_note: deliver a short note to a target after 4 minutes",
    )
)
registry.register(
    ActivityDefinition(
        key="watch_door",
        label="watching the entry",
        default_duration_seconds=2 * 60,
        locks=("attention",),
        description="watch_door: watch the current entry for 2 minutes",
    )
)
registry.register(
    ActivityDefinition(
        key="chat",
        label="chatting",
        default_duration_seconds=4 * 60,
        locks=("attention",),
        description="chat: spend a few minutes talking with a target",
    )
)
