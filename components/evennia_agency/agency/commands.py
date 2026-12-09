from __future__ import annotations

from evennia import CmdSet
from evennia.commands.default.muxcommand import MuxCommand
from evennia.utils.search import search_object

from .facade import AgencyError, facade
from .models import AgencyDecisionLog, AgencyProfile


class CmdAgency(MuxCommand):
    """
    Inspect and control persistent NPC Agency.

    Usage:
      agency/status [<npc>]
      agency/log [<npc>]
      agency/wake <npc> [= <reason>]
      agency/goal <npc> = <goal-candidate-key>
      agency/interrupt <npc> = <reason-code>

    Builder permission is required when targeting another object or mutating
    Agency state.
    """

    key = "agency"
    aliases = ["agency/status"]
    locks = "cmd:all()"
    help_category = "LLM"

    def func(self):
        switches = {switch.lower() for switch in self.switches}
        if not switches or "status" in switches:
            if self.args.strip() and not self.caller.check_permstring("Builder"):
                self.caller.msg("Builder permission is required to inspect another object's Agency state.")
                return
            npc = self._target(self.args.strip(), mutate=False) if self.args.strip() else self.caller
            self.caller.msg(self._status(npc))
            return
        if "log" in switches:
            if self.args.strip() and not self.caller.check_permstring("Builder"):
                self.caller.msg("Builder permission is required to inspect another object's Agency state.")
                return
            npc = self._target(self.args.strip(), mutate=False) if self.args.strip() else self.caller
            self.caller.msg(self._log(npc))
            return
        if not self.caller.check_permstring("Builder"):
            self.caller.msg("Builder permission is required for Agency mutations.")
            return
        lhs, rhs = self._split()
        npc = self._target(lhs, mutate=True)
        try:
            if "wake" in switches:
                request = facade.request_review(
                    npc=npc,
                    reason=rhs or "builder",
                    priority=100,
                )
                self.caller.msg(f"Agency decision #{request.id} is {request.status}.")
            elif "goal" in switches:
                profile = facade.assign_goal(npc=npc, goal_candidate_key=rhs)
                self.caller.msg(
                    f"{npc.key} goal set to {profile.goal_candidate_key} "
                    f"(rev={profile.goal_revision})."
                )
            elif "interrupt" in switches:
                rows = facade.interrupt(
                    npc=npc,
                    reason_code=rhs or "builder_override",
                )
                self.caller.msg(
                    f"Interrupted {len(rows)} pending/running Agency decision(s) for {npc.key}."
                )
            else:
                self.caller.msg("Use /status, /log, /wake, /goal, or /interrupt.")
        except (AgencyError, ValueError, AgencyProfile.DoesNotExist) as err:
            self.caller.msg(f"Agency error: {err}")

    def _split(self):
        if "=" in self.args:
            lhs, rhs = self.args.split("=", 1)
            return lhs.strip(), rhs.strip()
        return self.args.strip(), ""

    def _target(self, query, *, mutate):
        if not query:
            return self.caller
        if mutate and not self.caller.check_permstring("Builder"):
            raise AgencyError("Builder permission is required.")
        matches = search_object(query, candidates=None)
        if not matches:
            raise AgencyError(f"Could not find {query}.")
        if len(matches) > 1:
            raise AgencyError(f"Multiple objects match {query}; use a dbref.")
        return matches[0]

    @staticmethod
    def _status(npc):
        profile = (
            AgencyProfile.objects.select_related("current_motive")
            .filter(npc=npc)
            .first()
        )
        if profile is None:
            return f"{npc.key} has no Agency profile."
        motive = profile.current_motive
        return (
            f"Agency: {npc.key}\n"
            f"Active: {profile.active}\n"
            f"Motive: {motive.key if motive else '-'} - {motive.text if motive else '-'}\n"
            f"Goal: {profile.goal_candidate_key or '-'} - {profile.goal_text or '-'}\n"
            f"Goal status/revision: {profile.goal_status}/{profile.goal_revision}\n"
            f"Checker: {profile.checker_key or '-'} => {profile.last_check_truth}\n"
            f"Checker evidence: {profile.last_check_evidence or '-'}\n"
            f"Failures: {profile.consecutive_failures}\n"
            f"Next review game second: {profile.next_review_game_second}\n"
            f"Last outcome: {profile.last_outcome or {}}"
        )

    @staticmethod
    def _log(npc):
        profile = AgencyProfile.objects.filter(npc=npc).first()
        if profile is None:
            return f"{npc.key} has no Agency profile."
        rows = list(
            profile.decisions.select_related("target").order_by("-id")[:10]
        )
        if not rows:
            return f"{npc.key} has no Agency decisions."
        lines = [f"Agency decisions for {npc.key}:"]
        for row in rows:
            target = row.target.key if row.target else "-"
            lines.append(
                f"#{row.id} rev={row.expected_revision} {row.status}/"
                f"{row.outcome_status} action={row.action_id or '-'} "
                f"target={target} op={row.goal_op or '-'} "
                f"error={row.error or '-'}"
            )
        return "\n".join(lines)


class AgencyCmdSet(CmdSet):
    key = "Agency CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CmdAgency())
