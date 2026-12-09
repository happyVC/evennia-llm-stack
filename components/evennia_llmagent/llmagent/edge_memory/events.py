from __future__ import annotations

from django.conf import settings

from llmagent.models import LLMAgentProfile

from .facade import facade


def handle_activity_event(event):
    """Turn explicit sleep/milestone events into DB-only retain outbox work."""

    if not bool(getattr(settings, "LLMAGENT_EDGE_MEMORY_ENABLED", False)):
        return None
    metadata = (
        dict(event.metadata or {})
        if isinstance(getattr(event, "metadata", None), dict)
        else {}
    )
    event_type = str(getattr(event, "event_type", "") or "").lower()
    activity_key = str(metadata.get("activity_key") or "").lower()
    trigger_keys = {
        str(value).strip().lower()
        for value in getattr(
            settings,
            "LLMAGENT_EDGE_MEMORY_TRIGGER_ACTIVITY_KEYS",
            ("sleep",),
        )
    }
    trigger = str(
        metadata.get("edge_memory_trigger")
        or metadata.get("memory_trigger")
        or ""
    ).strip().lower()
    if not trigger:
        if activity_key in trigger_keys:
            # Namespaced host keys may still resolve through the event-type
            # fallback below without teaching the Stack a project vocabulary.
            trigger = "sleep" if "sleep" in activity_key else "milestone"
        elif event_type in {"conversation_ended", "agency_goal_terminal"}:
            trigger = "milestone"
        elif "sleep" in event_type and any("sleep" in key for key in trigger_keys):
            trigger = "sleep"
        else:
            return None
    candidate_ids = []
    for obj in (
        getattr(event, "receiver", None),
        getattr(event, "actor", None),
        getattr(event, "target", None),
    ):
        obj_id = getattr(obj, "id", None)
        if obj_id and obj_id not in candidate_ids:
            candidate_ids.append(obj_id)
    rows = []
    profiles = LLMAgentProfile.objects.filter(
        npc_id__in=candidate_ids,
        active=True,
    ).select_related("npc")
    for profile in profiles:
        operation = facade.queue_unclaimed(
            npc=profile.npc,
            trigger=trigger,
            source_ref=f"activity-trigger-{event.id}-npc-{profile.npc_id}",
        )
        if operation is not None:
            rows.append(operation)
    return rows
