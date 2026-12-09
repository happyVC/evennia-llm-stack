"""ActivityEvent bridge for deterministic conversation interruption."""

from __future__ import annotations

import logging

from django.conf import settings

from .policy import get_policy
from .tools import tools

logger = logging.getLogger(__name__)


def handle_activity_event(event):
    event_type = str(getattr(event, "event_type", "") or "")
    if event_type == "conversation_ended":
        _request_conversation_memories(event)
        return
    if event_type.startswith("conversation_"):
        return
    metadata = event.metadata if isinstance(getattr(event, "metadata", None), dict) else {}
    session_id = metadata.get("conversation_session_id")
    seen = set()
    for obj in (getattr(event, "actor", None), getattr(event, "target", None), getattr(event, "receiver", None)):
        obj_id = getattr(obj, "id", None)
        if not obj_id or obj_id in seen:
            continue
        seen.add(obj_id)
        session = tools.active_for(obj)
        if not session or (session_id and int(session_id) == session.id):
            continue
        decision = get_policy().should_interrupt(session, event, {"event": event})
        if not decision.allowed:
            tools.interrupt_for(obj=obj, reason_code=decision.reason_code or "activity_event")


def _request_conversation_memories(event):
    if not bool(getattr(settings, "LLMAGENT_CONVERSATION_MEMORY_ENABLED", False)):
        return
    metadata = event.metadata if isinstance(getattr(event, "metadata", None), dict) else {}
    session_id = metadata.get("conversation_session_id")
    if not session_id:
        return
    from llmagent.memory.tools import tools as memory_tools
    from llmagent.models import (
        ConversationParticipant,
        ConversationSession,
        LLMAgentProfile,
    )

    session = ConversationSession.objects.filter(
        id=session_id,
        status=ConversationSession.Status.CLOSED,
    ).first()
    minimum_turns = max(
        1,
        int(getattr(settings, "LLMAGENT_CONVERSATION_MEMORY_MIN_TURNS", 1)),
    )
    if session is None:
        return
    effective_turns = int(session.turn_count or 0)
    if session.authority_mode in {"actions_only", "full_beat"}:
        effective_turns = max(
            effective_turns,
            session.rp_beats.filter(status="committed").count(),
        )
    if (
        effective_turns < minimum_turns
        or session.end_reason in {"model_failure", "participant_missing"}
    ):
        return
    participants = ConversationParticipant.objects.filter(
        session=session,
        state=ConversationParticipant.State.ACCEPTED,
    ).select_related("object")
    for participant in participants:
        npc = participant.object
        if not LLMAgentProfile.objects.filter(npc=npc, active=True).exists():
            continue
        try:
            memory_tools.request_generation(
                npc=npc,
                source="conversation",
                source_ref=f"session:{session_id}:npc:{npc.id}",
                evidence_until_event_id=event.id,
                commit_policy="immediate",
                metadata={
                    "conversation_session_id": int(session_id),
                    "trigger_event_id": event.id,
                },
            )
        except Exception:
            logger.exception(
                "failed to queue conversation memory for session #%s npc #%s",
                session_id,
                npc.id,
            )
