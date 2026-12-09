"""LLMStore context provider for the active conversation only."""

from __future__ import annotations

from django.conf import settings

from llmstore.context import ContextBlock, ContextProvider

from llmagent.models import ConversationParticipant


class ConversationContextProvider(ContextProvider):
    provider_name = "conversation"

    def collect(self, request, trace):
        character = request.character
        if not character:
            return []
        participant = (
            ConversationParticipant.objects.select_related("session")
            .filter(object=character, active=True)
            .order_by("-session__created_at")
            .first()
        )
        if not participant:
            return []
        session = participant.session
        participants = list(session.participants.select_related("object").order_by("role"))
        limit = _bounded_int("LLMAGENT_CONVERSATION_CONTEXT_TURNS", 8, 0, 30)
        turns = list(session.turns.select_related("speaker").order_by("-turn_index")[:limit])
        turns.reverse()
        lines = [
            f"session_id: {session.id}",
            f"status: {session.status}",
            f"topic: {session.topic or 'unspecified'}",
            f"goal: {session.goal or 'unspecified'}",
            "participants: " + ", ".join(f"{row.object.key}({row.role})" for row in participants),
            f"current_speaker: {session.current_speaker.key if session.current_speaker else 'none'}",
            f"turns: {session.turn_count}/{session.max_turns}",
            f"closing_turns_remaining: {session.closing_turns_remaining}",
            "allowed_actions: speak, yield, end",
            "hard_stops: max turns, idle timeout, location change, combat, incompatible activity, failure",
        ]
        if turns:
            lines.append("recent_session_turns:")
            lines.extend(
                f"  {turn.speaker.key if turn.speaker else 'System'}: {turn.text or '[' + turn.action + ']'}"
                for turn in turns
            )
        return [
            ContextBlock(
                block_type="conversation",
                title=f"Active conversation #{session.id}",
                body="\n".join(lines),
                provider=self.provider_name,
                slot="conversation",
            )
        ]


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))
