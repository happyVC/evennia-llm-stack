from __future__ import annotations

from evennia import CmdSet
from evennia.commands.default.muxcommand import MuxCommand

from activity.tools import ActivityError, tools as activity_tools


class CmdClock(MuxCommand):
    """Show the live activity world time."""

    key = "clock"
    help_category = "Activity"

    def func(self):
        self.msg(activity_tools.format_time())


class CmdActivity(MuxCommand):
    """
    Manage long-running activities.

    Usage:
        activity
        activity/list
        activity/start <key> [target] [= note]
        activity/stop [id]
        activity/events
        activity/advance <seconds>
    """

    key = "activity"
    help_category = "Activity"

    def func(self):
        if "list" in self.switches:
            self._list()
        elif "start" in self.switches:
            self._start()
        elif "stop" in self.switches:
            self._stop()
        elif "events" in self.switches:
            self._events()
        elif "advance" in self.switches:
            self._advance()
        elif self.switches:
            self.msg("Usage: activity, activity/list, activity/start <key>, activity/stop [id], activity/events")
        else:
            self.msg(activity_tools.status_text(self.caller))

    def _list(self):
        definitions = activity_tools.list_definitions()
        self.msg("\n".join(f"- {definition.description}" for definition in definitions))

    def _start(self):
        raw = (self.lhs or "").strip()
        if not raw:
            self.msg("Usage: activity/start <key> [target] [= note]")
            return
        parts = raw.split(maxsplit=1)
        activity_key = parts[0].lower()
        target = None
        if len(parts) > 1:
            target = self.caller.search(parts[1].strip())
            if not target:
                return
        metadata = {}
        if self.rhs:
            metadata["note"] = self.rhs.strip()
        if activity_key == "cafeteria_meal":
            metadata.setdefault("item", "meal token")
        try:
            result = activity_tools.start_activity(
                actor=self.caller,
                activity_key=activity_key,
                target=target,
                metadata=metadata,
            )
        except ActivityError as err:
            self.msg(str(err))
            return
        self.msg(result.message)

    def _stop(self):
        try:
            result = activity_tools.cancel_activity(actor=self.caller, activity_id=self.args.strip() or None)
        except ActivityError as err:
            self.msg(str(err))
            return
        self.msg(result.message)

    def _events(self):
        events = activity_tools.mark_events_seen(self.caller)
        if not events:
            self.msg("No unread activity events.")
            return
        self.msg("\n".join(f"{activity_tools.format_time(event.game_second)} - {event.body}" for event in events))

    def _advance(self):
        if not _is_builder(self.caller):
            self.msg("You are not allowed to use this command.")
            return
        try:
            seconds = int((self.args or "").strip())
        except ValueError:
            self.msg("Usage: activity/advance <seconds>")
            return
        events = activity_tools.advance_seconds(seconds)
        self.msg(f"Advanced activity clock by {max(0, seconds)} second(s). Resolved {len(events)} event(s).")


class ActivityCmdSet(CmdSet):
    key = "Activity CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CmdClock)
        self.add(CmdActivity)


def _is_builder(caller) -> bool:
    account = getattr(caller, "account", None)
    return bool(
        getattr(caller, "check_permstring", lambda perm: False)("Builder")
        or (account and getattr(account, "check_permstring", lambda perm: False)("Builder"))
    )
