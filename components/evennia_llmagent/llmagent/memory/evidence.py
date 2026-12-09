from __future__ import annotations

from django.conf import settings
from django.db.models import Q

from activity.models import ActivityEvent


DEFAULT_EXCLUDED_TYPES = {
    "scene_frame_updated",
    "activity_started",
    "activity_completed",
}


def collect_evidence(request) -> list[ActivityEvent]:
    """Return a bounded, chronological, participant-only evidence snapshot."""

    limit = _bounded_int("LLMAGENT_MEMORY_MAX_EVENTS", 40, 1, 200)
    excluded = set(DEFAULT_EXCLUDED_TYPES)
    configured = getattr(settings, "LLMAGENT_MEMORY_EXCLUDED_EVENT_TYPES", ()) or ()
    if isinstance(configured, str):
        configured = (configured,)
    excluded.update(str(item).strip() for item in configured if str(item).strip())
    query = (
        ActivityEvent.objects.filter(
            id__gte=max(1, int(request.evidence_start_event_id)),
            id__lte=max(0, int(request.evidence_end_event_id)),
        )
        .filter(Q(actor_id=request.npc_id) | Q(target_id=request.npc_id) | Q(receiver_id=request.npc_id))
        .exclude(event_type__in=excluded)
        .order_by("-id")[: max(limit * 3, limit)]
    )
    selected = []
    seen = set()
    for event in query:
        body = " ".join(str(event.body or "").split())
        if not body:
            continue
        fingerprint = (event.event_type, body.casefold())
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        selected.append(event)
        if len(selected) >= limit:
            break
    return list(reversed(selected))


def serialize_evidence(events: list[ActivityEvent]) -> list[dict]:
    return [
        {
            "event_id": event.id,
            "event_type": event.event_type,
            "game_second": event.game_second,
            "actor_id": event.actor_id,
            "target_id": event.target_id,
            "receiver_id": event.receiver_id,
            "location_id": event.location_id,
            "body": " ".join(str(event.body or "").split())[:2000],
        }
        for event in events
    ]


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))
