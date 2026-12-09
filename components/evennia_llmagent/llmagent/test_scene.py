from __future__ import annotations

from django.test import override_settings
from twisted.internet import defer

from evennia.utils.create import create_object
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest

from crawlerbrain.actions.schema import ActionSpec, ExecutionSpec, ScoringSpec

from agency.facade import facade as agency_facade
from agency.models import AgencyProfile

from .models import (
    LLMAgentProfile,
    RPAudienceEmission,
    RPBeat,
    RPObservationReceipt,
    RPScene,
    RPSceneInput,
    RPSceneProposalRequest,
)
from .scene.commands import CmdRPScene
from .scene.facade import SceneAuthorityError, SceneStaleError, facade
from .scene.policy import PerceptionPolicy, ScenePolicy
from .scene.protocol import proposal_schema
from .scene.scheduler import scheduler
from .scene.types import CanonicalFact, ObservationFact, ObservationView, SceneMemberSpec


SCENE_ACTIONS = (
    ActionSpec(
        id="scene.exchange_map",
        label="Hand a marked map to another visible actor",
        tags=("scene", "physical"),
        scoring=ScoringSpec(base=0.1),
        execution=ExecutionSpec(kind="scene_test"),
    ),
)


class SpyScenePolicy(ScenePolicy):
    key = "test.spy_scene"

    def action_specs(self, *, scene, beat, actor, observation_view):
        return SCENE_ACTIONS

    def allowed_target_ids(self, *, scene, beat, actor, observation_view):
        return tuple(
            scene.members.filter(
                active=True,
                role="actor",
                presence="local",
            )
            .exclude(object_id=actor.id)
            .values_list("object_id", flat=True)
        )

    def proposal_context(self, *, scene, beat, actor, observation_view):
        return "Discuss only perceived information. The map exchange is a legal action."

    def resolve(self, *, scene, beat, inputs, proposals):
        facts = []
        for item in inputs:
            if item.speech:
                facts.append(
                    CanonicalFact(
                        fact_id=f"b{beat.id}:i{item.input_seq}:speech",
                        kind="speech",
                        actor_id=item.actor_id,
                        target_ids=tuple(item.target_ids),
                        scope_id=scene.scope_object_id,
                        origin_input_seq=item.input_seq,
                        signals={
                            "audible": True,
                            "visual": True,
                            "sound_level": 70,
                        },
                        payload={"text": item.speech},
                        occurred_at="test",
                    )
                )
            if item.action_id:
                facts.append(
                    CanonicalFact(
                        fact_id=f"b{beat.id}:i{item.input_seq}:action",
                        kind="action",
                        actor_id=item.actor_id,
                        target_ids=tuple(item.target_ids),
                        scope_id=scene.scope_object_id,
                        origin_input_seq=item.input_seq,
                        signals={"audible": False, "visual": True},
                        payload={
                            "action_id": item.action_id,
                            "description": "A marked map changes hands.",
                            "outcome_status": "succeeded",
                        },
                        occurred_at="test",
                    )
                )
        return facts

    def validate_emission(self, *, scene, beat, observation_view, text):
        context = dict(observation_view.get("context") or {})
        if context.get("audience") != "spy" and "Nox Listener" in str(text):
            return False, "renderer leaked the hidden observer name"
        return super().validate_emission(
            scene=scene,
            beat=beat,
            observation_view=observation_view,
            text=text,
        )


class SpyPerceptionPolicy(PerceptionPolicy):
    key = "test.spy_perception"

    def project(self, *, scene, beat, canonical_facts, observer_snapshot):
        observer_id = int(observer_snapshot["object_id"])
        metadata = dict(observer_snapshot.get("metadata") or {})
        audience = metadata.get("audience", "enemy")
        familiar = {int(value) for value in metadata.get("familiar_voice_ids", [])}
        facts = []
        modalities = set()
        identified = set()
        redactions = []
        for fact in canonical_facts:
            if audience == "spy":
                if fact.kind != "speech" or not fact.signals.get("audible"):
                    redactions.append(f"{fact.fact_id}:not_audible")
                    continue
                actor_id = fact.actor_id if fact.actor_id in familiar else None
                if actor_id:
                    identified.add(actor_id)
                facts.append(
                    ObservationFact(
                        fact_id=fact.fact_id,
                        kind=fact.kind,
                        modalities=("auditory",),
                        actor_id=actor_id,
                        target_ids=(),
                        located=False,
                        understood=True,
                        payload={"text": fact.payload.get("text", "")},
                    )
                )
                modalities.add("auditory")
                continue
            fact_modalities = []
            if fact.signals.get("visual"):
                fact_modalities.append("visual")
            if fact.signals.get("audible"):
                fact_modalities.append("auditory")
            if not fact_modalities:
                continue
            if fact.actor_id:
                identified.add(fact.actor_id)
            identified.update(fact.target_ids)
            modalities.update(fact_modalities)
            facts.append(
                ObservationFact(
                    fact_id=fact.fact_id,
                    kind=fact.kind,
                    modalities=tuple(fact_modalities),
                    actor_id=fact.actor_id,
                    target_ids=fact.target_ids,
                    located=True,
                    understood=True,
                    payload=dict(fact.payload),
                )
            )
        return ObservationView(
            observer_id=observer_id,
            beat_id=beat.id,
            facts=tuple(facts),
            modalities=tuple(sorted(modalities)),
            identified_entities=tuple(sorted(identified)),
            redactions=tuple(sorted(redactions)),
            context={"audience": audience},
        )


