"""Persistent RP state helpers with revision-safe patch application."""

from __future__ import annotations

from django.db import transaction

from llmagent.models import RoleplayState
from llmagent.protocol import RoleplayPatch


class RoleplayStateError(ValueError):
    """Raised when an RP state patch is invalid for the current NPC state."""


def ensure_roleplay_state(npc) -> RoleplayState:
    state, _ = RoleplayState.objects.get_or_create(npc=npc)
    return state


def current_game_second() -> int:
    try:
        from activity.tools import tools as activity_tools

        return int(activity_tools.now_second())
    except Exception:
        return 0


def apply_roleplay_patch(
    *,
    npc,
    patch: RoleplayPatch,
    expected_revision: int | None = None,
) -> RoleplayState:
    """Apply one validated patch atomically, rejecting stale model results."""

    with transaction.atomic():
        state = RoleplayState.objects.select_for_update().get_or_create(npc=npc)[0]
        required_revision = patch.base_revision if patch.base_revision is not None else expected_revision
        if required_revision is not None and state.revision != required_revision:
            raise RoleplayStateError(
                f"LLMNPC RP response was discarded because revision {required_revision} is stale; current revision is {state.revision}."
            )

        update_fields: list[str] = []
        for field_name in ("scene_goal", "stance", "preferred_tags", "avoid_tags", "open_threads", "interrupt_triggers"):
            value = getattr(patch, field_name)
            if value is not None:
                setattr(state, field_name, value)
                update_fields.append(field_name)

        if patch.attention_target_id is not None:
            from evennia.objects.models import ObjectDB

            target = ObjectDB.objects.filter(id=patch.attention_target_id).first()
            if target is None:
                raise RoleplayStateError(f"Unknown RP attention target id: {patch.attention_target_id}")
            state.attention_target = target
            update_fields.append("attention_target")

        now_second = current_game_second()
        if patch.ttl_game_seconds is not None:
            state.intent_expires_second = now_second + patch.ttl_game_seconds
            update_fields.append("intent_expires_second")
        state.activation = RoleplayState.Activation.HOT
        state.last_llm_second = now_second
        state.revision += 1
        update_fields.extend(["activation", "last_llm_second", "revision", "updated_at"])
        state.save(update_fields=sorted(set(update_fields)))
        return state


def refresh_activation(*, warm_after_seconds: int = 20 * 60, cold_after_seconds: int = 2 * 60 * 60) -> int:
    """Demote expired scene focus by game time; this never wakes a model."""

    now = current_game_second()
    changed = 0
    for state in RoleplayState.objects.all().iterator():
        previous = state.activation
        expired_intent = state.intent_expires_second is not None and state.intent_expires_second <= now
        if expired_intent:
            state.scene_goal = ""
            state.stance = ""
            state.attention_target = None
            state.preferred_tags = []
            state.avoid_tags = []
            state.open_threads = []
            state.interrupt_triggers = []
            state.scene_summary = ""
            state.intent_expires_second = None
            state.activation = RoleplayState.Activation.WARM
            state.revision += 1
        last_seen = state.last_player_seen_second or state.last_llm_second
        if last_seen is not None and now - last_seen >= cold_after_seconds:
            state.activation = RoleplayState.Activation.COLD
        elif last_seen is not None and now - last_seen >= warm_after_seconds and state.activation == RoleplayState.Activation.HOT:
            state.activation = RoleplayState.Activation.WARM
        if state.activation != previous or expired_intent:
            state.save(
                update_fields=[
                    "activation",
                    "scene_goal",
                    "stance",
                    "attention_target",
                    "preferred_tags",
                    "avoid_tags",
                    "open_threads",
                    "interrupt_triggers",
                    "scene_summary",
                    "intent_expires_second",
                    "revision",
                    "updated_at",
                ]
            )
            changed += 1
    return changed
