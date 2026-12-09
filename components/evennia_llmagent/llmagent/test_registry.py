from __future__ import annotations

from django.test import override_settings
from evennia.utils.create import create_object
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest

from llmagent.commands import CmdLLMPolicy, CmdLLMRegistry

from llmagent.models import (
    LLMAgentProfile,
    LLMModelPreset,
    LLMProfileRouteOverride,
    LLMPurposePolicy,
    LLMProviderEndpoint,
    LLMRegistryChange,
    LLMTaskRoute,
)
from llmagent.registry import (
    EndpointDefinition,
    LLMPurpose,
    PresetDefinition,
    ProfileOverrideDefinition,
    PurposePolicyDefinition,
    RegistryDefaults,
    RouteDefinition,
    registry,
)
from llmagent.registry.service import (
    LLMRegistryConflictError,
    LLMRegistryResolutionError,
)
from llmagent.registry.validation import (
    RegistryValidationError,
    validate_provider_options,
)


class _Defaults:
    def __init__(self, profile_id=None):
        self.profile_id = profile_id

    def build(self):
        overrides = ()
        if self.profile_id:
            overrides = (
                ProfileOverrideDefinition(
                    profile_id=self.profile_id,
                    purpose=LLMPurpose.NPC_DECISION,
                    preset_key="test.primary",
                    parameters={"temperature": 0.8},
                ),
            )
        return RegistryDefaults(
            endpoints=(
                EndpointDefinition(
                    key="test.local",
                    base_url="http://127.0.0.1:1234/v1/",
                    credential_ref="test.local",
                ),
            ),
            presets=(
                PresetDefinition(
                    key="test.primary",
                    endpoint_key="test.local",
                    model="model-a",
                    temperature=0.7,
                    max_tokens=12000,
                    provider_options={"chat_template_kwargs": {"enable_thinking": False}},
                ),
                PresetDefinition(
                    key="test.backup",
                    endpoint_key="test.local",
                    model="model-b",
                    temperature=0.2,
                    max_tokens=2000,
                ),
            ),
            routes=(
                RouteDefinition(
                    purpose=LLMPurpose.NPC_DECISION,
                    preset_key="test.primary",
                    parameters={"max_tokens": 10000},
                    fallback_preset_keys=("test.backup",),
                ),
            ),
            profile_overrides=overrides,
            policies=(
                PurposePolicyDefinition(
                    purpose=LLMPurpose.NPC_DECISION,
                    temperature=0.55,
                    max_tokens=7000,
                    work_class="npc_background",
                    parallel_group="background",
                    priority=42,
                    queue_deadline_seconds=5,
                    total_deadline_seconds=60,
                ),
            ),
        )


