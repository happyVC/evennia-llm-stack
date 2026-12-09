from django.conf import settings
from evennia.utils.create import create_object as _create_object
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest
from django.test import override_settings

from crawlerbrain.commands import CmdCrawler
from crawlerbrain.actions.registry import get_registry
from crawlerbrain.brain import BlackboardBuilder
from crawlerbrain.llm_editor import LLMEditError, apply_llm_patch
from crawlerbrain.models import EasyNPCProfile
from crawlerbrain.needs import apply_effects, decay_needs
from crawlerbrain.policy import PolicyOverlay, combine_overlays
from crawlerbrain.tools import tools as crawler_tools
from crawlerbrain.utility import UtilitySelector


def create_object(typeclass, *args, **kwargs):
    """Resolve the host game's ordinary NPC typeclass for portable tests."""

    if typeclass == "typeclasses.characters.NPC":
        typeclass = getattr(
            settings,
            "CRAWLERBRAIN_NPC_TYPECLASS",
            getattr(settings, "BASE_CHARACTER_TYPECLASS", "typeclasses.characters.Character"),
        )
    return _create_object(typeclass, *args, **kwargs)


_COMPONENT_TEST_SETTINGS = {
    "CRAWLERBRAIN_ACTION_MODULES": (
        "crawlerbrain.actions.builtin",
        "activity.crawler_actions",
    ),
    "CRAWLERBRAIN_POLICY_PROVIDERS": (),
    "CRAWLERBRAIN_DISABLED_NEEDS": (),
    "CRAWLERBRAIN_DISABLED_ACTION_IDS": (),
    "CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR": None,
    "CRAWLERBRAIN_STATE_DRIFT_OVERRIDES": {},
    "CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS": (),
}


