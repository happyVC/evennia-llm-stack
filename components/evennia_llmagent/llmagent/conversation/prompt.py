"""Prompt construction for bounded conversation requests."""

from __future__ import annotations


SYSTEM_PROMPT = (
    "You control one NPC in a bounded two-person conversation. "
    "Return only the requested JSON object. Do not execute commands, modify world state, "
    "write memories, or add participants. End naturally when the topic is complete."
)


def build_prompt(*, request, session, speaker, receiver, profile, context_text: str) -> str:
    transcript = "\n".join(
        f"{turn.speaker.key if turn.speaker else 'System'}: {turn.text or '[' + turn.action + ']'}"
        for turn in session.turns.select_related("speaker").order_by("turn_index")
    )
    common = (
        f"Session: {session.id}\n"
        f"Status: {session.status}\n"
        f"Topic: {session.topic or 'unspecified'}\n"
        f"Goal: {session.goal or 'unspecified'}\n"
        f"Speaker: {speaker.key} (id={speaker.id})\n"
        f"Speaker persona: {profile.persona or 'unspecified'}\n"
        f"Other participant: {receiver.key} (id={receiver.id})\n"
        f"Turn: {session.turn_count + 1}/{session.max_turns}\n"
        f"Transcript:\n{transcript or '(none)'}\n\n"
        f"Game context:\n{context_text or '(none)'}\n\n"
    )
    if request.kind == "invitation":
        return (
            common
            + "Return conversation.invite.v1. target_id must equal the other participant id. "
            "Use action=invite with a short visible invitation, or action=none if the NPC should not invite."
        )
    if request.kind == "invitation_response":
        return (
            common
            + "Return conversation.response.v1. Decide accept, decline, or defer. "
            "Give a short visible response and one allowed reason_code."
        )
    return (
        common
        + "Return conversation.turn.v1. target_id must equal the other participant id. "
        "Use speak for one concise turn, yield to pass, or end when appropriate. "
        "If this is a closing turn, give at most one farewell and then end."
    )
