from evennia import default_cmds
from crawlerbrain.commands import CrawlerBrainCmdSet


class CharacterCmdSet(default_cmds.CharacterCmdSet):
    key = "DefaultCharacter"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CrawlerBrainCmdSet)
