from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any


ALLOWED_INTENTS = {"say", "sayto", "remember", "start_activity", "pin_easy", "none"}
DECISION_TEMPLATE = (
    '{"intent":"sayto","target":"Player","text":"Short in-character line.",'
    '"reason":"Short reason."}'
)
RP_DECISION_VERSION = "rp.decision.v1"
RP_DECISION_TEMPLATE = (
    '{"version":"rp.decision.v1",'
    '"visible_action":{"kind":"sayto","text":"<in-character reply>"}}'
)
_RP_PATCH_FIELDS = {
    "scene_goal",
    "stance",
    "attention_target_id",
    "preferred_tags",
    "avoid_tags",
    "open_threads",
    "interrupt_triggers",
    "ttl_game_seconds",
    "base_revision",
    "plan_patch",
    "commitment_ops",
    "experience_candidates",
}

_FINAL_JSON_RE = re.compile(r"<final_json\b[^>]*>(.*?)</final_json\s*>", re.IGNORECASE | re.DOTALL)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
_REASONING_BLOCK_RE = re.compile(
    r"<(?P<tag>think|reasoning|analysis)\b[^>]*>.*?</(?P=tag)\s*>",
    re.IGNORECASE | re.DOTALL,
)


class LLMAgentProtocolError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class RoleplayPatch:
    """Validated, short-lived roleplay direction with no world-fact writes."""

    scene_goal: str | None = None
    stance: str | None = None
    attention_target_id: int | None = None
    preferred_tags: list[str] | None = None
    avoid_tags: list[str] | None = None
    open_threads: list[str] | None = None
    interrupt_triggers: list[str] | None = None
    ttl_game_seconds: int | None = None
    base_revision: int | None = None
    plan_patch: dict[str, Any] | None = None
    commitment_ops: list[dict[str, Any]] | None = None
    experience_candidates: list[dict[str, Any]] | None = None


@dataclass(frozen=True, slots=True)
class LLMAgentDecision:
    intent: str
    target: str = ""
    text: str = ""
    activity_key: str = ""
    command: str = ""
    memory: str = ""
    reason: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    rp_patch: RoleplayPatch | None = None
    resolution_stage: str = ""


def parse_decision(
    content: str,
    *,
    allowed_intents: list[str] | tuple[str, ...] | None = None,
    require_rp: bool = False,
) -> LLMAgentDecision:
    if "\ufffd" in str(content or ""):
        raise LLMAgentProtocolError("Model output contains invalid Unicode replacement characters.")
    data = _loads_json_object(content)
    if data.get("version") == RP_DECISION_VERSION or "visible_action" in data:
        return _parse_rp_envelope(data, allowed_intents=allowed_intents)
    if require_rp:
        raise LLMAgentProtocolError("RP mode requires a rp.decision.v1 envelope.")
    allowed = set(allowed_intents or ALLOWED_INTENTS).intersection(ALLOWED_INTENTS)
    intent = str(data.get("intent") or data.get("action") or "").strip().lower()
    if intent not in allowed:
        raise LLMAgentProtocolError(f"Intent is not allowed: {intent or '<empty>'}")
    return LLMAgentDecision(
        intent=intent,
        target=str(data.get("target") or "").strip(),
        text=str(data.get("text") or data.get("content") or data.get("message") or "").strip(),
        activity_key=str(data.get("activity_key") or data.get("activity") or "").strip().lower(),
        command=str(data.get("command") or "").strip(),
        memory=str(data.get("memory") or data.get("body") or "").strip(),
        reason=str(data.get("reason") or "").strip(),
        metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
    )


