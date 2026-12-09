"""Installer helpers for the reusable Evennia LLM stack."""

__all__ = ["LLMStackCmdSet"]


def __getattr__(name):
    if name == "LLMStackCmdSet":
        from .cmdsets import LLMStackCmdSet

        return LLMStackCmdSet
    raise AttributeError(name)
