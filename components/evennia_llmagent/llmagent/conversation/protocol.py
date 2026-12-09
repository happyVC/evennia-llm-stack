"""Strict JSON contracts for conversation invitations, responses and turns."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass


class ConversationProtocolError(ValueError):
    pass


INVITE_ACTIONS = {"invite", "none"}
RESPONSE_DECISIONS = {"accept", "decline", "defer"}
TURN_ACTIONS = {"speak", "yield", "end"}
REASON_CODES = {
    "",
    "interested",
    "busy",
    "unsafe",
    "unavailable",
    "uninterested",
    "service_conflict",
    "activity_conflict",
    "combat",
    "already_in_conversation",
    "natural_end",
    "topic_complete",
}


@dataclass(frozen=True, slots=True)
class InvitationDecision:
    action: str
    target_id: int
    topic: str
    visible_text: str


@dataclass(frozen=True, slots=True)
class ResponseDecision:
    decision: str
    visible_text: str
    reason_code: str


@dataclass(frozen=True, slots=True)
class TurnDecision:
    action: str
    target_id: int
    text: str
    end_reason: str


def parse_invitation(content: str, *, allowed_target_ids: set[int], max_chars: int = 480) -> InvitationDecision:
    data = _json_object(content)
    _version(data, "conversation.invite.v1")
    action = str(data.get("action") or "").strip().lower()
    if action not in INVITE_ACTIONS:
        raise ConversationProtocolError("invalid invitation action")
    target_id = _integer(data.get("target_id"), "target_id")
    if action == "invite" and target_id not in allowed_target_ids:
        raise ConversationProtocolError("invitation target is not in the allowed candidate set")
    topic = _bounded_text(data.get("topic"), "topic", 320)
    visible = _bounded_text(data.get("visible_text"), "visible_text", max_chars)
    if action == "invite" and not visible:
        raise ConversationProtocolError("invitation visible_text is required")
    return InvitationDecision(action, target_id, topic, visible)


def parse_response(content: str, *, max_chars: int = 480) -> ResponseDecision:
    data = _json_object(content)
    _version(data, "conversation.response.v1")
    decision = str(data.get("decision") or "").strip().lower()
    if decision not in RESPONSE_DECISIONS:
        raise ConversationProtocolError("invalid invitation response")
    visible = _bounded_text(data.get("visible_text"), "visible_text", max_chars)
    reason = str(data.get("reason_code") or "").strip().lower()
    if reason not in REASON_CODES:
        raise ConversationProtocolError("invalid response reason_code")
    return ResponseDecision(decision, visible, reason)


def parse_turn(
    content: str,
    *,
    allowed_target_ids: set[int],
    max_chars: int = 1200,
) -> TurnDecision:
    data = _json_object(content)
    _version(data, "conversation.turn.v1")
    action = str(data.get("action") or "").strip().lower()
    if action not in TURN_ACTIONS:
        raise ConversationProtocolError("invalid turn action")
    target_id = _integer(data.get("target_id"), "target_id")
    if target_id not in allowed_target_ids:
        raise ConversationProtocolError("turn target is not a conversation participant")
    text = _bounded_text(data.get("text"), "text", max_chars)
    if action == "speak" and not text:
        raise ConversationProtocolError("speak action requires text")
    reason = str(data.get("end_reason") or "").strip().lower()
    if reason not in REASON_CODES:
        raise ConversationProtocolError("invalid turn end_reason")
    return TurnDecision(action, target_id, text, reason)


def invitation_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["version", "action", "target_id", "topic", "visible_text"],
        "properties": {
            "version": {"const": "conversation.invite.v1"},
            "action": {"enum": sorted(INVITE_ACTIONS)},
            "target_id": {"type": "integer"},
            "topic": {"type": "string"},
            "visible_text": {"type": "string"},
        },
    }


def response_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["version", "decision", "visible_text", "reason_code"],
        "properties": {
            "version": {"const": "conversation.response.v1"},
            "decision": {"enum": sorted(RESPONSE_DECISIONS)},
            "visible_text": {"type": "string"},
            "reason_code": {"enum": sorted(REASON_CODES)},
        },
    }


def turn_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["version", "action", "target_id", "text", "end_reason"],
        "properties": {
            "version": {"const": "conversation.turn.v1"},
            "action": {"enum": sorted(TURN_ACTIONS)},
            "target_id": {"type": "integer"},
            "text": {"type": "string"},
            "end_reason": {"enum": sorted(REASON_CODES)},
        },
    }


def _json_object(content: str) -> dict:
    text = str(content or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ConversationProtocolError("response did not contain a JSON object")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as err:
        raise ConversationProtocolError(f"invalid JSON: {err.msg}") from None
    if not isinstance(data, dict):
        raise ConversationProtocolError("response must be a JSON object")
    return data


def _version(data: dict, expected: str) -> None:
    if str(data.get("version") or "") != expected:
        raise ConversationProtocolError(f"expected protocol version {expected}")


def _integer(value, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ConversationProtocolError(f"{name} must be an integer") from None


def _bounded_text(value, name: str, maximum: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > int(maximum):
        raise ConversationProtocolError(f"{name} exceeds {maximum} characters")
    return text
