from __future__ import annotations

import json
import random
from types import SimpleNamespace

from django.test import override_settings
from django.utils import timezone
from evennia.utils.test_resources import EvenniaTest

from llmagent.conversation.events import handle_activity_event
from llmagent.conversation.tools import tools as conversation_tools
from llmagent.models import MemoryGenerationRequest, RPProposal
from llmagent.rp_authority import (
    AuthorityMode,
    AuthorityProfile,
    CheckDegree,
    CheckResult,
    CheckSpec,
    D20Engine,
    NarrativeProfile,
    RPActionResolver,
    RPProposalIntent,
    RPStateAuthorityAdapter,
    ResolutionOutcome,
    RuntimeStateSnapshot,
    build_actor_proposal_context,
    build_renderer_context,
    lock_beat,
    mark_proposal_request,
    open_beat,
    parse_emission,
    parse_proposal,
    pending_proposal_actor_ids,
    prepare_renderer_prompt,
    render_emission,
    resolve_and_commit,
    resolver_registry,
    submit_proposal,
    validate_emission,
)
from llmagent.rp_authority.renderer import AuthorityEmission
from llmagent.tools import tools as llmagent_tools


TEST_ACTION_ID = "test.authority.position"


class _PositionResolver(RPActionResolver):
    action_ids = (TEST_ACTION_ID,)

    def precheck(self, action_id, parameters, snapshot):
        return []

    def build_check(self, action_id, parameters, snapshot):
        return CheckSpec(check_id="position_test", dc=10, modifier=2)

    def resolve(self, action_id, parameters, snapshot, roll_source):
        spec = self.build_check(action_id, parameters, snapshot)
        result = roll_source.execute(spec)
        return ResolutionOutcome(
            canonical_actions=[{
                "action_id": action_id,
                "parameters": parameters,
                "allowed": True,
            }],
            checks=[spec],
            results=[result],
            accepted_claims=[{"action_id": action_id, "allowed": True}],
            state_patch={
                "actor_id": snapshot.actor_id,
                "posture": str(parameters.get("desired_posture") or "kneeling"),
                "stamina_current": snapshot.stamina - 1,
            },
            resolver_id=TEST_ACTION_ID,
        )


class _MemoryStateAdapter(RPStateAuthorityAdapter):
    def __init__(self, actor_ids):
        self.states = {
            int(actor_id): {
                "revision": 0,
                "posture": "standing",
                "stamina": 5,
            }
            for actor_id in actor_ids
        }
        self.apply_calls = []

    def snapshot(self, scene_id, participant_ids, profile):
        result = {}
        for actor_id in participant_ids:
            state = self.states[int(actor_id)]
            result[int(actor_id)] = RuntimeStateSnapshot(
                actor_id=int(actor_id),
                revision=state["revision"],
                posture=state["posture"],
                stamina=state["stamina"],
                affordances=["speech.say", "pass", TEST_ACTION_ID],
            )
        return result

    def affordances(self, snapshot):
        return list(snapshot.affordances)

    def validate_action(self, snapshot, action_id, parameters):
        return [] if action_id in snapshot.affordances else ["action_unavailable"]

    def validate_patch(self, snapshot_revision, patch):
        return (
            int(patch.get("actor_id", 0)) in self.states
            and set(patch) <= {"actor_id", "posture", "stamina_current"}
        )

    def apply_patch(self, snapshot_revision, patch, idempotency_key):
        actor_id = int(patch["actor_id"])
        state = self.states[actor_id]
        if state["revision"] != int(snapshot_revision):
            raise ValueError("stale revision")
        self.apply_calls.append((actor_id, dict(patch), idempotency_key))
        state["posture"] = str(patch.get("posture", state["posture"]))
        state["stamina"] = int(patch.get("stamina_current", state["stamina"]))
        state["revision"] += 1
        return state["revision"]

    def public_view(self, snapshot, viewer_id):
        return {"posture": snapshot.posture}

    def private_view(self, snapshot):
        return {"stamina": snapshot.stamina}