@override_settings(
    LLMAGENT_CREDENTIALS={"test.local": "never-log-this"},
)
class ModelRegistryTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        self.npc = create_object(
            "typeclasses.characters.Character",
            key="Registry NPC",
            location=self.room1,
            home=self.room1,
        )
        self.profile = LLMAgentProfile.objects.create(
            npc=self.npc,
            persona="registry test",
            temperature=0.5,
            max_tokens=900,
        )

    def test_bootstrap_plan_is_read_only_apply_is_atomic_and_idempotent(self):
        defaults = _Defaults(self.profile.id)
        plan = registry.bootstrap(defaults, apply=False)
        self.assertTrue(plan["apply_required"])
        self.assertEqual(LLMProviderEndpoint.objects.count(), 0)

        applied = registry.bootstrap(defaults, apply=True)
        self.assertTrue(applied["applied"])
        self.assertFalse(applied["apply_required"])
        self.assertTrue(
            all(row["action"] == "unchanged" for row in applied["actions"])
        )
        history_count = LLMRegistryChange.objects.count()
        second = registry.bootstrap(defaults, apply=True)
        self.assertFalse(second["apply_required"])
        self.assertEqual(LLMRegistryChange.objects.count(), history_count)

    def test_purpose_policy_is_final_tunable_layer_and_redacts_credentials(self):
        registry.bootstrap(_Defaults(self.profile.id), apply=True)
        config = registry.resolve(
            LLMPurpose.NPC_DECISION,
            profile=self.profile,
        )
        self.assertEqual(config.model, "model-a")
        self.assertEqual(config.temperature, 0.55)
        self.assertEqual(config.max_tokens, 7000)
        self.assertEqual(config.fallback_preset_keys, ("test.backup",))
        self.assertNotIn("never-log-this", repr(config))
        self.assertNotIn("api_key", config.audit_snapshot())
        self.assertNotIn("never-log-this", str(config.audit_snapshot()))

    def test_existing_disabled_route_fails_closed(self):
        registry.bootstrap(_Defaults(), apply=True)
        route = LLMTaskRoute.objects.get(purpose=LLMPurpose.NPC_DECISION)
        route.enabled = False
        route.save(update_fields=["enabled"])
        with self.assertRaisesRegex(
            LLMRegistryResolutionError, "route npc.decision is disabled"
        ):
            registry.resolve(LLMPurpose.NPC_DECISION, profile=self.profile)

    def test_disabled_profile_override_fails_closed_before_global_route(self):
        registry.bootstrap(_Defaults(self.profile.id), apply=True)
        override = LLMProfileRouteOverride.objects.get(profile=self.profile)
        override.enabled = False
        override.save(update_fields=["enabled"])
        with self.assertRaisesRegex(LLMRegistryResolutionError, "override"):
            registry.resolve(LLMPurpose.NPC_DECISION, profile=self.profile)

    def test_reserved_provider_fields_are_rejected(self):
        for field in (
            "model",
            "temperature",
            "max_tokens",
            "top_p",
            "response_format",
        ):
            with self.subTest(field=field):
                with self.assertRaises(RegistryValidationError):
                    validate_provider_options({field: 1})
        with self.assertRaises(RegistryValidationError):
            validate_provider_options(
                {"headers": {"Authorization": "Bearer must-not-persist"}}
            )

    def test_route_revision_and_conflict_safe_rollback(self):
        registry.bootstrap(_Defaults(), apply=True)
        registry.set_route(
            LLMPurpose.NPC_DECISION,
            "test.backup",
            actor_ref="tester",
            reason="switch",
        )
        first_change = LLMRegistryChange.objects.latest("id")
        registry.set_route(
            LLMPurpose.NPC_DECISION,
            "test.primary",
            actor_ref="tester",
            reason="switch again",
        )
        with self.assertRaises(LLMRegistryConflictError):
            registry.rollback(
                first_change.id,
                actor_ref="tester",
                reason="stale rollback",
            )
        latest = LLMRegistryChange.objects.latest("id")
        restored = registry.rollback(
            latest.id,
            actor_ref="tester",
            reason="restore",
        )
        self.assertEqual(restored.preset.key, "test.backup")
        self.assertGreater(restored.revision, latest.id)

    def test_preset_update_and_rollback_create_new_revision(self):
        registry.bootstrap(_Defaults(), apply=True)
        preset = registry.set_preset(
            "test.primary",
            actor_ref="tester",
            reason="tune",
            max_tokens=4321,
            temperature=0.3,
        )
        change = LLMRegistryChange.objects.get(id=preset.revision)
        self.assertEqual(preset.max_tokens, 4321)
        restored = registry.rollback(
            change.id,
            actor_ref="tester",
            reason="restore preset",
        )
        self.assertEqual(restored.max_tokens, 12000)
        self.assertEqual(restored.temperature, 0.7)
        self.assertGreater(restored.revision, change.id)

    @override_settings(LLMAGENT_CREDENTIALS={})
    def test_missing_credential_blocks_apply_without_leaking_secret(self):
        plan = registry.bootstrap(_Defaults(), apply=False)
        conflict = next(
            row
            for row in plan["actions"]
            if row["object_type"] == "endpoint"
        )
        self.assertEqual(conflict["action"], "conflict")
        with self.assertRaises(LLMRegistryConflictError):
            registry.bootstrap(_Defaults(), apply=True)

    def test_missing_route_and_policy_fail_closed(self):
        with self.assertRaisesRegex(LLMRegistryResolutionError, "purpose policy"):
            registry.resolve(LLMPurpose.NPC_DECISION, profile=self.profile)
        LLMPurposePolicy.objects.create(
            purpose=LLMPurpose.NPC_DECISION,
            work_class="npc_background",
            priority=1,
            total_deadline_seconds=30,
        )
        with self.assertRaisesRegex(LLMRegistryResolutionError, "task route"):
            registry.resolve(LLMPurpose.NPC_DECISION, profile=self.profile)

    def test_policy_update_controls_exact_values_and_rolls_back(self):
        registry.bootstrap(_Defaults(), apply=True)
        policy = registry.set_policy(
            LLMPurpose.NPC_DECISION,
            temperature=0.91,
            max_tokens=23456,
            actor_ref="tester",
            reason="performance tune",
        )
        change_id = policy.revision
        resolved = registry.resolve(LLMPurpose.NPC_DECISION, profile=self.profile)
        self.assertEqual(resolved.temperature, 0.91)
        self.assertEqual(resolved.max_tokens, 23456)
        restored = registry.rollback(
            change_id,
            actor_ref="tester",
            reason="restore policy",
        )
        self.assertEqual(restored.temperature, 0.55)
        self.assertEqual(restored.max_tokens, 7000)


@override_settings(
    LLMAGENT_CREDENTIALS={"test.local": "never-log-this"},
)
class ModelRegistryCommandTests(EvenniaCommandTest):
    def setUp(self):
        super().setUp()
        self.char1.permissions.add("Builder")
        self.npc = create_object(
            "typeclasses.characters.Character",
            key="Registry Command NPC",
            location=self.room1,
            home=self.room1,
        )
        self.profile = LLMAgentProfile.objects.create(
            npc=self.npc,
            persona="registry command test",
        )
        registry.bootstrap(_Defaults(), apply=True)

    def test_policy_command_controls_temperature_and_tokens_exactly(self):
        self.call(
            CmdLLMPolicy(),
            "/set npc.decision = temperature=0.66; max_tokens=30000; "
            "work_class=npc_background; parallel_group=background; priority=55; "
            "total_deadline_seconds=120",
            "Purpose policy npc.decision updated",
            caller=self.char1,
        )
        resolved = registry.resolve(LLMPurpose.NPC_DECISION, profile=self.profile)
        policy = registry.resolve_policy(LLMPurpose.NPC_DECISION)
        self.assertEqual(resolved.temperature, 0.66)
        self.assertEqual(resolved.max_tokens, 30000)
        self.assertEqual(policy.priority, 55)
        self.assertEqual(policy.total_deadline_seconds, 120)

    def test_profile_route_command_uses_registry_override(self):
        self.call(
            CmdLLMRegistry(),
            "/profile Registry Command NPC = npc.decision:test.backup",
            "Profile Registry Command NPC now uses test.backup for npc.decision",
            caller=self.char1,
        )
        resolved = registry.resolve(LLMPurpose.NPC_DECISION, profile=self.profile)
        self.assertEqual(resolved.preset_key, "test.backup")
