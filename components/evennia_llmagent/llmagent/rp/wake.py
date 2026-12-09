"""Durable RP wake requests and the process-local Deferred waiters they serve."""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from hashlib import sha256

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet import defer

from activity.tools import tools as activity_tools

from ..dispatcher import LLMAgentQueueFullError
from ..models import RPWakeRequest
from .state import ensure_roleplay_state


class RPWakeTools:
    """Persist wake work first; Deferreds only represent callers in this process."""

    def __init__(self):
        self._waiters: dict[int, list[defer.Deferred]] = defaultdict(list)
        self._clients: dict[int, object] = {}

    def enqueue_direct(self, *, npc, actor=None, text: str, event_type: str = "sayto", client=None):
        """Record a player-facing wake and immediately give the scheduler a chance to run it."""

        event = activity_tools.create_event(
            event_type="player_sayto",
            receiver=None,
            actor=actor,
            target=npc,
            location=getattr(npc, "location", None),
            body=text,
            metadata={"rp_wake_created": True, "source_event_type": event_type},
            broadcast=False,
        )
        request = self.enqueue(
            npc=npc,
            actor=actor,
            location=getattr(npc, "location", None),
            kind=RPWakeRequest.Kind.DIRECT,
            priority=100,
            text=text,
            event_id=event.id,
            metadata={"event_type": event_type, "player_facing": True},
        )
        waiter = defer.Deferred()
        self._waiters[request.id].append(waiter)
        if client is not None:
            self._clients[request.id] = client
        from .scheduler import scheduler

        scheduler.pump()
        return waiter

    def enqueue_from_event(self, event, *, npc, priority: int = 60):
        """Create or merge a background wake from an ActivityEvent."""

        return self.enqueue(
            npc=npc,
            actor=event.actor,
            location=event.location,
            kind=RPWakeRequest.Kind.EVENT,
            priority=priority,
            text=event.body,
            event_id=event.id,
            metadata={"event_type": event.event_type, "player_facing": False},
        )

    def enqueue(
        self,
        *,
        npc,
        actor=None,
        location=None,
        kind: str,
        priority: int,
        text: str,
        event_id: int | None = None,
        metadata: dict | None = None,
    ) -> RPWakeRequest:
        """Coalesce equivalent pending work without making model calls in this transaction."""

        now = timezone.now()
        state = ensure_roleplay_state(npc)
        dedupe_key = self._dedupe_key(npc=npc, actor=actor, kind=kind, text=text)
        expires = now + timedelta(seconds=self._expiry_seconds(kind))
        with transaction.atomic():
            existing = (
                RPWakeRequest.objects.select_for_update()
                .filter(npc=npc, dedupe_key=dedupe_key, status=RPWakeRequest.Status.PENDING)
                .order_by("id")
                .first()
            )
            if existing:
                event_ids = list(existing.event_ids or [])
                if event_id and event_id not in event_ids:
                    event_ids.append(event_id)
                existing.event_ids = event_ids
                existing.priority = max(existing.priority, int(priority))
                existing.expires_real_at = max(existing.expires_real_at or expires, expires)
                existing.metadata = {**(existing.metadata or {}), **(metadata or {})}
                existing.save(update_fields=["event_ids", "priority", "expires_real_at", "metadata"])
                return existing
            try:
                max_pending = max(1, int(getattr(settings, "RP_MAX_PENDING", 64)))
            except (TypeError, ValueError):
                max_pending = 64
            if RPWakeRequest.objects.filter(status=RPWakeRequest.Status.PENDING).count() >= max_pending:
                raise LLMAgentQueueFullError("The durable LLMNPC wake queue is full.")
            if state.activation == state.Activation.COLD:
                state.activation = state.Activation.WARM
            state.pending_salience = min(1000, state.pending_salience + int(priority))
            if actor is not None:
                state.last_player_seen_second = self._game_second()
            state.save(update_fields=["activation", "pending_salience", "last_player_seen_second", "updated_at"])
            return RPWakeRequest.objects.create(
                npc=npc,
                actor=actor,
                location=location,
                kind=kind,
                priority=int(priority),
                event_ids=[event_id] if event_id else [],
                input_text=(text or "")[:2000],
                dedupe_key=dedupe_key,
                context_revision=state.revision,
                scene_location_id=getattr(location, "id", None),
                due_real_at=now,
                expires_real_at=expires,
                metadata=metadata or {},
            )

    def settle(self, request_id: int, result) -> None:
        for waiter in self._waiters.pop(int(request_id), []):
            if not waiter.called:
                waiter.callback(result)
        self._clients.pop(int(request_id), None)

    def fail(self, request_id: int, failure) -> None:
        for waiter in self._waiters.pop(int(request_id), []):
            if not waiter.called:
                waiter.errback(failure)
        self._clients.pop(int(request_id), None)

    def client_for(self, request_id: int):
        return self._clients.get(int(request_id))

    def _expiry_seconds(self, kind: str) -> int:
        key = "RP_DIRECT_EXPIRES_REAL_SECONDS" if kind == RPWakeRequest.Kind.DIRECT else "RP_EVENT_EXPIRES_REAL_SECONDS"
        try:
            return max(5, int(getattr(settings, key, 300)))
        except (TypeError, ValueError):
            return 300

    @staticmethod
    def _dedupe_key(*, npc, actor, kind: str, text: str) -> str:
        raw = f"{npc.id}:{getattr(actor, 'id', '')}:{kind}:{(text or '').strip().lower()}"
        return sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _game_second() -> int:
        try:
            return int(activity_tools.now_second())
        except Exception:
            return 0


tools = RPWakeTools()
