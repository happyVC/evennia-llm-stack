"""Evidence adapters preserve their source namespace and their host's time unit."""
from django.db.models import Q


class ActivityEvidenceSource:
    """Reusable adapter for the Stack's existing seconds-based ActivityEvent stream."""

    key = "activity.event"

    def collect(self, npc, *, after, cutoff_game_second, limit=8):
        from activity.models import ActivityEvent
        rows = ActivityEvent.objects.filter(id__gt=after, game_second__lte=cutoff_game_second).filter(
            Q(actor=npc) | Q(target=npc) | Q(receiver=npc)).order_by("id")[:limit]
        return [{"id": e.pk, "ref": f"{self.key}:{e.pk}", "text": e.body,
                 "occurred_game_second": e.game_second, "known_game_second": e.game_second,
                 "type": e.event_type, "required": True} for e in rows if e.body]

    def visible(self, npc, ref, *, cutoff_game_second):
        from activity.models import ActivityEvent
        if not ref.startswith(self.key + ":"):
            return False
        return ActivityEvent.objects.filter(pk=int(ref.split(":")[1]),
            game_second__lte=cutoff_game_second).filter(Q(actor=npc) | Q(target=npc) | Q(receiver=npc)).exists()
