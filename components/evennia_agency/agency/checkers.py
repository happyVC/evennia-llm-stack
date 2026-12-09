from __future__ import annotations

from importlib import import_module

from django.conf import settings

from .types import GoalCheck, GoalChecker, GoalTruth


class GoalRegistryError(ValueError):
    pass


class ManualGoalChecker(GoalChecker):
    def check(self, *, npc, args):
        return GoalCheck(GoalTruth.UNKNOWN, "No deterministic host checker was configured.")


class GoalCheckerRegistry:
    def __init__(self, modules=None):
        self.modules = tuple(
            modules
            or getattr(
                settings,
                "AGENCY_GOAL_CHECKER_MODULES",
                ("agency.checkers",),
            )
        )
        self._checkers = {"agency.manual": ManualGoalChecker()}
        self.errors: list[str] = []
        self.load()

    def load(self):
        for module_path in self.modules:
            if module_path == __name__:
                continue
            try:
                module = import_module(module_path)
            except Exception as err:
                self.errors.append(f"{module_path}: {err}")
                continue
            for key, checker in dict(getattr(module, "GOAL_CHECKERS", {}) or {}).items():
                self.register(key, checker)

    def register(self, key, checker):
        key = str(key or "").strip().lower()
        if not key or key in self._checkers:
            raise GoalRegistryError(f"Invalid or duplicate goal checker: {key or '<empty>'}")
        if isinstance(checker, type):
            checker = checker()
        if not isinstance(checker, GoalChecker):
            raise GoalRegistryError(f"Goal checker {key} must implement GoalChecker.")
        self._checkers[key] = checker

    def get(self, key):
        try:
            return self._checkers[str(key or "").strip().lower()]
        except KeyError as err:
            raise GoalRegistryError(f"Unknown goal checker: {key or '<empty>'}") from err

    def check(self, *, key, npc, args):
        result = self.get(key).check(npc=npc, args=dict(args or {}))
        if not isinstance(result, GoalCheck):
            raise GoalRegistryError(f"Goal checker {key} returned an invalid result.")
        return result

    def keys(self):
        return tuple(sorted(self._checkers))


def get_checker_registry():
    return GoalCheckerRegistry()