SCENE_SETTINGS = {
    "LLMAGENT_SCENE_AUTHORITY_ENABLED": True,
    "LLMAGENT_SCENE_POLICIES": {
        "spy": "llmagent.test_scene.SpyScenePolicy",
    },
    "LLMAGENT_PERCEPTION_POLICIES": {
        "spy": "llmagent.test_scene.SpyPerceptionPolicy",
    },
    "LLMAGENT_SCENE_OUTCOME_SUBSCRIBERS": (
        "agency.scene.handle_scene_outcomes",
    ),
    "LLMAGENT_SCENE_PROPOSAL_MAX_TOKENS": 8192,
    "LLMAGENT_SCENE_RENDER_MAX_TOKENS": 8192,
    "LLMAGENT_SCENE_MODEL": "fixture-structured-model",
    "AGENCY_ENABLED": True,
    "AGENCY_GOAL_MODULES": ("agency.tests",),
    "AGENCY_GOAL_CHECKER_MODULES": ("agency.tests",),
}


class _GateClient:
    def __init__(self, gate):
        self.gate = gate

    def complete_structured_resolved(self, *args, **kwargs):
        return self.gate


class _ProposalClient:
    def __init__(self, target_id):
        self.target_id = int(target_id)

    def complete_structured_resolved(self, *args, **kwargs):
        return defer.succeed(
            '{"version":"scene.proposal.v1","speech":"Move at dusk.",'
            f'"action_id":"scene.exchange_map","target_ids":[{self.target_id}],"params":{{}}}}'
        )


class _LeakingRendererClient:
    def complete_resolved(self, *args, **kwargs):
        return defer.succeed("Nox Listener secretly watches the enemies.")


