"""Activity-event to LLMNPC wake routing.  This module never calls a model."""

from __future__ import annotations

from django.conf import settings

from ..models import LLMAgentProfile
from .wake import tools as wake_tools


def handle_activity_event(event) -> None:
    """Queue only explicit recipients/targets and prevent generated-message loops."""

    if not getattr(settings, "RP_EVENT_ROUTER_ENABLED", False):
        return
    metadata = event.metadata if isinstance(event.metadata, dict) else {}
    if metadata.get("rp_wake_created") or metadata.get("llm_generated") or metadata.get("reaction_depth", 0) >= 1:
        return
    candidate_ids = {obj.id for obj in (event.receiver, event.target) if obj is not None}
    if not candidate_ids:
        return
    profiles = LLMAgentProfile.objects.filter(active=True, npc_id__in=candidate_ids).select_related("npc")
    for profile in profiles:
        priority = 80 if profile.npc_id == getattr(event.target, "id", None) else 60
        wake_tools.enqueue_from_event(event, npc=profile.npc, priority=priority)
