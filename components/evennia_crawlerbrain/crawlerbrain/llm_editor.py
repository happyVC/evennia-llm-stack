from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .actions.registry import get_registry
from .needs import ensure_defaults


class LLMEditError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class LLMEditResult:
    ok: bool
    message: str


def apply_llm_patch(profile, patch: dict[str, Any]) -> LLMEditResult:
    if not isinstance(patch, dict):
        raise LLMEditError("LLM patch must be a JSON object.")
    ensure_defaults(profile)
    registry = get_registry()
    known_actions = {action.id for action in registry.all()}

    weight_patch = patch.get("action_weight_patch") or {}
    if weight_patch and not isinstance(weight_patch, dict):
        raise LLMEditError("action_weight_patch must be an object.")
    weights = dict(profile.action_weights or {})
    for action_id, value in weight_patch.items():
        if action_id not in known_actions:
            raise LLMEditError(f"Unknown action_id in weight patch: {action_id}")
        weights[action_id] = max(0.1, min(3.0, float(value)))

    daily_plan = patch.get("daily_plan")
    if daily_plan is not None:
        if not isinstance(daily_plan, list):
            raise LLMEditError("daily_plan must be a list.")
        normalized_plan = []
        existing_hard_anchors = [
            item for item in (profile.daily_plan or []) if isinstance(item, dict) and item.get("hard_anchor")
        ]
        existing_hard_anchor_ids = {str(item.get("anchor_id")) for item in existing_hard_anchors if item.get("anchor_id")}
        for item in daily_plan:
            if not isinstance(item, dict):
                raise LLMEditError("daily_plan entries must be objects.")
            action_id = str(item.get("action_id") or "")
            if action_id not in known_actions:
                raise LLMEditError(f"Unknown action_id in daily_plan: {action_id}")
            earliest = max(0, int(item.get("earliest_second", 0) or 0))
            due = item.get("due_second")
            due = int(due) if due is not None else None
            if due is not None and due < earliest:
                raise LLMEditError("daily_plan due_second cannot be before earliest_second.")
            anchor_id = str(item.get("anchor_id") or "").strip()
            if anchor_id and anchor_id in existing_hard_anchor_ids:
                raise LLMEditError("LLM patch cannot rewrite an existing hard_anchor.")
            normalized_plan.append(
                {
                    "action_id": action_id,
                    "earliest_second": earliest,
                    "due_second": due,
                    "priority": max(0, min(100, int(item.get("priority", 50) or 50))),
                    "hard_anchor": bool(item.get("hard_anchor", False)),
                    "anchor_id": anchor_id,
                    "note": str(item.get("note") or "")[:160],
                }
            )
        profile.daily_plan = existing_hard_anchors + normalized_plan
        profile.plan_revision += 1

    profile.action_weights = weights
    profile.llm_patches = [
        {"action_weight_patch": weight_patch, "daily_plan": daily_plan, "notes": patch.get("notes", "")}
    ] + list(profile.llm_patches or [])[:9]
    profile.last_error = ""
    profile.save(update_fields=["action_weights", "daily_plan", "plan_revision", "llm_patches", "last_error", "updated_at"])
    return LLMEditResult(True, "LLM patch applied.")
