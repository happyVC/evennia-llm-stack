"""Evidence-backed experience candidates and explicit LLMStore promotion."""

from __future__ import annotations

from activity.models import ActivityEvent
from django.db import transaction
from llmagent.models import RPExperienceCandidate


class ExperienceError(ValueError):
    pass


def create_candidates(*, npc, target, candidates: list[dict], source_revision: int) -> list[RPExperienceCandidate]:
    created = []
    participant_ids = {npc.id}
    if target is not None:
        participant_ids.add(target.id)
    valid_events = {
        event.id: event
        for event in ActivityEvent.objects.filter(id__in=[event_id for item in candidates for event_id in item["event_ids"]])
    }
    for item in candidates:
        event_ids = list(item["event_ids"])
        if len(valid_events) < len(event_ids) or any(event_id not in valid_events for event_id in event_ids):
            raise ExperienceError("Experience evidence event does not exist.")
        for event_id in event_ids:
            event = valid_events[event_id]
            event_participants = {event.actor_id, event.target_id, event.receiver_id}
            if not participant_ids.intersection(event_participants):
                raise ExperienceError("Experience evidence is not relevant to this RP scene.")
        created.append(
            RPExperienceCandidate.objects.create(
                npc=npc,
                target=target,
                summary=item["summary"],
                evidence_event_ids=event_ids,
                source_revision=source_revision,
            )
        )
    return created


def promote(candidate: RPExperienceCandidate):
    with transaction.atomic():
        candidate = RPExperienceCandidate.objects.select_for_update().select_related("npc", "target").get(id=candidate.id)
        if candidate.status != RPExperienceCandidate.Status.CANDIDATE:
            raise ExperienceError("Only pending experience candidates can be promoted.")
        events = list(ActivityEvent.objects.filter(id__in=candidate.evidence_event_ids))
        if len(events) != len(candidate.evidence_event_ids):
            raise ExperienceError("Cannot promote without all evidence events.")
        from llmstore.tools import tools as llmstore_tools

        memory = llmstore_tools.remember(caller=candidate.npc, body=candidate.summary, target=candidate.target)
        candidate.status = RPExperienceCandidate.Status.PROMOTED
        candidate.promoted_memory_id = memory.id
        candidate.save(update_fields=["status", "promoted_memory_id", "updated_at"])
        return memory
