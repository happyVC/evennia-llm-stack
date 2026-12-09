"""Reusable LLM context, lore, and memory store for Evennia."""

__all__ = ["LLMStoreTools", "tools"]


def __getattr__(name):
    if name in __all__:
        from .tools import LLMStoreTools, tools

        return {"LLMStoreTools": LLMStoreTools, "tools": tools}[name]
    raise AttributeError(name)
