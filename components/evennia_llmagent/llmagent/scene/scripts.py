from evennia import DefaultScript


class SceneAuthorityHeartbeatScript(DefaultScript):
    def at_script_creation(self):
        self.key = "llmagent_scene_authority_heartbeat"
        self.desc = "Persistent Scene proposal and audience-render scheduler."
        self.interval = 5
        self.persistent = True

    def at_start(self, **kwargs):
        from .scheduler import scheduler

        scheduler.recover_running()

    def at_repeat(self, **kwargs):
        from .scheduler import scheduler

        scheduler.pump()
