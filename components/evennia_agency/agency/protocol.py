from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


VERSION = "agency.decision.v1"
GOAL_OPS = {"keep", "complete", "replace", "abandon"}
_FINAL_JSON_RE = re.compile(r"<final_json\b[^>]*>(.*?)</final_json\s*>", re.I | re.S)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.I | re.S)
_THINK_RE = re.compile(r"<(?:think|reasoning|analysis)\b[^>]*>.*?</(?:think|reasoning|analysis)\s*>", re.I | re.S)


class AgencyProtocolError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class AgencyDecision:
    motive_id: int
    goal_op: str
    action_id: str
    target_id: int | None = None
    params: dict[str, Any] = field(default_factory=dict)
    speech: str = ""
    new_goal_candidate_key: str = ""
    review_after_seconds: int = 60

    def as_dict(self):
        return {
            "version": VERSION,
            "motive_id": self.motive_id,
            "goal_op": self.goal_op,
            "action_id": self.action_id,
            "target_id": self.target_id,
            "params": dict(self.params),
            "speech": self.speech,
            "new_goal_candidate_key": self.new_goal_candidate_key,
            "review_after_seconds": self.review_after_seconds,
        }


def decision_schema(goal_candidate_keys=()):
    goal_candidate_keys = sorted(
        {
            str(key or "").strip().lower()
            for key in goal_candidate_keys
            if str(key or "").strip()
        }
    )
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "version": {"type": "string", "const": VERSION},
            "motive_id": {"type": "integer", "minimum": 1},
            "goal_op": {"type": "string", "enum": sorted(GOAL_OPS)},
            "action_id": {"type": "string", "minLength": 1, "maxLength": 96},
            "target_id": {"type": ["integer", "null"], "minimum": 1},
            "params": {"type": "object", "maxProperties": 8},
            "speech": {"type": "string", "maxLength": 480},
            "new_goal_candidate_key": {
                "type": "string",
                "maxLength": 96,
                "description": (
                    "Must be the empty string unless goal_op is replace. "
                    "For replace, choose one registered key."
                ),
            },
            "review_after_seconds": {"type": "integer", "minimum": 1, "maximum": 86400},
        },
        "required": [
            "version",
            "motive_id",
            "goal_op",
            "action_id",
            "target_id",
            "params",
            "speech",
            "new_goal_candidate_key",
            "review_after_seconds",
        ],
    }
    schema["allOf"] = [
        {
            "if": {"properties": {"goal_op": {"const": "replace"}}},
            "then": {
                "properties": {
                    "new_goal_candidate_key": (
                        {"type": "string", "enum": goal_candidate_keys}
                        if goal_candidate_keys
                        else {"type": "string", "minLength": 1}
                    )
                }
            },
            "else": {
                "properties": {
                    "new_goal_candidate_key": {"type": "string", "const": ""}
                }
            },
        }
    ]
    return schema


def parse_decision(
    content,
    *,
    motive_id,
    allowed_action_ids,
    allowed_target_ids,
    allowed_goal_candidate_keys=(),
):
    if "\ufffd" in str(content or ""):
        raise AgencyProtocolError("Model output contains invalid Unicode.")
    data = _loads_object(content)
    unknown = set(data).difference(
        {
            "version",
            "motive_id",
            "goal_op",
            "action_id",
            "target_id",
            "params",
            "speech",
            "new_goal_candidate_key",
            "review_after_seconds",
        }
    )
    if unknown:
        raise AgencyProtocolError(f"Unknown decision fields: {', '.join(sorted(unknown))}")
    if str(data.get("version") or "") != VERSION:
        raise AgencyProtocolError("Unsupported Agency decision version.")
    parsed_motive = _integer(data.get("motive_id"), "motive_id", 1, 2_000_000_000)
    if parsed_motive != int(motive_id):
        raise AgencyProtocolError("Decision motive_id does not match the current motive.")
    goal_op = str(data.get("goal_op") or "").strip().lower()
    if goal_op not in GOAL_OPS:
        raise AgencyProtocolError("Unsupported goal_op.")
    action_id = str(data.get("action_id") or "").strip()
    if action_id not in set(allowed_action_ids):
        raise AgencyProtocolError(f"Unknown or unavailable ActionSpec: {action_id or '<empty>'}")
    target_id = data.get("target_id")
    if target_id is not None:
        target_id = _integer(target_id, "target_id", 1, 2_000_000_000)
        if target_id not in {int(value) for value in allowed_target_ids}:
            raise AgencyProtocolError(f"Unknown or unavailable target_id: {target_id}")
    params = data.get("params")
    if not isinstance(params, dict) or len(params) > 8:
        raise AgencyProtocolError("params must be an object with at most 8 fields.")
    new_goal_key = str(data.get("new_goal_candidate_key") or "").strip().lower()
    if goal_op == "replace":
        if new_goal_key not in set(allowed_goal_candidate_keys):
            raise AgencyProtocolError("replace requires a registered new_goal_candidate_key.")
    elif new_goal_key:
        raise AgencyProtocolError("new_goal_candidate_key is only allowed with replace.")
    speech = str(data.get("speech") or "").strip()
    if len(speech) > 480:
        raise AgencyProtocolError("speech exceeds 480 characters.")
    return AgencyDecision(
        motive_id=parsed_motive,
        goal_op=goal_op,
        action_id=action_id,
        target_id=target_id,
        params=params,
        speech=speech,
        new_goal_candidate_key=new_goal_key,
        review_after_seconds=_integer(
            data.get("review_after_seconds", 60),
            "review_after_seconds",
            1,
            86400,
        ),
    )


def _integer(value, field_name, minimum, maximum):
    if isinstance(value, bool):
        raise AgencyProtocolError(f"{field_name} must be an integer.")
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise AgencyProtocolError(f"{field_name} must be an integer.") from None
    if not minimum <= value <= maximum:
        raise AgencyProtocolError(f"{field_name} is out of range.")
    return value


def _loads_object(content):
    content = str(content or "").strip()
    if not content:
        raise AgencyProtocolError("Model output was empty.")
    candidates = [content]
    candidates.extend(_FINAL_JSON_RE.findall(content))
    cleaned = _THINK_RE.sub("", content)
    candidates.extend(_FENCE_RE.findall(cleaned))
    candidates.extend(_balanced_objects(cleaned))
    for candidate in reversed(candidates):
        try:
            value = json.loads(candidate.strip())
        except (json.JSONDecodeError, AttributeError):
            continue
        if isinstance(value, dict) and (
            value.get("version") == VERSION or "action_id" in value
        ):
            return value
    raise AgencyProtocolError("Model output was not one Agency JSON object.")


def _balanced_objects(text):
    values = []
    for start, char in enumerate(text):
        if char != "{":
            continue
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            char = text[index]
            if escaped:
                escaped = False
                continue
            if char == "\\" and in_string:
                escaped = True
                continue
            if char == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    values.append(text[start : index + 1])
                    break
    return values