def _parse_rp_envelope(data: dict[str, Any], *, allowed_intents: list[str] | tuple[str, ...] | None) -> LLMAgentDecision:
    version = str(data.get("version") or "").strip()
    if version != RP_DECISION_VERSION:
        raise LLMAgentProtocolError(f"Unsupported RP decision version: {version or '<empty>'}")
    unknown = set(data).difference({"version", "visible_action", "rp_patch"})
    if unknown:
        raise LLMAgentProtocolError(f"Unknown RP decision fields: {', '.join(sorted(unknown))}")

    visible = data.get("visible_action")
    if visible is None:
        visible = {"kind": "none"}
    if not isinstance(visible, dict):
        raise LLMAgentProtocolError("RP visible_action must be an object.")
    visible_unknown = set(visible).difference({"kind", "text", "target", "target_id"})
    if visible_unknown:
        raise LLMAgentProtocolError(f"Unknown visible_action fields: {', '.join(sorted(visible_unknown))}")
    intent = str(visible.get("kind") or "none").strip().lower()
    allowed = set(allowed_intents or ALLOWED_INTENTS).intersection(ALLOWED_INTENTS)
    if intent not in {"say", "sayto", "none"} or intent not in allowed:
        raise LLMAgentProtocolError(f"RP visible action is not allowed: {intent or '<empty>'}")
    text = _bounded_text(visible.get("text"), "visible_action.text", maximum=1200)
    if intent in {"say", "sayto"} and not text:
        raise LLMAgentProtocolError("RP visible speech requires non-empty text.")
    metadata: dict[str, Any] = {}
    target_id = _optional_positive_int(visible.get("target_id"), "visible_action.target_id")
    if target_id is not None:
        metadata["visible_target_id"] = target_id
    patch = _parse_roleplay_patch(data.get("rp_patch"))
    return LLMAgentDecision(
        intent=intent,
        target=_bounded_text(visible.get("target"), "visible_action.target", maximum=80),
        text=text,
        reason="rp_envelope",
        metadata=metadata,
        rp_patch=patch,
    )


def _parse_roleplay_patch(value: Any) -> RoleplayPatch | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise LLMAgentProtocolError("rp_patch must be an object.")
    unknown = set(value).difference(_RP_PATCH_FIELDS)
    if unknown:
        raise LLMAgentProtocolError(f"Unknown or unsafe rp_patch fields: {', '.join(sorted(unknown))}")
    if not value:
        return None
    return RoleplayPatch(
        scene_goal=_optional_bounded_text(value.get("scene_goal"), "rp_patch.scene_goal", maximum=320),
        stance=_optional_bounded_text(value.get("stance"), "rp_patch.stance", maximum=80),
        attention_target_id=_optional_positive_int(value.get("attention_target_id"), "rp_patch.attention_target_id"),
        preferred_tags=_optional_string_list(value.get("preferred_tags"), "rp_patch.preferred_tags", maximum_items=8, item_maximum=48),
        avoid_tags=_optional_string_list(value.get("avoid_tags"), "rp_patch.avoid_tags", maximum_items=8, item_maximum=48),
        open_threads=_optional_string_list(value.get("open_threads"), "rp_patch.open_threads", maximum_items=6, item_maximum=160),
        interrupt_triggers=_optional_string_list(
            value.get("interrupt_triggers"), "rp_patch.interrupt_triggers", maximum_items=6, item_maximum=48
        ),
        ttl_game_seconds=_optional_bounded_int(value.get("ttl_game_seconds"), "rp_patch.ttl_game_seconds", minimum=1, maximum=86400),
        base_revision=_optional_bounded_int(value.get("base_revision"), "rp_patch.base_revision", minimum=0, maximum=2_000_000_000),
        plan_patch=_optional_plan_patch(value.get("plan_patch")),
        commitment_ops=_optional_commitment_ops(value.get("commitment_ops")),
        experience_candidates=_optional_experience_candidates(value.get("experience_candidates")),
    )


def _optional_experience_candidates(value: Any) -> list[dict[str, Any]] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > 3:
        raise LLMAgentProtocolError("rp_patch.experience_candidates must contain at most 3 entries.")
    candidates = []
    for item in value:
        if not isinstance(item, dict) or set(item).difference({"summary", "event_ids"}):
            raise LLMAgentProtocolError("Experience candidate must contain only summary and event_ids.")
        event_ids = item.get("event_ids")
        if not isinstance(event_ids, list) or not event_ids or len(event_ids) > 5:
            raise LLMAgentProtocolError("Experience candidate requires 1 to 5 event_ids.")
        normalized_ids = []
        for event_id in event_ids:
            parsed = _optional_positive_int(event_id, "experience event_id")
            if parsed not in normalized_ids:
                normalized_ids.append(parsed)
        candidates.append(
            {"summary": _bounded_text(item.get("summary"), "experience summary", maximum=480), "event_ids": normalized_ids}
        )
    return candidates


