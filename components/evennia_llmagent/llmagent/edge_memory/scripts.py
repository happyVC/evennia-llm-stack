from __future__ import annotations

from django.conf import settings
from evennia import DefaultScript

from .scheduler import scheduler


class EdgeMemoryHeartbeatScript(DefaultScript):
    def at_script_creation(self):
        self.key = "llm_edge_memory_heartbeat"
        self.desc = "Bounded Edge Memory retain/recall scheduler."
        self.interval = max(
            1,
            int(
                getattr(
                    settings,
                    "LLMAGENT_EDGE_MEMORY_HEARTBEAT_INTERVAL",
                    2,
                )
            ),
        )
        self.persistent = True
        self.start_delay = True

    def at_repeat(self, **kwargs):
        scheduler.pump()

    def at_start(self, **kwargs):
        scheduler.recover_running()