@override_settings(
    LLMAGENT_CONVERSATION_ENABLED=True,
    LLMAGENT_CONVERSATION_MEMORY_ENABLED=True,
)
class RPAuthorityTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        self.char1.move_to(self.room1, quiet=True)
        self.char2.move_to(self.room1, quiet=True)
        resolver_registry.unregister(TEST_ACTION_ID)
        resolver_registry.register(_PositionResolver())

    def tearDown(self):
        resolver_registry.unregister(TEST_ACTION_ID)
        super().tearDown()

    def _session(self):
        return conversation_tools.start_accepted(
            initiator=self.char1,
            invitee=self.char2,
            authority_mode="full_beat",
            schedule_turns=False,
            source="test",
        )

    def test_d20_seed_is_honored(self):
        spec = CheckSpec(check_id="seed", dc=10)
        first = D20Engine().execute(spec, seed=1)
        second = D20Engine().execute(spec, seed=999)
        self.assertEqual(first.natural_roll, random.Random(1).randint(1, 20))
        self.assertEqual(second.natural_roll, random.Random(999).randint(1, 20))
        self.assertNotEqual(first.natural_roll, second.natural_roll)

    def test_protocol_rejects_actor_target_and_renderer_state_escalation(self):
        proposal = {
            "version": "rp.proposal.v1",
            "proposal_type": "speech",
            "actor_id": self.char2.id,
            "targets": [self.char1.id],
            "speech": "你好。",
            "actions": [],
            "performance_notes": "",
        }
        intent = parse_proposal(
            json.dumps(proposal),
            expected_actor_id=self.char2.id,
            allowed_target_ids=frozenset({self.char1.id}),
            allowed_action_ids=frozenset({"speech.say"}),
        )
        self.assertEqual(intent.action_id, "speech.say")
        proposal["targets"] = [999999]
        with self.assertRaises(ValueError):
            parse_proposal(
                json.dumps(proposal),
                expected_actor_id=self.char2.id,
                allowed_target_ids=frozenset({self.char1.id}),
            )
        with self.assertRaises(ValueError):
            parse_emission(json.dumps({
                "version": "rp.authority.emission.v1",
                "history_text": "越权文本",
                "included_proposal_ids": [],
                "fact_refs": [],
                "next_focus_actor_ids": [],
                "state_patch": [{"actor_id": self.char1.id, "changes": {"posture": "standing"}}],
            }))
        violations = validate_emission(
            AuthorityEmission(
                history_text="尝试越权。",
                state_patch=[{"actor_id": self.char1.id, "changes": {"posture": "standing"}}],
            ),
            ResolutionOutcome(),
            {
                self.char1.id: RuntimeStateSnapshot(
                    actor_id=self.char1.id,
                    revision=0,
                )
            },
        )
        self.assertIn("renderer_state_patch_forbidden", violations)

    def test_actor_context_exposes_only_explicit_legal_target_ids(self):
        prompt = build_actor_proposal_context(
            actor_id=self.char2.id,
            actor_name=self.char2.key,
            persona="Test persona",
            visible_state={
                "others": [{
                    "actor_id": self.char1.id,
                    "name": self.char1.key,
                    "status": "ready",
                }],
            },
            private_state={},
            legal_affordances=["speech.say"],
            recent_history=[],
        )
        self.assertIn(f"actor_id={self.char1.id}", prompt)
        self.assertIn(f"targets 只能使用这些 actor_id: [{self.char1.id}]", prompt)

    def test_context_builders_have_no_project_specific_default_fields(self):
        renderer_prompt = build_renderer_context(
            phase="turn",
            beat_index=1,
            authority_mode="full_beat",
            participants_state={
                self.char1.id: {
                    "name": self.char1.key,
                    "public": {"focus": "door"},
                }
            },
            proposals_summary=[],
            resolution_summary={},
            recent_history=[],
            narrative_profile={},
            legal_actions={self.char1.id: ["speech.say"]},
            triggers=[],
            host_context={"chapter": "arrival"},
        )
        actor_prompt = build_actor_proposal_context(
            actor_id=self.char1.id,
            actor_name=self.char1.key,
            persona="Test persona",
            visible_state={"others": []},
            private_state={},
            legal_affordances=["speech.say"],
            recent_history=[],
        )
        combined = renderer_prompt + actor_prompt
        for forbidden in (
            "束缚强度",
            "服务阶段",
            "阶段规则",
            "arousal",
            "restraint_strength",
        ):
            self.assertNotIn(forbidden, combined)
        self.assertIn('"chapter": "arrival"', renderer_prompt)

    def test_resolution_commits_state_before_read_only_renderer(self):
        session = self._session()
        adapter = _MemoryStateAdapter([self.char1.id, self.char2.id])
        profile = AuthorityProfile(authority_mode=AuthorityMode.FULL_BEAT)
        beat = open_beat(session.id, authority_profile=profile)
        proposal = submit_proposal(
            beat,
            self.char1.id,
            RPProposalIntent(
                action_id=TEST_ACTION_ID,
                target_ids=[self.char2.id],
                parameters={"desired_posture": "kneeling"},
            ),
            source="player",
            idempotency_key="authority-test-proposal",
        )
        self.assertEqual(
            submit_proposal(
                beat,
                self.char1.id,
                RPProposalIntent(
                    action_id=TEST_ACTION_ID,
                    target_ids=[self.char2.id],
                    parameters={"desired_posture": "kneeling"},
                ),
                source="player",
                idempotency_key="authority-test-proposal",
            ).id,
            proposal.id,
        )
        with self.assertRaises(ValueError):
            submit_proposal(
                beat,
                self.char1.id,
                RPProposalIntent(action_id="pass"),
                source="player",
            )
        lock_beat(beat.id)
        resolution = resolve_and_commit(
            beat.id,
            adapter,
            profile,
            seed=7,
        )
        self.assertEqual(adapter.states[self.char1.id]["posture"], "kneeling")
        self.assertEqual(adapter.states[self.char1.id]["revision"], 1)
        self.assertEqual(resolution.snapshot_before[str(self.char1.id)]["posture"], "standing")
        self.assertEqual(resolution.snapshot_after[str(self.char1.id)]["posture"], "kneeling")
        self.assertEqual(resolution.state_patch[0]["actor_id"], self.char1.id)
        apply_count = len(adapter.apply_calls)
        renderer_prompt = prepare_renderer_prompt(
            beat.id,
            state_adapter=adapter,
            authority_profile=profile,
            narrative_profile=NarrativeProfile(),
        )
        self.assertIn(f"proposal_id={proposal.id}", renderer_prompt)
        self.assertIn(
            f"included_proposal_ids 只能使用: [{proposal.id}]",
            renderer_prompt,
        )

        emission = render_emission(
            beat.id,
            lambda prompt: {
                "history_text": "渲染器试图篡改状态。",
                "included_proposal_ids": [proposal.id],
                "fact_refs": [],
                "next_focus_actor_ids": [],
                "state_patch": [{
                    "actor_id": self.char1.id,
                    "changes": {"posture": "standing"},
                }],
            },
            adapter,
            profile,
            NarrativeProfile(),
        )
        self.assertEqual(emission.validation_stage, "fallback_after_violation")
        self.assertEqual(len(adapter.apply_calls), apply_count)
        self.assertEqual(adapter.states[self.char1.id]["posture"], "kneeling")
        self.assertEqual(emission.state_patch, resolution.state_patch)
        proposal.refresh_from_db()
        self.assertEqual(proposal.status, RPProposal.Status.ACCEPTED)

    def test_conversation_end_queues_one_reflection_per_llmnpc(self):
        session = self._session()
        llmagent_tools.ensure_profile(self.char1, persona="Reflection A")
        llmagent_tools.ensure_profile(self.char2, persona="Reflection B")
        profile = AuthorityProfile(authority_mode=AuthorityMode.FULL_BEAT)
        adapter = _MemoryStateAdapter([self.char1.id, self.char2.id])
        for _index in range(2):
            beat = open_beat(session.id, authority_profile=profile)
            submit_proposal(
                beat,
                self.char1.id,
                RPProposalIntent(action_id="pass"),
                source="script",
            )
            lock_beat(beat.id)
            resolve_and_commit(beat.id, adapter, profile)
            render_emission(
                beat.id,
                None,
                adapter,
                profile,
                NarrativeProfile(),
            )
        session.status = session.Status.CLOSED
        session.end_reason = "completed"
        session.save(update_fields=["status", "end_reason"])
        handle_activity_event(
            SimpleNamespace(
                event_type="conversation_ended",
                metadata={"conversation_session_id": session.id},
                id=4321,
            )
        )
        requests = MemoryGenerationRequest.objects.filter(
            source="conversation",
            metadata__conversation_session_id=session.id,
        )
        self.assertEqual(requests.count(), 2)
        self.assertTrue(all(row.commit_authorized_at for row in requests))
        # The source_ref makes repeated delivery idempotent.
        handle_activity_event(
            SimpleNamespace(
                event_type="conversation_ended",
                metadata={"conversation_session_id": session.id},
                id=4321,
            )
        )
        self.assertEqual(
            MemoryGenerationRequest.objects.filter(
                source="conversation",
                metadata__conversation_session_id=session.id,
            ).count(),
            2,
        )

    def test_generic_heartbeat_commits_due_beat_instead_of_leaving_it_locked(self):
        from llmagent.models import RPBeat
        from llmagent.rp_authority.scripts import RPFrameHeartbeatScript

        session = self._session()
        beat = open_beat(
            session.id,
            authority_profile=AuthorityProfile(
                authority_mode=AuthorityMode.FULL_BEAT,
                proposal_deadline_seconds=1,
            ),
        )
        RPBeat.objects.filter(id=beat.id).update(deadline_at=timezone.now())
        RPFrameHeartbeatScript().at_repeat()
        beat.refresh_from_db()
        self.assertEqual(beat.status, RPBeat.Status.COMMITTED)
        self.assertTrue(
            RPBeat.objects.filter(
                session=session,
                status=RPBeat.Status.COLLECTING,
                beat_index=beat.beat_index + 1,
            ).exists()
        )

    def test_pending_proposal_request_blocks_early_lock_until_completed(self):
        from llmagent.models import RPBeat

        session = self._session()
        beat = open_beat(
            session.id,
            authority_profile=AuthorityProfile(
                authority_mode=AuthorityMode.FULL_BEAT,
                proposal_deadline_seconds=60,
            ),
        )
        mark_proposal_request(beat.id, self.char2.id, "pending")
        self.assertEqual(pending_proposal_actor_ids(beat.id), [self.char2.id])

        with self.assertRaisesRegex(ValueError, "pending proposal"):
            lock_beat(beat.id)

        beat.refresh_from_db()
        self.assertEqual(beat.status, RPBeat.Status.COLLECTING)
        mark_proposal_request(beat.id, self.char2.id, "completed")
        locked = lock_beat(beat.id)
        self.assertEqual(locked.status, RPBeat.Status.LOCKED)
        self.assertEqual(pending_proposal_actor_ids(beat.id), [])

    def test_due_lock_marks_pending_proposal_request_timed_out(self):
        from llmagent.models import RPBeat

        session = self._session()
        beat = open_beat(
            session.id,
            authority_profile=AuthorityProfile(
                authority_mode=AuthorityMode.FULL_BEAT,
                proposal_deadline_seconds=60,
            ),
        )
        mark_proposal_request(beat.id, self.char2.id, "pending")
        RPBeat.objects.filter(id=beat.id).update(deadline_at=timezone.now())

        locked = lock_beat(beat.id)
        locked.refresh_from_db()
        request = locked.metadata["proposal_requests"][str(self.char2.id)]
        self.assertEqual(locked.status, RPBeat.Status.LOCKED)
        self.assertEqual(request["state"], "timed_out")
