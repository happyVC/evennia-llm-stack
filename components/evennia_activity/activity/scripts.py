from __future__ import annotations

from django.conf import settings
from django.utils import timezone
from evennia import DefaultScript

from .tools import tools as activity_tools


class ActivityHeartbeatScript(DefaultScript):
    """Global heartbeat for activity world time and due activity completion."""

    def at_script_creation(self):
        self.key = "activity_heartbeat"
        self.desc = "Activity world clock and due-activity processor."
        self.interval = int(getattr(settings, "ACTIVITY_HEARTBEAT_INTERVAL", 30))
        self.persistent = True
        self.start_delay = True

    def at_start(self, **kwargs):
        activity_tools.reset_real_tick(timezone.now())

    def at_repeat(self, **kwargs):
        activity_tools.advance_from_real(timezone.now())
        activity_tools.complete_due()
