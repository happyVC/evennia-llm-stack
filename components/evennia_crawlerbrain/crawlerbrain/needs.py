from __future__ import annotations

from typing import Any

from django.conf import settings


DEFAULT_NEEDS = {
    "hunger": 20.0,
    "thirst": 20.0,
    "energy": 80.0,
    "social": 50.0,
    "fun": 40.0,
    "stress": 10.0,
    "duty": 50.0,
}

DEFAULT_TRAITS = {
    "social": 0.5,
    "dutiful": 0.5,
    "lazy": 0.2,
    "curious": 0.4,
}

DEFAULT_ACTION_WEIGHTS = {
    "movement.wander": 1.0,
    "idle.look": 1.0,
    "needs.eat": 1.0,
    "needs.drink": 1.0,
    "needs.sleep": 1.0,
    "social.chat": 1.0,
    "activity.deliver_note": 1.0,
    "activity.watch_door": 1.0,
}

LOW_IS_URGENT = {"energy", "social", "fun"}


def disabled_need_keys() -> set[str]:
    """Return need keys disabled by the current game, normalized once per call."""

    return {
        str(key).strip().lower()
        for key in (getattr(settings, "CRAWLERBRAIN_DISABLED_NEEDS", ()) or ())
        if str(key).strip()
    }


def disabled_action_ids() -> set[str]:
    """Return action ids disabled by the current game."""

    return {
        str(action_id).strip()
        for action_id in (getattr(settings, "CRAWLERBRAIN_DISABLED_ACTION_IDS", ()) or ())
        if str(action_id).strip()
    }


def active_need_defaults() -> dict[str, float]:
    disabled = disabled_need_keys()
    return {key: value for key, value in DEFAULT_NEEDS.items() if key not in disabled}


def active_action_defaults() -> dict[str, float]:
    disabled = disabled_action_ids()
    return {key: value for key, value in DEFAULT_ACTION_WEIGHTS.items() if key not in disabled}


def is_need_enabled(key: str) -> bool:
    return str(key).strip().lower() not in disabled_need_keys()


def clamp(value: Any, low: float = 0.0, high: float = 100.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = low
    return max(low, min(high, number))


def merged_defaults(values: dict[str, Any] | None, defaults: dict[str, float]) -> dict[str, float]:
    merged = dict(defaults)
    for key, value in (values or {}).items():
        merged[str(key)] = clamp(value)
    return merged


def merged_active_needs(values: dict[str, Any] | None) -> dict[str, float]:
    disabled = disabled_need_keys()
    merged = active_need_defaults()
    for key, value in (values or {}).items():
        normalized = str(key).strip().lower()
        if normalized and normalized not in disabled:
            merged[normalized] = clamp(value)
    return merged


def ensure_defaults(profile):
    changed: list[str] = []
    needs = merged_active_needs(profile.needs)
    if needs != (profile.needs or {}):
        profile.needs = needs
        changed.append("needs")
    traits = dict(DEFAULT_TRAITS)
    for key, value in (profile.traits or {}).items():
        traits[str(key)] = max(0.0, min(1.0, float(value)))
    if traits != (profile.traits or {}):
        profile.traits = traits
        changed.append("traits")
    disabled_actions = disabled_action_ids()
    weights = active_action_defaults()
    for key, value in (profile.action_weights or {}).items():
        normalized = str(key).strip()
        if normalized and normalized not in disabled_actions:
            weights[normalized] = max(0.0, min(5.0, float(value)))
    if weights != (profile.action_weights or {}):
        profile.action_weights = weights
        changed.append("action_weights")
    if changed:
        profile.save(update_fields=[*changed, "updated_at"])
    return profile


def urgency(needs: dict[str, Any], key: str) -> float:
    key = str(key).strip().lower()
    if not is_need_enabled(key):
        return 0.0
    value = clamp((needs or {}).get(key, active_need_defaults().get(key, 0.0)))
    if key in LOW_IS_URGENT:
        return (100.0 - value) / 100.0
    return value / 100.0


def decay_needs(profile, elapsed_seconds: int = 60, status_tags=None):
    needs = merged_active_needs(profile.needs)
    elapsed = max(0.0, float(elapsed_seconds))
    configured_rates = getattr(settings, "CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR", None)
    if configured_rates is not None:
        rates = {
            str(key).strip().lower(): float(value)
            for key, value in (configured_rates or {}).items()
            if is_need_enabled(key)
        }
        statuses = status_tags
        if statuses is None:
            try:
                statuses = profile.npc.tags.get(category="status", return_list=True) or ()
            except Exception:
                statuses = ()
        overrides = getattr(settings, "CRAWLERBRAIN_STATE_DRIFT_OVERRIDES", {}) or {}
        for status in sorted(str(item).strip().lower() for item in statuses or () if str(item).strip()):
            for key, value in (overrides.get(status, {}) or {}).items():
                normalized = str(key).strip().lower()
                if is_need_enabled(normalized):
                    rates[normalized] = float(value)
        scale = elapsed / 3600.0
        for key, rate in rates.items():
            needs[key] = clamp(needs.get(key, active_need_defaults().get(key, 0.0)) + rate * scale)
    else:
        scale = elapsed / 60.0
        legacy_rates = {
            "hunger": 1.0,
            "thirst": 1.2,
            "energy": -0.8,
            "social": -0.5,
            "fun": -0.4,
            "stress": 0.2,
        }
        for key, rate in legacy_rates.items():
            if is_need_enabled(key):
                needs[key] = clamp(needs.get(key, active_need_defaults().get(key, 0.0)) + rate * scale)
    profile.needs = needs
    return needs


def apply_effects(profile, effects: dict[str, float] | None, *, source: str = "action"):
    if not effects:
        return profile.needs or {}
    needs = merged_active_needs(profile.needs)
    event_only = {
        str(key).strip().lower()
        for key in (getattr(settings, "CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS", ()) or ())
        if str(key).strip()
    }
    for key, value in effects.items():
        normalized = str(key).strip().lower()
        delta = float(value)
        if not normalized or not is_need_enabled(normalized):
            continue
        if normalized in event_only and delta > 0 and source != "event":
            continue
        needs[normalized] = clamp(needs.get(normalized, active_need_defaults().get(normalized, 0.0)) + delta)
    profile.needs = needs
    return needs