@override_settings(**_COMPONENT_TEST_SETTINGS)
class CrawlerBrainToolTests(EvenniaTest):
    def test_tick_profile_produces_legal_action(self):
        npc = create_object("typeclasses.characters.NPC", key="Wanderer", location=self.room1, home=self.room1)
        crawler_tools.ensure_profile(npc)
        results = crawler_tools.tick(npc=npc)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].ok)
        self.assertTrue(EasyNPCProfile.objects.get(npc=npc).last_action)

    def test_pinned_directive_preempts_wander(self):
        npc = create_object("typeclasses.characters.NPC", key="Pinned", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        crawler_tools.pin_directive(npc, {"command": "look", "priority": 100}, source="test")
        results = crawler_tools.tick(npc=npc)
        profile.refresh_from_db()
        self.assertTrue(results[0].ok)
        self.assertEqual(profile.current_goal, "pinned")
        self.assertEqual(profile.last_action, "look")

    def test_immobile_npc_does_not_move(self):
        npc = create_object("typeclasses.characters.NPC", key="Sleeper", location=self.room1, home=self.room1)
        npc.tags.add("unconscious", category="status")
        crawler_tools.ensure_profile(npc)
        results = crawler_tools.tick(npc=npc)
        self.assertFalse(results[0].ok)
        self.assertEqual(npc.location, self.room1)

    def test_working_npc_is_immobile_until_activity_completion(self):
        npc = create_object("typeclasses.characters.NPC", key="Worker", location=self.room1, home=self.room1)
        npc.tags.add("working", category="status")
        crawler_tools.ensure_profile(npc)
        results = crawler_tools.tick(npc=npc)
        self.assertFalse(results[0].ok)
        self.assertEqual(npc.location, self.room1)

    def test_wander_uses_existing_exit(self):
        npc = create_object("typeclasses.characters.NPC", key="Walker", location=self.room1, home=self.room1)
        crawler_tools.ensure_profile(npc)
        results = crawler_tools.tick(npc=npc)
        self.assertTrue(results[0].ok)
        self.assertIn(results[0].command, {"out", "look"})

    def test_train_goal_falls_back_when_no_adjacent_trainer(self):
        npc = create_object("typeclasses.characters.NPC", key="Student", location=self.room1, home=self.room1)
        crawler_tools.set_goal(npc, "train_skill", priority=80, metadata={"skill": "unarmed"})
        results = crawler_tools.tick(npc=npc)
        profile = EasyNPCProfile.objects.get(npc=npc)
        self.assertTrue(results[0].ok)
        self.assertEqual(profile.current_goal, "train_skill")
        self.assertEqual(profile.last_action, "look")

    def test_train_goal_moves_to_adjacent_trainer(self):
        self.room2.db.skill_training = "unarmed"
        npc = create_object("typeclasses.characters.NPC", key="Trainee", location=self.room1, home=self.room1)
        crawler_tools.set_goal(npc, "train_skill", priority=80, metadata={"skill": "unarmed"})
        results = crawler_tools.tick(npc=npc)
        self.assertTrue(results[0].ok)
        self.assertEqual(npc.location, self.room2)

    def test_registry_loads_activity_actions(self):
        action_ids = {action.id for action in get_registry().all()}
        self.assertIn("needs.sleep", action_ids)
        self.assertIn("activity.deliver_note", action_ids)

    def test_hungry_npc_selects_eat_with_food_affordance(self):
        self.room1.db.crawler_affordances = ["cafeteria"]
        npc = create_object("typeclasses.characters.NPC", key="Hungry", location=self.room1, home=self.room1)
        crawler_tools.ensure_profile(npc)
        crawler_tools.set_need(npc, "hunger", 95)
        results = crawler_tools.tick(npc=npc)
        profile = EasyNPCProfile.objects.get(npc=npc)
        self.assertTrue(results[0].ok)
        self.assertEqual(profile.current_goal, "needs.eat")
        self.assertLess(profile.needs["hunger"], 95)
        self.assertEqual(results[0].command, "activity:cafeteria_meal")

    def test_low_energy_npc_selects_sleep(self):
        npc = create_object("typeclasses.characters.NPC", key="Tired", location=self.room1, home=self.room1)
        crawler_tools.ensure_profile(npc)
        crawler_tools.set_need(npc, "energy", 5)
        results = crawler_tools.tick(npc=npc)
        profile = EasyNPCProfile.objects.get(npc=npc)
        self.assertTrue(results[0].ok)
        self.assertEqual(profile.current_goal, "needs.sleep")
        self.assertEqual(results[0].command, "activity:rest")

    def test_action_weight_changes_choice(self):
        npc = create_object("typeclasses.characters.NPC", key="Weighted", location=self.room1, home=self.room1)
        crawler_tools.ensure_profile(npc)
        crawler_tools.set_need(npc, "energy", 45)
        crawler_tools.set_action_weight(npc, "needs.sleep", 3.0)
        results = crawler_tools.tick(npc=npc)
        profile = EasyNPCProfile.objects.get(npc=npc)
        self.assertTrue(results[0].ok)
        self.assertEqual(profile.current_goal, "needs.sleep")

    def test_deliver_note_starts_npc_owned_activity(self):
        npc = create_object("typeclasses.characters.NPC", key="Courier", location=self.room1, home=self.room1)
        target = create_object("typeclasses.characters.NPC", key="Receiver", location=self.room1, home=self.room1)
        crawler_tools.ensure_profile(npc)
        self.room1.db.crawler_affordances = ["note_source"]
        crawler_tools.set_need(npc, "duty", 95)
        crawler_tools.set_action_weight(npc, "activity.deliver_note", 3.0)
        results = crawler_tools.tick(npc=npc)
        profile = EasyNPCProfile.objects.get(npc=npc)
        self.assertTrue(results[0].ok)
        self.assertEqual(profile.current_goal, "activity.deliver_note")
        self.assertEqual(results[0].command, "activity:deliver_note")
        self.assertTrue(profile.current_activity_id)

    def test_completed_activity_clears_current_activity_marker(self):
        npc = create_object("typeclasses.characters.NPC", key="Rest Marker", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        crawler_tools.set_need(npc, "energy", 1)
        results = crawler_tools.tick(npc=npc)
        profile.refresh_from_db()
        self.assertTrue(results[0].ok)
        self.assertTrue(profile.current_activity_id)

        from activity.tools import tools as activity_tools

        activity_tools.advance_seconds(999999)
        crawler_tools.describe(npc)
        profile.refresh_from_db()
        self.assertEqual(profile.current_activity_id, "")

    def test_wander_avoids_last_exit_when_possible(self):
        create_object("typeclasses.exits.Exit", key="side", location=self.room1, destination=self.room2, home=self.room1)
        npc = create_object("typeclasses.characters.NPC", key="Careful Walker", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        profile.metadata = {"last_command": "out"}
        profile.save(update_fields=["metadata", "updated_at"])
        choice = UtilitySelector().choose(profile, BlackboardBuilder().build(npc))
        step = UtilitySelector().to_step(choice, BlackboardBuilder().build(npc), profile=profile)
        self.assertEqual(step.command, "side")

    def test_llm_patch_rejects_unknown_action(self):
        npc = create_object("typeclasses.characters.NPC", key="Patchy", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        with self.assertRaises(LLMEditError):
            apply_llm_patch(profile, {"action_weight_patch": {"bad.action": 2.0}})

    def test_llm_patch_updates_weight_with_bounds(self):
        npc = create_object("typeclasses.characters.NPC", key="Patchy Weight", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        result = apply_llm_patch(profile, {"action_weight_patch": {"needs.sleep": 9.0}})
        profile.refresh_from_db()
        self.assertTrue(result.ok)
        self.assertEqual(profile.action_weights["needs.sleep"], 3.0)

    def test_policy_overlays_combine_with_bounded_bias(self):
        overlay = combine_overlays(
            [
                PolicyOverlay(preferred_tags=("social",), priority_bias=4.0),
                PolicyOverlay(preferred_tags=("social", "idle"), avoid_tags=("movement",), priority_bias=4.0),
            ]
        )
        self.assertEqual(overlay.preferred_tags, ("social", "idle"))
        self.assertEqual(overlay.avoid_tags, ("movement",))
        self.assertEqual(overlay.priority_bias, 5.0)

    def test_policy_action_multipliers_combine_multiplicatively(self):
        overlay = combine_overlays(
            [
                PolicyOverlay(action_multipliers={"movement.wander": 1.5}),
                PolicyOverlay(action_multipliers={"movement.wander": 2.0, "idle.look": 0.75}),
            ]
        )
        self.assertEqual(overlay.action_multipliers["movement.wander"], 3.0)
        self.assertEqual(overlay.action_multipliers["idle.look"], 0.75)

    @override_settings(
        CRAWLERBRAIN_DISABLED_NEEDS=("thirst",),
        CRAWLERBRAIN_DISABLED_ACTION_IDS=("needs.drink",),
    )
    def test_game_can_disable_need_and_action(self):
        npc = create_object("typeclasses.characters.NPC", key="No Thirst", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        self.assertNotIn("thirst", profile.needs)
        self.assertNotIn("needs.drink", {action.id for action in get_registry().all()})
        with self.assertRaisesRegex(ValueError, "disabled"):
            crawler_tools.set_need(npc, "thirst", 90)

    @override_settings(
        CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR={
            "hunger": 4,
            "energy": -5,
            "social": -2,
            "fun": -1.5,
            "stress": 0,
            "duty": 0,
        },
        CRAWLERBRAIN_STATE_DRIFT_OVERRIDES={"lying down": {"energy": 0}},
        CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS=("stress",),
    )
    def test_configured_hourly_drift_and_event_only_stress(self):
        npc = create_object("typeclasses.characters.NPC", key="Routine", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        profile.needs = {**profile.needs, "hunger": 20, "energy": 80, "stress": 10}
        decay_needs(profile, elapsed_seconds=3600, status_tags=("lying down",))
        self.assertEqual(profile.needs["hunger"], 24)
        self.assertEqual(profile.needs["energy"], 80)
        self.assertEqual(profile.needs["stress"], 10)
        apply_effects(profile, {"stress": 15}, source="action")
        self.assertEqual(profile.needs["stress"], 10)
        apply_effects(profile, {"stress": 15}, source="event")
        self.assertEqual(profile.needs["stress"], 25)
        apply_effects(profile, {"stress": -5}, source="action")
        self.assertEqual(profile.needs["stress"], 20)

    def test_profiles_prioritize_never_then_oldest_evaluated(self):
        npcs = [
            create_object("typeclasses.characters.NPC", key=f"Fair {index}", location=self.room1, home=self.room1)
            for index in range(3)
        ]
        profiles = [crawler_tools.ensure_profile(npc) for npc in npcs]
        profiles[0].last_evaluated_second = 300
        profiles[0].save(update_fields=["last_evaluated_second", "updated_at"])
        profiles[1].last_evaluated_second = None
        profiles[1].save(update_fields=["last_evaluated_second", "updated_at"])
        profiles[2].last_evaluated_second = 100
        profiles[2].save(update_fields=["last_evaluated_second", "updated_at"])
        selected = crawler_tools._profiles(npc=None, limit=3)
        self.assertEqual([item.npc_id for item in selected], [profiles[1].npc_id, profiles[2].npc_id, profiles[0].npc_id])

    def test_blackboard_excludes_inaccessible_exits(self):
        npc = create_object("typeclasses.characters.NPC", key="Locked Walker", location=self.room1, home=self.room1)
        for exit_obj in self.room1.contents_get(content_type="exit"):
            exit_obj.locks.add("traverse:false()")
        blackboard = BlackboardBuilder().build(npc)
        self.assertEqual(blackboard.exits, ())

    def test_daily_plan_executes_before_utility(self):
        npc = create_object("typeclasses.characters.NPC", key="Scheduled", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        profile.daily_plan = [
            {"action_id": "idle.look", "earliest_second": 0, "priority": 90, "note": "wait for class"}
        ]
        profile.save(update_fields=["daily_plan", "updated_at"])

        result = crawler_tools.tick(npc=npc)[0]

        profile.refresh_from_db()
        self.assertTrue(result.ok)
        self.assertEqual(profile.current_goal, "idle.look")
        self.assertIsNotNone(profile.last_evaluated_second)

    def test_llm_plan_edit_preserves_hard_anchor(self):
        npc = create_object("typeclasses.characters.NPC", key="Anchored", location=self.room1, home=self.room1)
        profile = crawler_tools.ensure_profile(npc)
        profile.daily_plan = [
            {
                "action_id": "idle.look",
                "earliest_second": 0,
                "priority": 100,
                "hard_anchor": True,
                "anchor_id": "class_start",
                "note": "attend class",
            }
        ]
        profile.save(update_fields=["daily_plan", "updated_at"])

        apply_llm_patch(profile, {"daily_plan": [{"action_id": "movement.wander", "note": "after class"}]})

        profile.refresh_from_db()
        self.assertEqual(len(profile.daily_plan), 2)
        self.assertTrue(profile.daily_plan[0]["hard_anchor"])
        self.assertEqual(profile.daily_plan[0]["anchor_id"], "class_start")


@override_settings(**_COMPONENT_TEST_SETTINGS)
class CrawlerBrainCommandTests(EvenniaCommandTest):
    def test_crawler_setup_requires_builder(self):
        self.call(CmdCrawler(), "/setup", "You are not allowed to use this command.", caller=self.char2)

    def test_crawler_setup_status_tick_and_pin(self):
        self.char1.permissions.add("Builder")
        self.call(CmdCrawler(), "/setup", "Crawlerbrain demo ready for Crawler Demo NPC.", caller=self.char1)
        self.call(CmdCrawler(), "/status Crawler Demo NPC", "NPC: Crawler Demo NPC", caller=self.char1)
        self.call(CmdCrawler(), "/actions needs", "needs.eat", caller=self.char1)
        self.call(
            CmdCrawler(),
            "/needs Crawler Demo NPC",
            "duty: 50\nenergy: 80\nfun: 40\nhunger: 20\nsocial: 50\nstress: 10\nthirst: 20",
            caller=self.char1,
        )
        self.call(CmdCrawler(), "/setneed Crawler Demo NPC hunger = 90", "Crawler Demo NPC hunger = 90", caller=self.char1)
        self.call(CmdCrawler(), "/weight Crawler Demo NPC needs.sleep = 2", "Crawler Demo NPC needs.sleep weight = 2.00", caller=self.char1)
        self.call(
            CmdCrawler(),
            '/patch Crawler Demo NPC = {"action_weight_patch": {"needs.sleep": 2.5}, "daily_plan": [{"action_id": "needs.sleep", "note": "after shift"}]}',
            "Applied crawlerbrain patch for Crawler Demo NPC.",
            caller=self.char1,
        )
        self.call(
            CmdCrawler(),
            "/plan Crawler Demo NPC",
            'Daily plan for Crawler Demo NPC:\n'
            '1. needs.sleep - after shift\n'
            'Latest patch:\n'
            '{"action_weight_patch": {"needs.sleep": 2.5}, "daily_plan": [{"action_id": "needs.sleep", "note": "after shift"}], "notes": ""}',
            caller=self.char1,
        )
        self.call(CmdCrawler(), "/pin Crawler Demo NPC = look", "Pinned crawlerbrain command for Crawler Demo NPC: look", caller=self.char1)
        self.call(CmdCrawler(), "/tick Crawler Demo NPC", "OK Crawler Demo NPC:", caller=self.char1)
