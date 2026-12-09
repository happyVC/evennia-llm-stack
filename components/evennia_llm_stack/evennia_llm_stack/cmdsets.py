from evennia import CmdSet

from agency.commands import AgencyCmdSet
from llmagent.edge_memory.commands import EdgeMemoryCmdSet
from llmagent.scene.commands import SceneAuthorityCmdSet
from activity.commands import ActivityCmdSet
from crawlerbrain.commands import CrawlerBrainCmdSet
from llmagent.commands import LLMAgentCmdSet
from llmstore.commands import LLMStoreCmdSet


class LLMStackCmdSet(CmdSet):
    """Aggregate cmdset for the reusable LLM stack."""

    key = "LLM Stack CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(AgencyCmdSet)
        self.add(EdgeMemoryCmdSet)
        self.add(SceneAuthorityCmdSet)
        self.add(LLMStoreCmdSet)
        self.add(ActivityCmdSet)
        self.add(CrawlerBrainCmdSet)
        self.add(LLMAgentCmdSet)
