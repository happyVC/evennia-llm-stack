"""RP Authority: Proposal protocol and intent canonicalizer.

LLMNPCs output structured proposals (rp.proposal.v1).
Player natural language is canonicalized into the same protocol.
"""

from __future__ import annotations

import json as _json
import re
from typing import Any

from .types import RPProposalIntent


PROPOSAL_VERSION = "rp.proposal.v1"

VALID_PROPOSAL_TYPES = {"speech", "action", "reaction", "pass"}

# Fields that LLMNPCs are forbidden from setting
FORBIDDEN_INTENT_FIELDS = frozenset({
    "already_succeeded",
    "state_patch",
    "database_fields",
    "custom_roll_result",
    "unregistered_command",
    "other_character_inner",
    "other_character_decision",
    "other_character_speech",
    "long_term_memory_write",
})


class ProposalProtocolError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Protocol validation
# ---------------------------------------------------------------------------


def validate_proposal(
    data: dict[str, Any],
    *,
    allowed_action_ids: frozenset[str] | None = None,
    expected_actor_id: int | None = None,
    allowed_target_ids: frozenset[int] | None = None,
) -> list[str]:
    errors: list[str] = []
    version = data.get("version", "")
    if version != PROPOSAL_VERSION:
        errors.append(f"invalid_version: {version}")
    proposal_type = str(data.get("proposal_type", "")).strip().lower()
    if proposal_type not in VALID_PROPOSAL_TYPES:
        errors.append(f"invalid_proposal_type: {proposal_type}")
    actor_id = data.get("actor_id")
    if not isinstance(actor_id, int) or actor_id <= 0:
        errors.append(f"invalid_actor_id: {actor_id}")
    elif expected_actor_id is not None and actor_id != int(expected_actor_id):
        errors.append(f"unexpected_actor_id: {actor_id}")
    targets = data.get("targets")
    if not isinstance(targets, list):
        errors.append("targets_not_list")
    else:
        for target_id in targets:
            if not isinstance(target_id, int) or target_id <= 0:
                errors.append(f"invalid_target_id: {target_id}")
            elif allowed_target_ids is not None and target_id not in allowed_target_ids:
                errors.append(f"disallowed_target_id: {target_id}")

    for field in FORBIDDEN_INTENT_FIELDS:
        if field in data:
            errors.append(f"forbidden_field: {field}")

    actions = data.get("actions") or []
    if not isinstance(actions, list):
        errors.append("actions_not_list")
    else:
        if len(actions) > 1:
            errors.append("too_many_actions")
        for i, action in enumerate(actions):
            if not isinstance(action, dict):
                errors.append(f"action[{i}]_not_dict")
                continue
            action_id = str(action.get("action_id", "")).strip()
            if not action_id:
                errors.append(f"action[{i}]_missing_action_id")
            elif allowed_action_ids is not None and action_id not in allowed_action_ids:
                errors.append(f"action[{i}]_disallowed: {action_id}")
    return errors


def proposal_schema(allowed_action_ids: list[str] | tuple[str, ...]) -> dict[str, Any]:
    """Structured-output schema for exactly one bounded actor proposal."""

    action_ids = sorted(
        {str(value) for value in allowed_action_ids if str(value)}
        | {"pass", "speech.say"}
    )
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "version": {"type": "string", "enum": [PROPOSAL_VERSION]},
            "proposal_type": {
                "type": "string",
                "enum": sorted(VALID_PROPOSAL_TYPES),
            },
            "actor_id": {"type": "integer", "minimum": 1},
            "targets": {
                "type": "array",
                "maxItems": 8,
                "items": {"type": "integer", "minimum": 1},
            },
            "speech": {"type": "string", "maxLength": 1200},
            "actions": {
                "type": "array",
                "maxItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "action_id": {"type": "string", "enum": action_ids},
                        "parameters": {"type": "object"},
                        "desired_outcome": {"type": "string", "maxLength": 480},
                    },
                    "required": ["action_id", "parameters", "desired_outcome"],
                },
            },
            "performance_notes": {"type": "string", "maxLength": 800},
        },
        "required": [
            "version",
            "proposal_type",
            "actor_id",
            "targets",
            "speech",
            "actions",
            "performance_notes",
        ],
    }


