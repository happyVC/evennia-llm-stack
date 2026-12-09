from django.conf import settings
from evennia import DefaultScript

from .scheduler import scheduler


class AgencyHeartbeatScript(DefaultScript):
    def at_script_creation(self):
        self.key = "agency_heartbeat"
        self.desc = "Persistent long-horizon Agency review scheduler."
        self.interval = int(getattr(settings, "AGENCY_HEARTBEAT_INTERVAL", 5))
        self.persistent = True
        self.start_delay = True

    def at_start(self, **kwargs):
        scheduler.recover_running()

    def at_repeat(self, **kwargs):
        scheduler.pump()
