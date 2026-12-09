from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from llmagent.protocol import LLMAgentProtocolError, _loads_json_object


VERSION = "scene.proposal.v1"


class SceneProtocolError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SceneProposalDecision:
    speech: str = ""
    action_id: str = ""
    target_ids: tuple[int, ...] = ()
    params: dict[str, Any] = field(default_factory=dict)


def proposal_schema(action_ids=(), target_ids=()):
    actions = sorted({str(value) for value in action_ids if str(value)})
    targets = sorted({int(value) for value in target_ids})
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "version": {"type": "string", "const": VERSION},
            "speech": {"type": "string", "maxLength": 1200},
            "action_id": {
                "type": "string",
                "enum": ["", *actions],
                "maxLength": 96,
            },
            "target_ids": {
                "type": "array",
                "items": {"type": "integer", "enum": targets},
                "maxItems": 16,
                "uniqueItems": True,
            },
            "params": {"type": "object", "maxProperties": 12},
        },
        "required": [
            "version",
            "speech",
            "action_id",
            "target_ids",
            "params",
        ],
    }


def parse_proposal(content, *, allowed_action_ids=(), allowed_target_ids=()):
    if "\ufffd" in str(content or ""):
        raise SceneProtocolError("Model output contains invalid Unicode.")
    try:
        data = _loads_json_object(str(content or ""))
    except LLMAgentProtocolError as err:
        raise SceneProtocolError(str(err)) from err
    allowed_fields = {
        "version",
        "speech",
        "action_id",
        "target_ids",
        "params",
    }
    unknown = set(data) - allowed_fields
    missing = allowed_fields - set(data)
    if unknown or missing:
        raise SceneProtocolError(
            f"Invalid proposal fields: missing={sorted(missing)} unknown={sorted(unknown)}"
        )
    if data["version"] != VERSION:
        raise SceneProtocolError("Unsupported Scene proposal version.")
    speech = str(data["speech"] or "").strip()
    if len(speech) > 1200:
        raise SceneProtocolError("Scene proposal speech is too long.")
    action_id = str(data["action_id"] or "").strip()
    if action_id not in set(allowed_action_ids) | {""}:
        raise SceneProtocolError("Scene proposal selected an unavailable action.")
    target_ids = data["target_ids"]
    if not isinstance(target_ids, list) or len(target_ids) > 16:
        raise SceneProtocolError("target_ids must be a bounded list.")
    try:
        target_ids = tuple(int(value) for value in target_ids)
    except (TypeError, ValueError) as err:
        raise SceneProtocolError("target_ids must contain integers.") from err
    if len(target_ids) != len(set(target_ids)):
        raise SceneProtocolError("target_ids contains duplicates.")
    if not set(target_ids).issubset({int(value) for value in allowed_target_ids}):
        raise SceneProtocolError("Scene proposal selected an unavailable target.")
    params = data["params"]
    if not isinstance(params, dict) or len(params) > 12:
        raise SceneProtocolError("params must be a bounded object.")
    if not action_id and (target_ids or params):
        raise SceneProtocolError("A speech-only proposal cannot include targets or params.")
    return SceneProposalDecision(
        speech=speech,
        action_id=action_id,
        target_ids=target_ids,
        params=dict(params),
    )
