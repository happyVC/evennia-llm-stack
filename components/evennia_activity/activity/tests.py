from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError
from django.test import override_settings
from django.utils import timezone
from evennia.utils.create import create_script
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest

from activity.models import ActiveActivity, ActivityClock, ActivityEvent
from activity.scripts import ActivityHeartbeatScript
from activity.tools import ActivityError, ActivityResolver, tools as activity_tools
from activity.commands import CmdActivity, CmdClock


class FailingActivityResolver(ActivityResolver):
    """Exercise the resolver savepoint and failure event path."""

    def _resolve_rest(self, activity):
        raise IntegrityError("simulated host resolver failure")


def record_chat_relation_hook(*, actor, target, activity):
    """Host-hook fixture proving the core has no implicit relation import."""

    actor.db.test_chat_relation_hook = {
        "target_id": target.id,
        "activity_id": activity.id,
    }


class ActivityModelTests(EvenniaTest):
    def test_clock_initializes_and_formats(self):
        self.assertEqual(activity_tools.format_time(), "Day 1 08:00")
        clock = ActivityClock.objects.get(key="default")
        self.assertEqual(clock.current_second, 8 * 60 * 60)
        self.assertEqual(clock.speed, float(getattr(settings, "ACTIVITY_DEFAULT_SPEED", 1.0)))

    def test_advance_from_real_uses_speed(self):
        base = timezone.now()
        clock = activity_tools.clock()
        clock.last_real_tick_at = base
        clock.speed = 1.0
        clock.save(update_fields=["last_real_tick_at", "speed", "updated_at"])

        result = activity_tools.advance_from_real(base + timedelta(seconds=12))
        self.assertEqual(result.advanced_game_seconds, 12)
        self.assertEqual(ActivityClock.objects.get(key="default").current_second, 8 * 60 * 60 + 12)

    def test_heartbeat_start_resets_real_tick_without_catching_up(self):
        old = timezone.now() - timedelta(hours=2)
        clock = activity_tools.clock()
        clock.last_real_tick_at = old
        clock.save(update_fields=["last_real_tick_at", "updated_at"])

        script = create_script(ActivityHeartbeatScript, key="activity_test_heartbeat", autostart=False)
        script.at_start()
        clock.refresh_from_db()
        self.assertEqual(clock.current_second, 8 * 60 * 60)
        self.assertGreater(clock.last_real_tick_at, old)

    def test_start_activity_creates_running_activity(self):
        result = activity_tools.start_activity(actor=self.char1, activity_key="cafeteria_meal")
        self.assertTrue(result.ok)
        activity = ActiveActivity.objects.get(activity_key="cafeteria_meal")
        self.assertEqual(activity.status, ActiveActivity.Status.RUNNING)
        self.assertEqual(activity.due_second, 8 * 60 * 60 + 10 * 60)
        self.assertIn("hands", activity.locks)

    def test_conflicting_locks_are_rejected(self):
        activity_tools.start_activity(actor=self.char1, activity_key="cafeteria_meal")
        with self.assertRaises(ActivityError):
            activity_tools.start_activity(actor=self.char1, activity_key="study")

    def test_complete_due_cafeteria_meal_creates_item_and_event(self):
        activity_tools.start_activity(actor=self.char1, activity_key="cafeteria_meal")
        clock = activity_tools.clock()
        clock.current_second += 10 * 60
        clock.save(update_fields=["current_second", "updated_at"])

        events = activity_tools.complete_due()
        activity = ActiveActivity.objects.get(activity_key="cafeteria_meal")
        self.assertEqual(activity.status, ActiveActivity.Status.COMPLETED)
        self.assertTrue(any(event.body == "You finish getting meal token." for event in events))
        self.assertTrue(any(obj.key == "meal token" for obj in self.char1.contents))

    @override_settings(ACTIVITY_RESOLVER_CLASS="activity.tests.FailingActivityResolver")
    def test_host_resolver_database_error_marks_activity_failed(self):
        result = activity_tools.start_activity(actor=self.char1, activity_key="rest")
        clock = activity_tools.clock()
        clock.current_second = result.activity.due_second
        clock.save(update_fields=["current_second", "updated_at"])

        events = activity_tools.complete_due()
        result.activity.refresh_from_db()
        self.assertEqual(result.activity.status, ActiveActivity.Status.FAILED)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].metadata["failure_code"], "resolver_exception")

    def test_cancel_activity_records_event(self):
        result = activity_tools.start_activity(actor=self.char1, activity_key="rest")
        cancel = activity_tools.cancel_activity(actor=self.char1, activity_id=result.activity.id)
        self.assertTrue(cancel.ok)
        result.activity.refresh_from_db()
        self.assertEqual(result.activity.status, ActiveActivity.Status.CANCELED)
        self.assertTrue(ActivityEvent.objects.filter(receiver=self.char1, event_type="activity_canceled").exists())

    @override_settings(ACTIVITY_RELATION_HOOK="activity.tests.record_chat_relation_hook")
    def test_chat_relation_side_effect_requires_explicit_host_hook(self):
        result = activity_tools.start_activity(
            actor=self.char1,
            target=self.char2,
            activity_key="chat",
        )
        clock = activity_tools.clock()
        clock.current_second = result.activity.due_second
        clock.save(update_fields=["current_second", "updated_at"])

        activity_tools.complete_due()

        self.assertEqual(
            self.char1.db.test_chat_relation_hook,
            {"target_id": self.char2.id, "activity_id": result.activity.id},
        )

    def test_heartbeat_repeat_advances_and_completes_due(self):
        script = create_script(ActivityHeartbeatScript, key="activity_test_repeat", autostart=False)
        base = timezone.now() - timedelta(seconds=700)
        clock = activity_tools.clock()
        clock.last_real_tick_at = base
        clock.save(update_fields=["last_real_tick_at", "updated_at"])
        activity_tools.start_activity(actor=self.char1, activity_key="cafeteria_meal")

        script.at_repeat()
        activity = ActiveActivity.objects.get(activity_key="cafeteria_meal")
        self.assertEqual(activity.status, ActiveActivity.Status.COMPLETED)


