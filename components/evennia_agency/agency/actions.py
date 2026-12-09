from __future__ import annotations

from typing import Any

from crawlerbrain.actions.registry import get_registry
from crawlerbrain.brain import ActionStep, Executor


class AgencyActionError(ValueError):
    pass


def action_candidates():
    """Return the shared ActionSpec subset explicitly exposed to Agency."""

    return [
        spec
        for spec in get_registry().all()
        if "agency" in {str(tag).strip().lower() for tag in spec.tags}
    ]


def execute_action(*, npc, action_id, target=None, params=None, decision_id=None):
    candidates = {spec.id: spec for spec in action_candidates()}
    try:
        spec = candidates[str(action_id or "").strip()]
    except KeyError as err:
        raise AgencyActionError(f"Unknown or unavailable Agency ActionSpec: {action_id}") from err
    values = _resolve_params(spec, target=target, supplied=params or {})
    execution = spec.execution
    if execution.kind == "command" and execution.command == "$exit":
        raise AgencyActionError("Agency actions may not use the dynamic $exit command.")
    if execution.kind == "activity":
        metadata = dict(values.get("metadata") or {})
        if decision_id is not None:
            metadata["agency_decision_id"] = int(decision_id)
        values["metadata"] = metadata
    step = ActionStep(
        kind=execution.kind,
        command=execution.command or execution.activity_key,
        reason=f"agency decision #{decision_id or 'runtime'}",
        action_id=spec.id,
        params=values,
        effects=spec.effects,
        cooldown_seconds=spec.cooldown_seconds,
    )
    return Executor().execute(npc, step)


def _resolve_params(spec, *, target, supplied: dict[str, Any]):
    declared = {param.name: param for param in spec.params}
    unknown = set(supplied).difference(declared)
    if unknown:
        raise AgencyActionError(f"Unknown ActionSpec params: {', '.join(sorted(unknown))}")
    values: dict[str, Any] = {}
    for name, param in declared.items():
        if _is_target_param(param) and target is not None:
            value = target
        elif name in supplied:
            value = supplied[name]
        else:
            value = param.default
        if param.required and value in (None, ""):
            raise AgencyActionError(f"Required ActionSpec param is missing: {name}")
        if value is not None:
            values[name] = _coerce(value, param.type, name)
    if spec.execution.target_param and target is not None:
        values[spec.execution.target_param] = target
    return values


def _is_target_param(param):
    return str(param.type).lower() in {"character", "object"} or str(param.role).lower() in {
        "target",
        "recipient",
    }


def _coerce(value, type_name, field_name):
    type_name = str(type_name or "text").strip().lower()
    if type_name in {"character", "object"}:
        if not hasattr(value, "id"):
            raise AgencyActionError(f"{field_name} must be a server-resolved object.")
        return value
    if type_name in {"int", "integer"}:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise AgencyActionError(f"{field_name} must be an integer.") from None
    if type_name in {"float", "number"}:
        try:
            return float(value)
        except (TypeError, ValueError):
            raise AgencyActionError(f"{field_name} must be numeric.") from None
    if type_name in {"bool", "boolean"}:
        if not isinstance(value, bool):
            raise AgencyActionError(f"{field_name} must be boolean.")
        return value
    text = str(value)
    if len(text) > 480:
        raise AgencyActionError(f"{field_name} exceeds 480 characters.")
    return text
