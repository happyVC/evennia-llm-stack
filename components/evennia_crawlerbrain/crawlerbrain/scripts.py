from __future__ import annotations

from django.conf import settings
from evennia import DefaultScript

from .tools import tools as crawler_tools


class CrawlerBrainHeartbeatScript(DefaultScript):
    """Optional world heartbeat for easyNPC crawlerbrain ticks."""

    def at_script_creation(self):
        self.key = "crawlerbrain_heartbeat"
        self.desc = "Optional easyNPC crawlerbrain tick processor."
        self.interval = int(getattr(settings, "CRAWLERBRAIN_HEARTBEAT_INTERVAL", 60))
        self.persistent = True
        self.start_delay = True

    def at_repeat(self, **kwargs):
        if not getattr(settings, "CRAWLERBRAIN_HEARTBEAT_ENABLED", False):
            return
        crawler_tools.tick(limit=int(getattr(settings, "CRAWLERBRAIN_HEARTBEAT_LIMIT", 20)))

