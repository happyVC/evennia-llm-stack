"""Persistent long-horizon Agency for Evennia LLM NPCs."""

__all__ = ["facade"]


def __getattr__(name):
    if name == "facade":
        from .facade import facade

        return facade
    raise AttributeError(name)