def _optional_commitment_ops(value: Any) -> list[dict[str, Any]] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > 3:
        raise LLMAgentProtocolError("rp_patch.commitment_ops must contain at most 3 entries.")
    operations = []
    for item in value:
        if not isinstance(item, dict):
            raise LLMAgentProtocolError("commitment operation must be an object.")
        unknown = set(item).difference(
            {"op", "action_id", "summary", "target_id", "earliest_second", "due_second", "priority", "interruptible"}
        )
        if unknown:
            raise LLMAgentProtocolError(f"Unknown commitment fields: {', '.join(sorted(unknown))}")
        if str(item.get("op") or "").strip().lower() != "create":
            raise LLMAgentProtocolError("Only commitment create operations are allowed.")
        earliest = _optional_bounded_int(item.get("earliest_second"), "commitment earliest_second", minimum=0, maximum=31_536_000)
        due = _optional_bounded_int(item.get("due_second"), "commitment due_second", minimum=0, maximum=31_536_000)
        if due is not None and earliest is not None and due < earliest:
            raise LLMAgentProtocolError("commitment due_second cannot be before earliest_second.")
        operations.append(
            {
                "op": "create",
                "action_id": _bounded_text(item.get("action_id"), "commitment action_id", maximum=96),
                "summary": _bounded_text(item.get("summary"), "commitment summary", maximum=320),
                "target_id": _optional_positive_int(item.get("target_id"), "commitment target_id"),
                "earliest_second": earliest,
                "due_second": due,
                "priority": _optional_bounded_int(item.get("priority"), "commitment priority", minimum=1, maximum=100) or 70,
                "interruptible": bool(item.get("interruptible", True)),
            }
        )
    return operations


def _optional_plan_patch(value: Any) -> dict[str, Any] | None:
    """Validate shape and bounds here; the crawler capability registry validates ids later."""

    if value is None:
        return None
    if not isinstance(value, dict):
        raise LLMAgentProtocolError("rp_patch.plan_patch must be an object.")
    unknown = set(value).difference({"action_weight_patch", "daily_plan", "notes"})
    if unknown:
        raise LLMAgentProtocolError(f"Unknown plan_patch fields: {', '.join(sorted(unknown))}")
    normalized: dict[str, Any] = {}
    weights = value.get("action_weight_patch")
    if weights is not None:
        if not isinstance(weights, dict) or len(weights) > 8:
            raise LLMAgentProtocolError("plan_patch.action_weight_patch must contain at most 8 entries.")
        clean_weights: dict[str, float] = {}
        for action_id, weight in weights.items():
            key = _bounded_text(action_id, "plan_patch.action_weight_patch key", maximum=96)
            try:
                numeric = float(weight)
            except (TypeError, ValueError):
                raise LLMAgentProtocolError("plan_patch action weight must be numeric.") from None
            if not 0.1 <= numeric <= 3.0:
                raise LLMAgentProtocolError("plan_patch action weight must be between 0.1 and 3.0.")
            clean_weights[key] = numeric
        normalized["action_weight_patch"] = clean_weights
    daily_plan = value.get("daily_plan")
    if daily_plan is not None:
        if not isinstance(daily_plan, list) or len(daily_plan) > 12:
            raise LLMAgentProtocolError("plan_patch.daily_plan must contain at most 12 entries.")
        clean_plan = []
        for item in daily_plan:
            if not isinstance(item, dict):
                raise LLMAgentProtocolError("plan_patch.daily_plan entries must be objects.")
            unknown_item = set(item).difference({"action_id", "earliest_second", "due_second", "priority", "hard_anchor", "anchor_id", "note"})
            if unknown_item:
                raise LLMAgentProtocolError(f"Unknown daily plan fields: {', '.join(sorted(unknown_item))}")
            if bool(item.get("hard_anchor", False)):
                raise LLMAgentProtocolError("LLM plan_patch cannot create or rewrite hard anchors.")
            entry = {
                "action_id": _bounded_text(item.get("action_id"), "plan_patch action_id", maximum=96),
                "earliest_second": _optional_bounded_int(item.get("earliest_second"), "plan earliest_second", minimum=0, maximum=31_536_000) or 0,
                "priority": _optional_bounded_int(item.get("priority"), "plan priority", minimum=0, maximum=100) or 50,
                "hard_anchor": False,
                "anchor_id": _bounded_text(item.get("anchor_id"), "plan anchor_id", maximum=64),
                "note": _bounded_text(item.get("note"), "plan note", maximum=160),
            }
            due = _optional_bounded_int(item.get("due_second"), "plan due_second", minimum=0, maximum=31_536_000)
            if due is not None and due < entry["earliest_second"]:
                raise LLMAgentProtocolError("plan due_second cannot be before earliest_second.")
            entry["due_second"] = due
            clean_plan.append(entry)
        normalized["daily_plan"] = clean_plan
    notes = value.get("notes")
    if notes is not None:
        normalized["notes"] = _bounded_text(notes, "plan_patch.notes", maximum=240)
    return normalized


