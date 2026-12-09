from __future__ import annotations

__all__ = ["ActivityTools", "tools"]


def __getattr__(name):
    if name in __all__:
        from .tools import ActivityTools, tools

        return {"ActivityTools": ActivityTools, "tools": tools}[name]
    raise AttributeError(name)
