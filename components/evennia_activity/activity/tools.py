from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from evennia.utils.create import create_object

from .definitions import ActivityDefinition, registry
from .models import ActiveActivity, ActivityClock, ActivityEvent


DEFAULT_CLOCK_KEY = "default"
DEFAULT_START_SECOND = 8 * 60 * 60
_RESOLVER_CLASS_CACHE: type | None = None
_RESOLVER_CLASS_KEY: str | None = None


def _get_resolver_class() -> type:
    """返回当前生效的 ActivityResolver 子类。

    从 settings.ACTIVITY_RESOLVER_CLASS 加载（dotted path）。
    加载失败时抛出明确错误——不静默回退到基类。
    """
    global _RESOLVER_CLASS_CACHE, _RESOLVER_CLASS_KEY
    dotted = getattr(settings, "ACTIVITY_RESOLVER_CLASS", None) or "activity.tools.ActivityResolver"
    if _RESOLVER_CLASS_CACHE is not None and _RESOLVER_CLASS_KEY == dotted:
        return _RESOLVER_CLASS_CACHE
    try:
        mod_name, cls_name = dotted.rsplit(".", 1)
        mod = import_module(mod_name)
        cls = getattr(mod, cls_name)
    except Exception as exc:
        raise ImportError(
            f"ACTIVITY_RESOLVER_CLASS={dotted!r} 无法加载: {exc}"
        ) from exc
    if not isinstance(cls, type) or not issubclass(cls, ActivityResolver):
        raise TypeError(
            f"ACTIVITY_RESOLVER_CLASS={dotted!r} 必须继承 ActivityResolver"
        )
    _RESOLVER_CLASS_CACHE = cls
    _RESOLVER_CLASS_KEY = dotted
    return cls


class ActivityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ActivityResult:
    ok: bool
    message: str
    activity: ActiveActivity | None = None
    event: ActivityEvent | None = None


@dataclass(frozen=True, slots=True)
class ClockAdvanceResult:
    clock: ActivityClock
    elapsed_real_seconds: float
    advanced_game_seconds: int