def _optional_bounded_text(value: Any, field_name: str, *, maximum: int) -> str | None:
    if value is None:
        return None
    return _bounded_text(value, field_name, maximum=maximum)


def _bounded_text(value: Any, field_name: str, *, maximum: int) -> str:
    text = str(value or "").strip()
    if len(text) > maximum:
        raise LLMAgentProtocolError(f"{field_name} exceeds {maximum} characters.")
    return text


def _optional_positive_int(value: Any, field_name: str) -> int | None:
    if value is None:
        return None
    return _optional_bounded_int(value, field_name, minimum=1, maximum=2_000_000_000)


def _optional_bounded_int(value: Any, field_name: str, *, minimum: int, maximum: int) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise LLMAgentProtocolError(f"{field_name} must be an integer.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise LLMAgentProtocolError(f"{field_name} must be an integer.") from None
    if number < minimum or number > maximum:
        raise LLMAgentProtocolError(f"{field_name} must be between {minimum} and {maximum}.")
    return number


def _optional_string_list(value: Any, field_name: str, *, maximum_items: int, item_maximum: int) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise LLMAgentProtocolError(f"{field_name} must be a list.")
    if len(value) > maximum_items:
        raise LLMAgentProtocolError(f"{field_name} may contain at most {maximum_items} values.")
    normalized: list[str] = []
    for item in value:
        text = _bounded_text(item, field_name, maximum=item_maximum)
        if text and text not in normalized:
            normalized.append(text)
    return normalized


def repair_prompt(
    invalid_content: str,
    parse_error: str,
    allowed_intents: list[str] | tuple[str, ...],
    *,
    require_rp: bool = False,
) -> str:
    allowed = ", ".join(intent for intent in allowed_intents if intent in ALLOWED_INTENTS)
    if require_rp:
        protocol_name = "rp.decision.v1 LLMNPC protocol"
        template = RP_DECISION_TEMPLATE
        rules = (
            "Only visible_action kind say, sayto, or none is allowed. "
            "Keep rp_patch omitted unless a short-lived scene-direction change is necessary."
        )
    else:
        protocol_name = "legacy LLMNPC intent protocol"
        template = DECISION_TEMPLATE
        rules = "say and sayto are immediate messages, not activities. Do not claim success or mutate state directly."
    return (
        f"Repair the following output into exactly one JSON object for the {protocol_name}.\n"
        f"Allowed intents: {allowed}.\n"
        f"Use this template and keep compact JSON only: {template}\n"
        f"Rules: {rules}\n\n"
        f"Parse error:\n{parse_error}\n\n"
        f"Invalid output:\n{invalid_content}"
    )


def sanitize_model_output(content: str) -> str:
    """Remove explicit reasoning blocks before parsing or second-stage reuse."""

    return _REASONING_BLOCK_RE.sub("", content or "").strip()


def _loads_json_object(content: str) -> dict[str, Any]:
    content = (content or "").strip()
    if not content:
        raise LLMAgentProtocolError("Model output was empty.")
    try:
        value = json.loads(content)
    except json.JSONDecodeError as direct_error:
        last_error: json.JSONDecodeError | None = direct_error
    else:
        if not isinstance(value, dict):
            raise LLMAgentProtocolError("Model output JSON must be an object.")
        return value

    cleaned = sanitize_model_output(content)
    candidate_groups = (
        _FINAL_JSON_RE.findall(content),
        _JSON_FENCE_RE.findall(cleaned),
        _balanced_json_objects(cleaned),
    )
    fallback_value: dict[str, Any] | None = None
    for candidates in candidate_groups:
        for candidate in reversed(candidates):
            try:
                value = json.loads(candidate.strip())
            except json.JSONDecodeError as err:
                last_error = err
                continue
            if isinstance(value, dict):
                if "intent" in value or "action" in value:
                    return value
                if fallback_value is None:
                    fallback_value = value

    if fallback_value is not None:
        return fallback_value

    if not any(candidate_groups):
        raise LLMAgentProtocolError("Model output was not JSON.") from None
    raise LLMAgentProtocolError(f"Model JSON could not be parsed: {last_error}") from last_error


def _balanced_json_objects(text: str) -> list[str]:
    candidates: list[str] = []
    for start, character in enumerate(text):
        if character != "{":
            continue
        candidate = _balanced_object_at(text, start)
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def _balanced_object_at(text: str, start: int) -> str | None:
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        character = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
            if depth < 0:
                return None
    return None
