from __future__ import annotations

from evennia import CmdSet
from evennia.commands.default.muxcommand import MuxCommand

from .tools import CrawlerBrainToolError, tools as crawler_tools


class CmdCrawler(MuxCommand):
    """
    Manage crawlerbrain easyNPCs.

    Usage:
        crawler/setup
        crawler/status <npc>
        crawler/tick [npc]
        crawler/pin <npc> = <command>
        crawler/actions [tag]
        crawler/needs <npc>
        crawler/setneed <npc> <need> = <value>
        crawler/weight <npc> <action_id> = <value>
        crawler/patch <npc> = <json>
        crawler/plan <npc>
        crawler/scores <npc>
        crawler/clear <npc> = goals|pins|cooldowns|scores|error
    """

    key = "crawler"
    help_category = "CrawlerBrain"
    locks = "cmd:perm(Builder)"

    def func(self):
        if not _is_builder(self.caller):
            self.msg("You are not allowed to use this command.")
            return
        if "setup" in self.switches:
            self._setup()
        elif "status" in self.switches:
            self._status()
        elif "tick" in self.switches:
            self._tick()
        elif "pin" in self.switches:
            self._pin()
        elif "actions" in self.switches:
            self._actions()
        elif "needs" in self.switches:
            self._needs()
        elif "setneed" in self.switches:
            self._setneed()
        elif "weight" in self.switches:
            self._weight()
        elif "patch" in self.switches:
            self._patch()
        elif "plan" in self.switches:
            self._plan()
        elif "scores" in self.switches:
            self._scores()
        elif "clear" in self.switches:
            self._clear()
        else:
            self.msg(
                "Usage: crawler/setup, crawler/status <npc>, crawler/tick [npc], crawler/pin <npc> = <command>, "
                "crawler/actions [tag], crawler/needs <npc>, crawler/setneed <npc> <need> = <value>, "
                "crawler/weight <npc> <action_id> = <value>, crawler/patch <npc> = <json>, crawler/plan <npc>, "
                "crawler/scores <npc>"
            )

    def _setup(self):
        try:
            profile = crawler_tools.ensure_demo(self.caller)
        except CrawlerBrainToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Crawlerbrain demo ready for {profile.npc.key}.")

    def _status(self):
        npc = self._find_npc(self.args)
        if not npc:
            return
        try:
            self.msg(crawler_tools.describe(npc))
        except CrawlerBrainToolError as err:
            self.msg(str(err))

    def _tick(self):
        npc = self._find_npc(self.args) if self.args.strip() else None
        if self.args.strip() and not npc:
            return
        results = crawler_tools.tick(npc=npc)
        if not results:
            self.msg("No active crawlerbrain profiles.")
            return
        lines = []
        for result in results:
            state = "OK" if result.ok else "FAIL"
            lines.append(f"{state} {result.profile.npc.key}: {result.message}")
        self.msg("\n".join(lines))

    def _pin(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: crawler/pin <npc> = <command>")
            return
        npc = self._find_npc(self.lhs)
        if not npc:
            return
        try:
            crawler_tools.pin_directive(npc, self.rhs, source=str(self.caller.key))
        except CrawlerBrainToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Pinned crawlerbrain command for {npc.key}: {self.rhs}")

    def _actions(self):
        self.msg(crawler_tools.actions_text(self.args.strip()))

    def _needs(self):
        npc = self._find_npc(self.args)
        if not npc:
            return
        try:
            self.msg(crawler_tools.needs_text(npc))
        except CrawlerBrainToolError as err:
            self.msg(str(err))

    def _setneed(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: crawler/setneed <npc> <need> = <value>")
            return
        parts = self.lhs.rsplit(" ", 1)
        if len(parts) != 2:
            self.msg("Usage: crawler/setneed <npc> <need> = <value>")
            return
        npc = self._find_npc(parts[0])
        if not npc:
            return
        try:
            profile = crawler_tools.set_need(npc, parts[1], float(self.rhs))
        except (CrawlerBrainToolError, ValueError) as err:
            self.msg(str(err))
            return
        self.msg(f"{profile.npc.key} {parts[1].strip().lower()} = {profile.needs[parts[1].strip().lower()]:.0f}")

    def _weight(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: crawler/weight <npc> <action_id> = <value>")
            return
        parts = self.lhs.rsplit(" ", 1)
        if len(parts) != 2:
            self.msg("Usage: crawler/weight <npc> <action_id> = <value>")
            return
        npc = self._find_npc(parts[0])
        if not npc:
            return
        try:
            profile = crawler_tools.set_action_weight(npc, parts[1], float(self.rhs))
        except (CrawlerBrainToolError, ValueError) as err:
            self.msg(str(err))
            return
        self.msg(f"{profile.npc.key} {parts[1].strip()} weight = {profile.action_weights[parts[1].strip()]:.2f}")

    def _patch(self):
        if not self.lhs or not self.rhs:
            self.msg('Usage: crawler/patch <npc> = {"action_weight_patch": {"needs.sleep": 2.0}}')
            return
        npc = self._find_npc(self.lhs)
        if not npc:
            return
        try:
            profile = crawler_tools.apply_patch_json(npc, self.rhs)
        except CrawlerBrainToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Applied crawlerbrain patch for {profile.npc.key}.")

    def _plan(self):
        npc = self._find_npc(self.args)
        if not npc:
            return
        try:
            self.msg(crawler_tools.plan_text(npc))
        except CrawlerBrainToolError as err:
            self.msg(str(err))

    def _scores(self):
        npc = self._find_npc(self.args)
        if not npc:
            return
        try:
            self.msg(crawler_tools.scores_text(npc))
        except CrawlerBrainToolError as err:
            self.msg(str(err))

    def _clear(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: crawler/clear <npc> = goals|pins|cooldowns|scores|error")
            return
        npc = self._find_npc(self.lhs)
        if not npc:
            return
        try:
            crawler_tools.clear(npc, self.rhs)
        except CrawlerBrainToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Cleared {self.rhs.strip().lower()} for {npc.key}.")

    def _find_npc(self, raw_name):
        raw_name = (raw_name or "").strip()
        if not raw_name:
            self.msg("Which NPC?")
            return None
        return self.caller.search(raw_name)


class CrawlerBrainCmdSet(CmdSet):
    key = "CrawlerBrain CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CmdCrawler)


def _is_builder(caller) -> bool:
    account = getattr(caller, "account", None)
    return bool(
        getattr(caller, "check_permstring", lambda perm: False)("Builder")
        or (account and getattr(account, "check_permstring", lambda perm: False)("Builder"))
    )
