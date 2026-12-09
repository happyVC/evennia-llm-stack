"""Low-cost easyNPC planning for Evennia games."""

__all__ = ["CrawlerBrainTools", "tools"]


def __getattr__(name):
    if name in __all__:
        from .tools import CrawlerBrainTools, tools

        return {"CrawlerBrainTools": CrawlerBrainTools, "tools": tools}[name]
    raise AttributeError(name)

