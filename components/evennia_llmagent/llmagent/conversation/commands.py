"""Player command surface for persistent conversations."""

from __future__ import annotations

from evennia.commands.default.muxcommand import MuxCommand

from llmagent.models import ConversationSession

from .tools import ConversationToolError, tools


class CmdTalk(MuxCommand):
    """
    Start, answer, inspect, or leave a bounded conversation.

    Usage:
      talk <target> = <topic>
      talk/accept <conversation id>
      talk/reject <conversation id> [= reason]
      talk/leave
      talk/status
    """

    key = "talk"
    aliases = ["conversation"]
    help_category = "LLMAgent"
    locks = "cmd:all()"

    def func(self):
        try:
            if "status" in self.switches:
                self._status()
            elif "accept" in self.switches:
                self._accept()
            elif "reject" in self.switches:
                self._reject()
            elif "leave" in self.switches:
                self._leave()
            else:
                self._propose()
        except ConversationToolError as err:
            self.msg(str(err))

    def _propose(self):
        if not self.lhs:
            self.msg("Usage: talk <target> = <topic>")
            return
        target = self.caller.search(self.lhs)
        if not target:
            return
        topic = (self.rhs or "").strip()
        session = tools.propose(
            initiator=self.caller,
            invitee=target,
            topic=topic,
            goal=topic,
            source="player",
            visible_text=topic or "可以和你聊聊吗？",
        )
        self.msg(f"Conversation invitation #{session.id} sent to {target.key}.")

    def _accept(self):
        session_id = (self.lhs or self.args or "").strip()
        if not session_id:
            self.msg("Usage: talk/accept <conversation id>")
            return
        session = tools.accept(
            session_id=session_id,
            responder=self.caller,
            visible_text="好，我们聊聊。",
        )
        self.msg(f"Conversation #{session.id} accepted.")

    def _reject(self):
        session_id = (self.lhs or self.args or "").strip()
        if not session_id:
            self.msg("Usage: talk/reject <conversation id> [= reason]")
            return
        reason = (self.rhs or "").strip()
        session = tools.decline(
            session_id=session_id,
            responder=self.caller,
            reason_code="uninterested",
            visible_text=reason,
        )
        self.msg(f"Conversation #{session.id} declined.")

    def _leave(self):
        session = tools.active_for(self.caller)
        if not session:
            self.msg("You are not in a conversation.")
            return
        tools.close(
            session_id=session.id,
            actor=self.caller,
            reason_code="participant_left",
            visible_text=f"{self.caller.key} leaves the conversation.",
        )
        self.msg(f"You leave conversation #{session.id}.")

    def _status(self):
        session = tools.active_for(self.caller)
        pending = tools.pending_invites_for(self.caller)
        lines = []
        if session:
            participants = ", ".join(row.object.key for row in session.participants.select_related("object"))
            lines.append(
                f"Active/reserved conversation #{session.id}: {session.status}; "
                f"participants={participants}; turns={session.turn_count}/{session.max_turns}; "
                f"current={session.current_speaker.key if session.current_speaker else 'none'}"
            )
        else:
            lines.append("No active or reserved conversation.")
        for row in pending:
            lines.append(
                f"Pending invitation #{row.session_id} from {row.session.initiator.key}: "
                f"{row.session.topic or 'unspecified topic'}"
            )
        self.msg("\n".join(lines))
