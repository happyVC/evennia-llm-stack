from __future__ import annotations

from importlib import import_module

from django.conf import settings

from .types import GoalCandidate


class GoalCandidateRegistry:
    def __init__(self, modules=None):
        self.modules = tuple(modules or getattr(settings, "AGENCY_GOAL_MODULES", ()))
        self._candidates: dict[str, GoalCandidate] = {}
        self.errors: list[str] = []
        self.load()

    def load(self):
        for module_path in self.modules:
            try:
                module = import_module(module_path)
            except Exception as err:
                self.errors.append(f"{module_path}: {err}")
                continue
            values = getattr(module, "GOAL_CANDIDATES", ())
            values = values() if callable(values) else values
            for candidate in values or ():
                self.register(candidate)

    def register(self, candidate):
        if not isinstance(candidate, GoalCandidate):
            raise ValueError("Goal candidates must be GoalCandidate values.")
        key = candidate.key.strip().lower()
        if not key or key in self._candidates:
            raise ValueError(f"Invalid or duplicate goal candidate: {key or '<empty>'}")
        self._candidates[key] = candidate

    def all(self, *, motive=None):
        motive_key = str(getattr(motive, "key", "") or "").strip().lower()
        return [
            candidate
            for candidate in self._candidates.values()
            if not candidate.motive_keys or motive_key in candidate.motive_keys
        ]

    def get(self, key):
        try:
            return self._candidates[str(key or "").strip().lower()]
        except KeyError as err:
            raise ValueError(f"Unknown goal candidate: {key or '<empty>'}") from err


def get_goal_registry():
    return GoalCandidateRegistry()
