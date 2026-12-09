"""Evennia heartbeat for durable conversation requests."""

from evennia import DefaultScript

from .scheduler import scheduler


class ConversationHeartbeatScript(DefaultScript):
    def at_script_creation(self):
        self.key = "llm_conversation_heartbeat"
        self.desc = "Persistent bounded LLM conversation scheduler."
        self.interval = 2
        self.persistent = True

    def at_start(self, **kwargs):
        scheduler.recover_running()

    def at_repeat(self, **kwargs):
        scheduler.pump()
