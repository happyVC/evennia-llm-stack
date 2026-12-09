"""Optional policy overlays that influence utility AI without owning it."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import import_module

from django.conf import settings


@dataclass(frozen=True, slots=True)
class PolicyOverlay:
    """Bounded soft/hard action preferences supplied by optional integrations."""

    preferred_tags: tuple[str, ...] = ()
    avoid_tags: tuple[str, ...] = ()
    attention_target_id: int | None = None
    forced_action_ids: tuple[str, ...] = ()
    blocked_action_ids: tuple[str, ...] = ()
    action_multipliers: dict[str, float] = field(default_factory=dict)
    priority_bias: float = 0.0
    expires_second: int | None = None
    source_revision: int = 0


EMPTY_POLICY_OVERLAY = PolicyOverlay()


def overlay_for(npc, profile, blackboard) -> PolicyOverlay:
    """Collect configured overlays; a failed optional provider cannot stop NPC life."""

    overlays: list[PolicyOverlay] = []
    for path in getattr(settings, "CRAWLERBRAIN_POLICY_PROVIDERS", ()) or ():
        try:
            provider = _load_provider(path)
            candidate = provider.get_overlay(npc=npc, profile=profile, blackboard=blackboard)
            if isinstance(candidate, PolicyOverlay):
                overlays.append(candidate)
        except Exception:
            continue
    return combine_overlays(overlays)


def combine_overlays(overlays: list[PolicyOverlay] | tuple[PolicyOverlay, ...]) -> PolicyOverlay:
    if not overlays:
        return EMPTY_POLICY_OVERLAY
    preferred: list[str] = []
    avoided: list[str] = []
    forced: list[str] = []
    blocked: list[str] = []
    attention_target_id = None
    expires: list[int] = []
    revision = 0
    priority_bias = 0.0
    multipliers: dict[str, float] = {}
    for overlay in overlays:
        _extend_unique(preferred, overlay.preferred_tags)
        _extend_unique(avoided, overlay.avoid_tags)
        _extend_unique(forced, overlay.forced_action_ids)
        _extend_unique(blocked, overlay.blocked_action_ids)
        if overlay.attention_target_id is not None:
            attention_target_id = overlay.attention_target_id
        if overlay.expires_second is not None:
            expires.append(int(overlay.expires_second))
        revision = max(revision, int(overlay.source_revision or 0))
        priority_bias += float(overlay.priority_bias or 0.0)
        for action_id, value in (overlay.action_multipliers or {}).items():
            normalized = str(action_id).strip()
            if not normalized:
                continue
            factor = max(0.0, min(5.0, float(value)))
            multipliers[normalized] = max(0.0, min(5.0, multipliers.get(normalized, 1.0) * factor))
    return PolicyOverlay(
        preferred_tags=tuple(preferred),
        avoid_tags=tuple(avoided),
        attention_target_id=attention_target_id,
        forced_action_ids=tuple(forced),
        blocked_action_ids=tuple(blocked),
        action_multipliers=multipliers,
        priority_bias=max(-5.0, min(5.0, priority_bias)),
        expires_second=min(expires) if expires else None,
        source_revision=revision,
    )


def _load_provider(path: str):
    if not isinstance(path, str) or "." not in path:
        raise ValueError(f"Invalid crawlerbrain policy provider path: {path!r}")
    module_name, class_name = path.rsplit(".", 1)
    provider_type = getattr(import_module(module_name), class_name)
    return provider_type()


def _extend_unique(destination: list[str], values) -> None:
    for value in values or ():
        normalized = str(value).strip().lower()
        if normalized and normalized not in destination:
            destination.append(normalized)
