from __future__ import annotations

from importlib import import_module

from django.conf import settings

from .schema import ActionSpec


DEFAULT_ACTION_MODULES = ("crawlerbrain.actions.builtin",)


class ActionRegistryError(ValueError):
    pass


class ActionRegistry:
    def __init__(self, modules: list[str] | tuple[str, ...] | None = None):
        self.modules = tuple(modules or getattr(settings, "CRAWLERBRAIN_ACTION_MODULES", DEFAULT_ACTION_MODULES))
        self._actions: dict[str, ActionSpec] = {}
        self.errors: list[str] = []
        self.load()

    def load(self) -> None:
        for module_path in self.modules:
            try:
                module = import_module(module_path)
            except Exception as err:
                self.errors.append(f"{module_path}: {err}")
                continue
            for action in getattr(module, "ACTIONS", ()):
                self.register(action)

    def register(self, action: ActionSpec) -> None:
        action_id = action.id.strip()
        if not action_id:
            raise ActionRegistryError("Action id cannot be empty.")
        disabled = {
            str(item).strip()
            for item in (getattr(settings, "CRAWLERBRAIN_DISABLED_ACTION_IDS", ()) or ())
            if str(item).strip()
        }
        if action_id in disabled:
            return
        if action_id in self._actions:
            raise ActionRegistryError(f"Duplicate crawlerbrain action id: {action_id}")
        self._actions[action_id] = action

    def all(self) -> list[ActionSpec]:
        return list(self._actions.values())

    def get(self, action_id: str) -> ActionSpec:
        try:
            return self._actions[action_id]
        except KeyError as err:
            raise ActionRegistryError(f"Unknown crawlerbrain action: {action_id}") from err

    def filter(self, tag: str = "") -> list[ActionSpec]:
        tag = tag.strip().lower()
        if not tag:
            return self.all()
        return [action for action in self._actions.values() if tag in {item.lower() for item in action.tags}]


def get_registry() -> ActionRegistry:
    return ActionRegistry()