def parse_proposal(
    content: str,
    *,
    allowed_action_ids: frozenset[str] | None = None,
    expected_actor_id: int | None = None,
    allowed_target_ids: frozenset[int] | None = None,
) -> RPProposalIntent:
    data = _json_object(content)
    errors = validate_proposal(
        data,
        allowed_action_ids=allowed_action_ids,
        expected_actor_id=expected_actor_id,
        allowed_target_ids=allowed_target_ids,
    )
    if errors:
        raise ProposalProtocolError("; ".join(errors))

    proposal_type = str(data.get("proposal_type", "")).strip().lower()
    actions = data.get("actions") or []
    first_action = actions[0] if actions else {}
    action_id = str(first_action.get("action_id", "")).strip()
    if not action_id and proposal_type == "pass":
        action_id = "pass"
    elif not action_id and proposal_type == "speech":
        action_id = "speech.say"
    parameters = first_action.get("parameters") or {}
    if not isinstance(parameters, dict):
        parameters = {}

    return RPProposalIntent(
        action_id=action_id,
        target_ids=_int_list(data.get("targets")),
        parameters=parameters,
        desired_outcome=str(first_action.get("desired_outcome", "")).strip(),
        speech=str(data.get("speech", "")).strip(),
        performance_notes=str(data.get("performance_notes", "")).strip(),
    )


# ---------------------------------------------------------------------------
# Player natural language -> RPProposalIntent
# ---------------------------------------------------------------------------


_ACTION_PATTERNS: list[tuple[re.Pattern, str, dict[str, Any]]] = []


def register_canonical_pattern(pattern: str, action_id: str, parameters: dict[str, Any] | None = None):
    """Register a host-owned natural-language mapping to a legal action id."""

    _ACTION_PATTERNS.append((re.compile(pattern), action_id, parameters or {}))


# Only universally safe speech syntax is built in. Movement, combat, touch,
# posture and other physical semantics belong to the host action registry.
register_canonical_pattern(r"^说[：:](.+)", "speech.say")
register_canonical_pattern(r"^say\s+(.+)", "speech.say", {"lang": "en"})


def canonicalize_player_input(text: str, actor_id: int) -> RPProposalIntent:
    """Convert freeform player text into a proposal intent.

    Falls back to speech if no action pattern matches.
    """
    stripped = text.strip()
    if not stripped:
        return RPProposalIntent(action_id="pass", parameters={"reason": "empty_input"})

    for pattern, action_id, params in _ACTION_PATTERNS:
        m = pattern.match(stripped)
        if m:
            merged = dict(params)
            if action_id == "speech.say":
                merged["text"] = m.group(1).strip()
            return RPProposalIntent(
                action_id=action_id,
                parameters=merged,
                speech=(m.group(1).strip() if action_id == "speech.say" else stripped),
            )

    return RPProposalIntent(
        action_id="speech.say",
        parameters={"text": stripped},
        speech=stripped,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _json_object(content: str) -> dict[str, Any]:
    content = (content or "").strip()
    if not content:
        raise ProposalProtocolError("empty content")
    content = _extract_json(content)
    try:
        data = _json.loads(content)
    except _json.JSONDecodeError as exc:
        raise ProposalProtocolError(f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ProposalProtocolError("JSON root is not an object")
    return data


def _extract_json(text: str) -> str:
    text = text.strip()
    m = re.search(r"\{[\s\S]*\}", text)
    return m.group(0) if m else text


def _int_list(value: Any) -> list[int]:
    if not isinstance(value, list):
        return []
    result = []
    for v in value:
        try:
            result.append(int(v))
        except (TypeError, ValueError):
            pass
    return result