class ActivityTools:
    def clock(self) -> ActivityClock:
        defaults = {
            "current_second": DEFAULT_START_SECOND,
            "speed": float(getattr(settings, "ACTIVITY_DEFAULT_SPEED", 1.0)),
        }
        clock, _ = ActivityClock.objects.get_or_create(key=DEFAULT_CLOCK_KEY, defaults=defaults)
        return clock

    def now_second(self) -> int:
        return self.clock().current_second

    def format_time(self, second: int | None = None) -> str:
        return format_second(self.now_second() if second is None else second)

    def reset_real_tick(self, now=None) -> ActivityClock:
        clock = self.clock()
        clock.last_real_tick_at = now or timezone.now()
        clock.save(update_fields=["last_real_tick_at", "updated_at"])
        return clock

    def advance_from_real(self, now=None) -> ClockAdvanceResult:
        now = now or timezone.now()
        clock = self.clock()
        if clock.last_real_tick_at is None:
            clock.last_real_tick_at = now
            clock.save(update_fields=["last_real_tick_at", "updated_at"])
            return ClockAdvanceResult(clock, 0.0, 0)
        elapsed = max(0.0, (now - clock.last_real_tick_at).total_seconds())
        advanced = max(0, int(elapsed * float(clock.speed)))
        clock.last_real_tick_at = now
        if advanced:
            clock.current_second += advanced
            clock.save(update_fields=["current_second", "last_real_tick_at", "updated_at"])
        else:
            clock.save(update_fields=["last_real_tick_at", "updated_at"])
        return ClockAdvanceResult(clock, elapsed, advanced)

    def list_definitions(self) -> list[ActivityDefinition]:
        return registry.all()

    def start_activity(
        self,
        *,
        actor,
        activity_key: str,
        target=None,
        duration_seconds: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ActivityResult:
        definition = self._get_definition(activity_key)
        self._validate_locks(actor, definition.locks)
        now = self.now_second()
        duration = max(0, int(duration_seconds if duration_seconds is not None else definition.default_duration_seconds))
        with transaction.atomic():
            activity = ActiveActivity.objects.create(
                activity_key=definition.key,
                actor=actor,
                target=target,
                location=getattr(actor, "location", None),
                started_second=now,
                due_second=now + duration,
                locks=list(definition.locks),
                metadata=dict(metadata or {}),
            )
        if duration == 0:
            event = _get_resolver_class()(self).resolve(activity)
            return ActivityResult(True, event.body if event else "Activity resolved.", activity=activity, event=event)
        return ActivityResult(
            True,
            f"You start {definition.label}. It will finish at {self.format_time(activity.due_second)}.",
            activity=activity,
        )

    def running_for(self, actor) -> list[ActiveActivity]:
        return list(
            ActiveActivity.objects.filter(actor=actor, status=ActiveActivity.Status.RUNNING).order_by("due_second")
        )

    def unread_events_for(self, receiver, *, limit: int = 5) -> list[ActivityEvent]:
        return list(
            ActivityEvent.objects.filter(receiver=receiver, seen_at__isnull=True).order_by("-game_second", "-created_at")[
                :limit
            ]
        )

    def status_text(self, actor) -> str:
        lines = []
        running = self.running_for(actor)
        unread = self.unread_events_for(actor)
        if running:
            lines.append("Running activities:")
            lines.extend(
                f"#{activity.id} {activity.activity_key} until {self.format_time(activity.due_second)}"
                for activity in running
            )
        else:
            lines.append("No running activities.")
        if unread:
            lines.append("Unread events:")
            lines.extend(f"- {self.format_time(event.game_second)} - {event.body}" for event in unread)
        else:
            lines.append("No unread activity events.")
        return "\n".join(lines)

    def cancel_activity(self, *, actor, activity_id: int | str | None = None) -> ActivityResult:
        queryset = ActiveActivity.objects.filter(actor=actor, status=ActiveActivity.Status.RUNNING).order_by("due_second")
        if activity_id not in (None, ""):
            try:
                normalized_id = int(str(activity_id).strip())
            except (TypeError, ValueError):
                raise ActivityError("Activity id must be a number.") from None
            queryset = queryset.filter(id=normalized_id)
        activity = queryset.first()
        if not activity:
            return ActivityResult(False, "No running activity found.")
        activity.status = ActiveActivity.Status.CANCELED
        activity.completed_second = self.now_second()
        activity.save(update_fields=["status", "completed_second", "updated_at"])
        event = self.create_event(
            event_type="activity_canceled",
            receiver=actor,
            actor=actor,
            target=activity.target,
            location=activity.location,
            body=f"You stop {activity.activity_key}.",
            metadata={"activity_id": activity.id},
            broadcast=False,
        )
        return ActivityResult(True, event.body, activity=activity, event=event)

    def complete_due(self, *, limit: int = 100) -> list[ActivityEvent]:
        now = self.now_second()
        activities = list(
            ActiveActivity.objects.filter(status=ActiveActivity.Status.RUNNING, due_second__lte=now).order_by(
                "due_second", "created_at"
            )[:limit]
        )
        resolver = _get_resolver_class()(self)
        events = []
        for activity in activities:
            try:
                event = resolver.resolve(activity)
                if event:
                    events.append(event)
            except Exception:
                import logging
                logging.getLogger("activity").exception("complete_due: activity #%s failed", activity.id)
        return events

    def create_event(
        self,
        *,
        event_type: str,
        body: str,
        receiver=None,
        actor=None,
        target=None,
        location=None,
        game_second: int | None = None,
        metadata: dict[str, Any] | None = None,
        broadcast: bool = True,
    ) -> ActivityEvent:
        event = ActivityEvent.objects.create(
            event_type=event_type,
            receiver=receiver,
            actor=actor,
            target=target,
            location=location,
            game_second=self.now_second() if game_second is None else int(game_second),
            body=body,
            metadata=metadata or {},
        )
        if broadcast and location:
            location.msg_contents(body)
        elif receiver:
            receiver.msg(body)
        self._notify_event_subscribers(event)
        return event

    def _notify_event_subscribers(self, event: ActivityEvent) -> None:
        """Invoke optional integrations after persistence; one bad subscriber cannot break play."""

        for dotted_path in getattr(settings, "ACTIVITY_EVENT_SUBSCRIBERS", []) or []:
            try:
                module_name, attribute = dotted_path.rsplit(".", 1)
                callback = getattr(import_module(module_name), attribute)
                callback(event)
            except Exception:
                # Event storage and player-visible activity output are authoritative.
                # Optional observers must be safe to disable or repair independently.
                continue

    def mark_events_seen(self, receiver) -> list[ActivityEvent]:
        events = list(ActivityEvent.objects.filter(receiver=receiver, seen_at__isnull=True).order_by("-game_second"))
        seen_at = timezone.now()
        for event in events:
            event.seen_at = seen_at
            event.save(update_fields=["seen_at"])
        return events

    def advance_seconds(self, seconds: int) -> list[ActivityEvent]:
        clock = self.clock()
        clock.current_second += max(0, int(seconds))
        clock.save(update_fields=["current_second", "updated_at"])
        return self.complete_due()

    def _get_definition(self, activity_key: str) -> ActivityDefinition:
        try:
            return registry.get(activity_key)
        except KeyError as err:
            raise ActivityError(f"Unknown activity: {activity_key}") from err

    def _validate_locks(self, actor, locks: tuple[str, ...]) -> None:
        requested = set(locks)
        if not requested:
            return
        for activity in self.running_for(actor):
            overlap = requested.intersection(set(activity.locks or []))
            if overlap:
                raise ActivityError(
                    f"You are already using {', '.join(sorted(overlap))} until {self.format_time(activity.due_second)}."
                )


class ActivityResolver:
    def __init__(self, tools: ActivityTools):
        self.tools = tools

    def resolve(self, activity: ActiveActivity) -> ActivityEvent | None:
        with transaction.atomic():
            locked = (
                ActiveActivity.objects.select_for_update()
                .filter(pk=activity.pk, status=ActiveActivity.Status.RUNNING)
                .first()
            )
            if locked is None:
                return None

            method = getattr(self, f"_resolve_{locked.activity_key}", None)
            if method is None:
                locked.status = ActiveActivity.Status.FAILED
                locked.completed_second = self.tools.now_second()
                locked.save(update_fields=["status", "completed_second", "updated_at"])
                return self.tools.create_event(
                    event_type="activity_failed",
                    receiver=locked.actor,
                    actor=locked.actor,
                    target=locked.target,
                    location=locked.location,
                    body=f"{locked.activity_key} could not be completed.",
                    metadata={"activity_id": locked.id, "failure_code": "resolver_missing"},
                    broadcast=False,
                )

            try:
                # Use a savepoint so a database exception inside a host resolver
                # does not leave the outer row-lock transaction unusable.
                with transaction.atomic():
                    event = method(locked)
            except Exception:
                import logging
                logging.getLogger("activity").exception("_resolve_%s #%s failed", locked.activity_key, locked.pk)
                locked.status = ActiveActivity.Status.FAILED
                locked.completed_second = self.tools.now_second()
                locked.save(update_fields=["status", "completed_second", "updated_at"])
                return self.tools.create_event(
                    event_type="activity_failed",
                    receiver=locked.actor,
                    actor=locked.actor,
                    target=locked.target,
                    location=locked.location,
                    body=f"{locked.activity_key} failed due to an internal error.",
                    metadata={"activity_id": locked.id, "failure_code": "resolver_exception"},
                    broadcast=False,
                )

            locked.status = ActiveActivity.Status.COMPLETED
            locked.completed_second = self.tools.now_second()
            locked.save(update_fields=["status", "completed_second", "updated_at"])
            return event

    def _resolve_rest(self, activity: ActiveActivity) -> ActivityEvent:
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            target=activity.target,
            location=activity.location,
            body="You finish resting.",
            metadata={"activity_id": activity.id, "activity_key": activity.activity_key},
            broadcast=False,
        )

    def _resolve_cafeteria_meal(self, activity: ActiveActivity) -> ActivityEvent:
        item_name = (activity.metadata or {}).get("item") or "meal token"
        if activity.actor:
            create_object("typeclasses.objects.Object", key=item_name, location=activity.actor, home=activity.actor)
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            target=activity.target,
            location=activity.location,
            body=f"You finish getting {item_name}.",
            metadata={"activity_id": activity.id, "activity_key": activity.activity_key, "item": item_name},
            broadcast=False,
        )

    def _resolve_study(self, activity: ActiveActivity) -> ActivityEvent:
        note = (activity.metadata or {}).get("note") or "your notes"
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            target=activity.target,
            location=activity.location,
            body=f"You finish studying {note}.",
            metadata={"activity_id": activity.id, "activity_key": activity.activity_key, "note": note},
            broadcast=False,
        )

    def _resolve_gather_rumor(self, activity: ActiveActivity) -> ActivityEvent:
        target_name = activity.target.key if activity.target else "the area"
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            target=activity.target,
            location=activity.location,
            body=f"You finish gathering rumors about {target_name}.",
            metadata={"activity_id": activity.id, "activity_key": activity.activity_key},
            broadcast=False,
        )

    def _resolve_deliver_note(self, activity: ActiveActivity) -> ActivityEvent:
        target_name = activity.target.key if activity.target else "the target"
        note = (activity.metadata or {}).get("note") or "a short note"
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            target=activity.target,
            location=activity.location,
            body=f"You finish delivering {note} to {target_name}.",
            metadata={"activity_id": activity.id, "activity_key": activity.activity_key, "note": note},
            broadcast=False,
        )

    def _resolve_watch_door(self, activity: ActiveActivity) -> ActivityEvent:
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            target=activity.target,
            location=activity.location,
            body=f"{activity.actor.key if activity.actor else 'Someone'} finishes watching the entry.",
            metadata={"activity_id": activity.id, "activity_key": activity.activity_key},
            broadcast=False,
        )

    def _resolve_chat(self, activity: ActiveActivity) -> ActivityEvent:
        target_name = activity.target.key if activity.target else "someone nearby"
        dotted = str(getattr(settings, "ACTIVITY_RELATION_HOOK", "") or "").strip()
        if dotted and activity.actor and activity.target:
            try:
                module_name, attribute = dotted.rsplit(".", 1)
                callback = getattr(import_module(module_name), attribute)
                callback(actor=activity.actor, target=activity.target, activity=activity)
            except Exception:
                # Optional host hooks never invalidate the authoritative activity result.
                pass
        return self.tools.create_event(
            event_type="activity_completed",
            receiver=activity.actor,
            actor=activity.actor,
            target=activity.target,
            location=activity.location,
            body=f"You finish chatting with {target_name}.",
            metadata={"activity_id": activity.id, "activity_key": activity.activity_key},
            broadcast=False,
        )


def format_second(total: int) -> str:
    total = int(total or 0)
    day = total // 86400 + 1
    second = total % 86400
    hour = second // 3600
    minute = (second % 3600) // 60
    sec = second % 60
    if sec:
        return f"Day {day} {hour:02d}:{minute:02d}:{sec:02d}"
    return f"Day {day} {hour:02d}:{minute:02d}"


tools = ActivityTools()
