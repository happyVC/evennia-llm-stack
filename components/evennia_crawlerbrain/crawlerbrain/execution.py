"""Pluggable, type-safe executors for non-command CrawlerBrain actions."""

from __future__ import annotations

from importlib import import_module

from django.conf import settings


class ExecutionHandlerError(ValueError):
    pass


class ExecutionHandler:
    """Interface implemented by registered custom execution kinds."""

    def execute(self, *, npc, step):
        raise NotImplementedError


def get_execution_handler(kind: str):
    configured = dict(getattr(settings, "CRAWLERBRAIN_EXECUTION_HANDLERS", {}) or {})
    dotted_path = configured.get(str(kind or "").strip())
    if not dotted_path:
        raise ExecutionHandlerError(f"Unsupported action step: {kind}")
    if isinstance(dotted_path, str):
        module_name, attribute = dotted_path.rsplit(".", 1)
        handler = getattr(import_module(module_name), attribute)
    else:
        handler = dotted_path
    return handler() if isinstance(handler, type) else handler
