"""Global heartbeat that advances only durable RP wake work."""

from __future__ import annotations

from django.conf import settings
from evennia import DefaultScript

from .rp.scheduler import scheduler
from .rp.state import refresh_activation


class RPHeartbeatScript(DefaultScript):
    def at_script_creation(self):
        self.key = "rp_wake_heartbeat"
        self.desc = "Persistent event-driven LLMNPC wake scheduler."
        self.interval = max(1, int(getattr(settings, "RP_HEARTBEAT_INTERVAL", 2)))
        self.persistent = True
        self.start_delay = True

    def at_repeat(self, **kwargs):
        refresh_activation()
        scheduler.pump()

    def at_start(self, **kwargs):
        scheduler.recover_running()
