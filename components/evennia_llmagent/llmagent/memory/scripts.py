from __future__ import annotations

from django.conf import settings
from evennia import DefaultScript

from .scheduler import scheduler


class MemoryHeartbeatScript(DefaultScript):
    def at_script_creation(self):
        self.key = "llm_memory_heartbeat"
        self.desc = "Low-priority durable LLM memory consolidation scheduler."
        self.interval = max(1, int(getattr(settings, "LLMAGENT_MEMORY_HEARTBEAT_INTERVAL", 5)))
        self.persistent = True
        self.start_delay = True

    def at_repeat(self, **kwargs):
        scheduler.pump()

    def at_start(self, **kwargs):
        scheduler.recover_running()