@override_settings(**SCENE_SETTINGS)
class SceneAuthorityTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        from llmagent.tests import _bootstrap_test_registry

        _bootstrap_test_registry()
        self.scope = self.room1
        self.char1.key = "Captain Vale"
        self.char1.location = self.scope
        self.char1.save()
        self.char2.key = "Agent Rook"
        self.char2.location = self.scope
        self.char2.save()
        self.spy = create_object(
            "typeclasses.characters.Character",
            key="Nox Listener",
            location=self.room2,
            home=self.room2,
        )
        self.ally1 = create_object(
            "typeclasses.characters.Character",
            key="Guard One",
            location=self.scope,
            home=self.scope,
        )
        self.ally2 = create_object(
            "typeclasses.characters.Character",
            key="Guard Two",
            location=self.scope,
            home=self.scope,
        )
        self.scene = facade.create_scene(
            scope_object=self.scope,
            scene_kind="spy",
            director_profile_key="test",
            members=(
                SceneMemberSpec(
                    self.char1,
                    metadata={"audience": "enemy"},
                ),
                SceneMemberSpec(
                    self.char2,
                    metadata={"audience": "enemy"},
                ),
                SceneMemberSpec(
                    self.spy,
                    role="observer",
                    presence="hidden",
                    can_submit=False,
                    metadata={
                        "audience": "spy",
                        "familiar_voice_ids": [self.char1.id],
                    },
                ),
                SceneMemberSpec(
                    self.ally1,
                    role="observer",
                    can_submit=False,
                    metadata={"audience": "ally"},
                ),
                SceneMemberSpec(
                    self.ally2,
                    role="observer",
                    can_submit=False,
                    metadata={"audience": "ally"},
                ),
            ),
            metadata={"director_npc_id": self.char1.id},
        )

    def _composite_beat(self, *, render_mode="deterministic"):
        beat = facade.open_beat(scene=self.scene)
        item = facade.submit_input(
            beat=beat,
            actor=self.char1,
            speech="The handoff is at the old docks.",
            action_id="scene.exchange_map",
            target_ids=[self.char2.id],
            source="script",
        )
        beat = facade.resolve_beat(beat=beat, render_mode=render_mode)
        return beat, item

    def test_only_one_active_scene_per_scope_and_kind(self):
        with self.assertRaises(SceneAuthorityError):
            facade.create_scene(
                scope_object=self.scope,
                scene_kind="spy",
                members=(SceneMemberSpec(self.char1),),
            )

    def test_speech_and_action_resolve_in_same_beat(self):
        beat, item = self._composite_beat()
        item.refresh_from_db()
        self.assertEqual(item.kind, RPSceneInput.Kind.COMPOSITE)
        self.assertEqual(item.status, RPSceneInput.Status.RESOLVED)
        self.assertEqual(
            {fact["kind"] for fact in beat.resolution.canonical_facts},
            {"speech", "action"},
        )

    def test_spy_hears_but_does_not_see_and_voice_familiarity_identifies(self):
        beat, _item = self._composite_beat()
        spy = RPObservationReceipt.objects.get(beat=beat, observer=self.spy)
        self.assertEqual(spy.modalities, ["auditory"])
        self.assertEqual(spy.identified_entities, [self.char1.id])
        self.assertEqual(len(spy.fact_refs), 1)
        spy_fact = spy.observation_view["facts"][0]
        self.assertEqual(spy_fact["actor_id"], self.char1.id)
        self.assertFalse(spy_fact["located"])
        self.assertNotIn("visual", spy_fact["modalities"])

    def test_enemies_do_not_observe_hidden_spy(self):
        beat, _item = self._composite_beat()
        for enemy in (self.char1, self.char2):
            receipt = RPObservationReceipt.objects.get(beat=beat, observer=enemy)
            encoded = str(receipt.observation_view)
            self.assertNotIn(str(self.spy.id), encoded)
            self.assertNotIn("Nox Listener", receipt.emission_text)

    def test_equal_views_share_one_emission_and_different_views_do_not_merge(self):
        beat, _item = self._composite_beat()
        ally_one = RPObservationReceipt.objects.get(beat=beat, observer=self.ally1)
        ally_two = RPObservationReceipt.objects.get(beat=beat, observer=self.ally2)
        spy = RPObservationReceipt.objects.get(beat=beat, observer=self.spy)
        self.assertEqual(ally_one.view_hash, ally_two.view_hash)
        self.assertEqual(ally_one.emission_id, ally_two.emission_id)
        self.assertNotEqual(ally_one.view_hash, spy.view_hash)

    def test_dynamic_join_is_observer_only_until_next_beat_and_has_cursor(self):
        beat = facade.open_beat(scene=self.scene)
        facade.submit_input(
            beat=beat,
            actor=self.char1,
            speech="This happened before the newcomer arrived.",
            source="script",
        )
        newcomer = create_object(
            "typeclasses.characters.Character",
            key="Late Arrival",
            location=self.scope,
            home=self.scope,
        )
        member = facade.add_member(
            scene=self.scene,
            object=newcomer,
            metadata={"audience": "ally"},
        )
        self.assertFalse(member.can_submit)
        self.assertEqual(member.eligible_beat_index, beat.beat_index + 1)
        with self.assertRaises(SceneStaleError):
            facade.submit_input(
                beat=beat,
                actor=self.char2,
                speech="A stale callback.",
                source="llm",
                expected_membership_revision=beat.membership_revision,
            )
        beat = facade.resolve_beat(beat=beat, render_mode="deterministic")
        receipt = RPObservationReceipt.objects.get(beat=beat, observer=newcomer)
        self.assertEqual(receipt.fact_refs, [])
        next_beat = facade.open_beat(scene=self.scene)
        member.refresh_from_db()
        self.assertTrue(member.can_submit)
        self.assertEqual(next_beat.beat_index, beat.beat_index + 1)

    def test_join_stales_in_flight_llm_callback(self):
        LLMAgentProfile.objects.create(
            npc=self.char1,
            persona="Enemy captain.",
            max_tokens=8192,
        )
        beat = facade.open_beat(scene=self.scene)
        request = scheduler.request_proposal(beat=beat, actor=self.char1)
        claimed = scheduler._claim_proposal()
        self.assertEqual(claimed.id, request.id)
        gate = defer.Deferred()
        scheduler.process_proposal(request.id, client=_GateClient(gate))
        newcomer = create_object(
            "typeclasses.characters.Character",
            key="Callback Invalidator",
            location=self.scope,
            home=self.scope,
        )
        facade.add_member(
            scene=self.scene,
            object=newcomer,
            metadata={"audience": "ally"},
        )
        gate.callback(
            '{"version":"scene.proposal.v1","speech":"I saw the spy.",'
            '"action_id":"","target_ids":[],"params":{}}'
        )
        request.refresh_from_db()
        self.assertEqual(request.status, RPSceneProposalRequest.Status.STALE)
        self.assertFalse(beat.scene_inputs.filter(actor=self.char1).exists())

    def test_actor_scoped_proposal_context_excludes_hidden_observer(self):
        self._composite_beat()
        next_beat = facade.open_beat(scene=self.scene)
        request = scheduler.request_proposal(beat=next_beat, actor=self.char2)
        encoded = str(request.observation_view)
        self.assertNotIn(str(self.spy.id), encoded)
        self.assertNotIn("Nox Listener", encoded)

    def test_model_proposal_can_combine_speech_and_action(self):
        LLMAgentProfile.objects.create(
            npc=self.char1,
            persona="Enemy captain.",
            max_tokens=8192,
        )
        beat = facade.open_beat(scene=self.scene)
        request = scheduler.request_proposal(beat=beat, actor=self.char1)
        scheduler._claim_proposal()
        scheduler.process_proposal(
            request.id,
            client=_ProposalClient(self.char2.id),
        )
        request.refresh_from_db()
        self.assertEqual(request.status, RPSceneProposalRequest.Status.SUCCEEDED)
        item = beat.scene_inputs.get(actor=self.char1)
        self.assertEqual(item.kind, RPSceneInput.Kind.COMPOSITE)
        self.assertEqual(item.action_id, "scene.exchange_map")

    def test_renderer_leak_is_rejected_to_projected_fallback(self):
        LLMAgentProfile.objects.create(
            npc=self.char1,
            persona="Scene director.",
            max_tokens=8192,
        )
        beat, _item = self._composite_beat(render_mode="llm")
        enemy_receipt = RPObservationReceipt.objects.get(beat=beat, observer=self.char1)
        emission = enemy_receipt.emission
        emission.status = RPAudienceEmission.Status.RUNNING
        emission.save()
        scheduler.process_emission(emission.id, client=_LeakingRendererClient())
        emission.refresh_from_db()
        enemy_receipt.refresh_from_db()
        self.assertEqual(emission.status, RPAudienceEmission.Status.FALLBACK)
        self.assertNotIn("Nox Listener", enemy_receipt.emission_text)

    def test_receipt_replay_is_observer_scoped(self):
        beat, _item = self._composite_beat()
        captured = []
        delivered = facade.replay_receipts(
            observer=self.spy,
            send=captured.append,
        )
        self.assertEqual(len(delivered), 1)
        self.assertEqual(captured, [delivered[0].emission_text])
        self.assertNotIn(
            RPObservationReceipt.objects.get(beat=beat, observer=self.char1),
            delivered,
        )

    def test_scene_outcome_becomes_agency_evidence(self):
        profile = agency_facade.activate(
            npc=self.char1,
            motive_key="gain_archive_access",
            motive_text="Obtain archive access.",
            goal_candidate_key="archive.access",
        )
        beat = facade.open_beat(scene=self.scene)
        facade.submit_input(
            beat=beat,
            actor=self.char1,
            speech="Requesting access while exchanging evidence.",
            action_id="scene.exchange_map",
            target_ids=[self.char2.id],
            source="agency",
        )
        facade.resolve_beat(beat=beat, render_mode="deterministic")
        profile.refresh_from_db()
        self.assertEqual(profile.last_outcome["source"], "scene")
        self.assertEqual(profile.last_outcome["status"], "succeeded")
        self.assertEqual(
            profile.decisions.filter(reason="scene_outcome").count(),
            1,
        )


class SceneProtocolTests(EvenniaTest):
    def test_schema_allows_speech_and_action_together(self):
        schema = proposal_schema(["scene.exchange_map"], [1, 2])
        self.assertIn("scene.exchange_map", schema["properties"]["action_id"]["enum"])
        self.assertEqual(schema["properties"]["speech"]["maxLength"], 1200)


class SceneCommandTests(EvenniaCommandTest):
    def test_non_builder_cannot_read_scene_audit_layers(self):
        self.call(
            CmdRPScene(),
            "/facts 1",
            "Builder permission is required for Scene Authority audit data.",
            caller=self.char2,
        )