class ActivityCommandTests(EvenniaCommandTest):
    def test_clock_command(self):
        self.call(CmdClock(), "", "Day 1 08:00", caller=self.char1)

    def test_activity_list_command(self):
        expected = (
            "- rest: rest quietly for 5 minutes\n"
            "- cafeteria_meal: get a meal in the cafeteria after 10 minutes\n"
            "- study: study for 45 minutes\n"
            "- gather_rumor: gather a rumor from a target after 5 minutes\n"
            "- deliver_note: deliver a short note to a target after 4 minutes\n"
            "- watch_door: watch the current entry for 2 minutes"
        )
        self.call(CmdActivity(), "/list", expected, caller=self.char1)

    def test_activity_start_and_status_commands(self):
        self.call(CmdActivity(), "/start cafeteria_meal", "You start getting a cafeteria meal. It will finish at Day 1 08:10.", caller=self.char1)
        self.call(CmdActivity(), "", "Running activities:\n#1 cafeteria_meal until Day 1 08:10\nNo unread activity events.", caller=self.char1)

    def test_activity_stop_command(self):
        activity_tools.start_activity(actor=self.char1, activity_key="rest")
        self.call(CmdActivity(), "/stop", "You stop rest.", caller=self.char1)

    def test_activity_events_command_marks_events_seen(self):
        activity_tools.create_event(
            event_type="activity_completed",
            receiver=self.char1,
            actor=self.char1,
            location=self.room1,
            body="You finish resting.",
            broadcast=False,
        )
        self.call(CmdActivity(), "/events", "Day 1 08:00 - You finish resting.", caller=self.char1)
        self.assertFalse(ActivityEvent.objects.filter(receiver=self.char1, seen_at__isnull=True).exists())

    def test_activity_advance_builder_command(self):
        self.char1.permissions.add("Builder")
        activity_tools.start_activity(actor=self.char1, activity_key="watch_door")
        self.call(
            CmdActivity(),
            "/advance 120",
            "Char finishes watching the entry.|Advanced activity clock by 120 second(s). Resolved 1 event(s).",
            caller=self.char1,
        )

