from __future__ import annotations

from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from twisted.internet import defer

from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest

from crawlerbrain.actions.schema import ActionSpec, ExecutionSpec, ParamSpec, ScoringSpec
from crawlerbrain.brain import ExecutionResult
from crawlerbrain.execution import ExecutionHandler
from llmagent.dispatcher import reset_dispatcher_for_tests
from llmagent.models import (
    LLMAgentProfile,
    MemoryRecallTrace,
)
from llmagent.edge_memory.facade import facade as memory_facade

from .commands import CmdAgency
from .facade import facade
from .models import AgencyDecisionLog, AgencyProfile, Motive
from .protocol import AgencyDecision, AgencyProtocolError, parse_decision
from .scheduler import scheduler
from .types import GoalCandidate, GoalCheck, GoalChecker, GoalTruth


class ArchiveAccessChecker(GoalChecker):
    def check(self, *, npc, args):
        granted = bool(npc.attributes.get("archive_access", default=False))
        return GoalCheck(
            GoalTruth.TRUE if granted else GoalTruth.FALSE,
            "Archive access is granted." if granted else "Archive access is not granted.",
            {"archive_access": granted},
        )


class TestAgencyHandler(ExecutionHandler):
    def execute(self, *, npc, step):
        npc.attributes.add("last_agency_action", step.action_id)
        if step.action_id == "agency.request_access":
            return ExecutionResult(False, "The administrator refused the request.")
        if step.action_id == "agency.search_pass":
            if npc.attributes.get("pass_available", default=False):
                npc.attributes.add("archive_access", True)
                return ExecutionResult(True, "A valid lost pass was recovered.")
            return ExecutionResult(False, "No lost pass was found.")
        if step.action_id == "agency.trade_permit":
            if npc.attributes.get("trade_token", default=False):
                npc.attributes.add("archive_access", True)
                return ExecutionResult(True, "A temporary permit was obtained.")
            return ExecutionResult(False, "No tradable resource was available.")
        return ExecutionResult(False, "Unknown test action.")


GOAL_CHECKERS = {"test.archive_access": ArchiveAccessChecker}
GOAL_CANDIDATES = (
    GoalCandidate(
        key="archive.access",
        text="Obtain permission to enter the archive.",
        checker_key="test.archive_access",
        motive_keys=("gain_archive_access",),
    ),
    GoalCandidate(
        key="archive.find_sponsor",
        text="Find a sponsor who can authorize archive access.",
        checker_key="test.archive_access",
        motive_keys=("gain_archive_access",),
    ),
)
ACTIONS = (
    ActionSpec(
        id="agency.request_access",
        label="Ask the administrator for access",
        tags=("agency", "social"),
        params=(
            ParamSpec(
                name="target",
                type="character",
                role="target",
                required=False,
            ),
        ),
        scoring=ScoringSpec(base=0.1),
        execution=ExecutionSpec(kind="test_agency"),
    ),
    ActionSpec(
        id="agency.search_pass",
        label="Search for the lost pass",
        tags=("agency", "search"),
        scoring=ScoringSpec(base=0.1),
        execution=ExecutionSpec(kind="test_agency"),
    ),
    ActionSpec(
        id="agency.trade_permit",
        label="Trade for a temporary permit",
        tags=("agency", "trade"),
        scoring=ScoringSpec(base=0.1),
        execution=ExecutionSpec(kind="test_agency"),
    ),
)


AGENCY_SETTINGS = {
    "AGENCY_ENABLED": True,
    "AGENCY_GOAL_MODULES": ("agency.tests",),
    "AGENCY_GOAL_CHECKER_MODULES": ("agency.tests",),
    "CRAWLERBRAIN_ACTION_MODULES": ("agency.tests",),
    "CRAWLERBRAIN_EXECUTION_HANDLERS": {
        "test_agency": "agency.tests.TestAgencyHandler",
    },
    "AGENCY_MAX_TOKENS": 8192,
    "AGENCY_FAILURE_BACKOFF_GAME_SECONDS": 1,
    "LLMAGENT_EDGE_MEMORY_ENABLED": False,
}


class _FakeClient:
    def __init__(self, values):
        self.values = list(values)

    def complete_structured_resolved(self, *args, **kwargs):
        return defer.succeed(self.values.pop(0))


class _GateClient:
    def __init__(self, gate):
        self.gate = gate

    def complete_structured_resolved(self, *args, **kwargs):
        return self.gate


class _CaptureClient(_FakeClient):
    def __init__(self, values):
        super().__init__(values)
        self.prompts = []

    def complete_structured_resolved(self, config, prompt, **kwargs):
        self.prompts.append(prompt)
        return super().complete_structured_resolved(config, prompt, **kwargs)


class AgencyProtocolTests(EvenniaTest):
    def test_flat_protocol_accepts_registered_candidates(self):
        decision = parse_decision(
            """
            <think>Choose one method.</think>
            <final_json>
            {"version":"agency.decision.v1","motive_id":7,"goal_op":"keep",
             "action_id":"agency.search_pass","target_id":null,"params":{},
             "speech":"","new_goal_candidate_key":"","review_after_seconds":60}
            </final_json>
            """,
            motive_id=7,
            allowed_action_ids={"agency.search_pass"},
            allowed_target_ids=set(),
            allowed_goal_candidate_keys={"archive.find_sponsor"},
        )
        self.assertEqual(decision.action_id, "agency.search_pass")

    def test_unknown_action_fails_closed(self):
        with self.assertRaises(AgencyProtocolError):
            parse_decision(
                '{"version":"agency.decision.v1","motive_id":7,"goal_op":"keep",'
                '"action_id":"system.teleport","target_id":null,"params":{},'
                '"speech":"","new_goal_candidate_key":"","review_after_seconds":60}',
                motive_id=7,
                allowed_action_ids={"agency.search_pass"},
                allowed_target_ids=set(),
            )

    def test_replace_requires_registered_goal_key(self):
        with self.assertRaises(AgencyProtocolError):
            parse_decision(
                '{"version":"agency.decision.v1","motive_id":7,"goal_op":"replace",'
                '"action_id":"agency.search_pass","target_id":null,"params":{},'
                '"speech":"","new_goal_candidate_key":"invented.goal",'
                '"review_after_seconds":60}',
                motive_id=7,
                allowed_action_ids={"agency.search_pass"},
                allowed_target_ids=set(),
                allowed_goal_candidate_keys={"archive.find_sponsor"},
            )


@override_settings(**AGENCY_SETTINGS)
class AgencyFacadeTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        reset_dispatcher_for_tests()
        from llmagent.tests import _bootstrap_test_registry

        _bootstrap_test_registry()
        self.profile = facade.activate(
            npc=self.char1,
            motive_key="gain_archive_access",
            motive_text="Obtain access to the archive.",
            goal_candidate_key="archive.access",
        )

    def test_motive_goal_revision_and_singleflight_persist(self):
        self.assertEqual(Motive.objects.filter(npc=self.char1).count(), 1)
        self.assertEqual(self.profile.goal_revision, 1)
        first = facade.request_review(npc=self.char1, reason="first")
        second = facade.request_review(npc=self.char1, reason="coalesce")
        self.assertEqual(first.id, second.id)
        self.assertEqual(
            AgencyDecisionLog.objects.filter(
                profile=self.profile,
                status__in=["pending", "running"],
            ).count(),
            1,
        )

    def test_complete_requires_true_checker(self):
        row = facade.request_review(npc=self.char1)
        row.status = AgencyDecisionLog.Status.RUNNING
        row.save()
        decision = AgencyDecision(
            motive_id=self.profile.current_motive_id,
            goal_op="complete",
            action_id="agency.search_pass",
        )
        result = facade.apply_decision(
            decision_id=row.id,
            decision=decision,
            target=None,
        )
        self.assertEqual(result.status, AgencyDecisionLog.Status.FAILED)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.goal_status, AgencyProfile.GoalStatus.ACTIVE)

        self.char1.attributes.add("archive_access", True)
        row = facade.request_review(npc=self.char1)
        row.status = AgencyDecisionLog.Status.RUNNING
        row.save()
        result = facade.apply_decision(
            decision_id=row.id,
            decision=decision,
            target=None,
        )
        self.assertEqual(result.status, AgencyDecisionLog.Status.SUCCEEDED)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.goal_status, AgencyProfile.GoalStatus.COMPLETED)

    def test_interruption_makes_late_result_harmless(self):
        row = facade.request_review(npc=self.char1)
        row.status = AgencyDecisionLog.Status.RUNNING
        row.save()
        facade.interrupt(npc=self.char1, reason_code="player_override")
        decision = AgencyDecision(
            motive_id=self.profile.current_motive_id,
            goal_op="keep",
            action_id="agency.search_pass",
        )
        result = facade.apply_decision(
            decision_id=row.id,
            decision=decision,
            target=None,
        )
        self.assertEqual(result.status, AgencyDecisionLog.Status.STALE)
        self.assertFalse(
            self.char1.attributes.get("archive_access", default=False)
        )

    def test_recover_running_requeues_same_request(self):
        row = facade.request_review(npc=self.char1)
        row.status = AgencyDecisionLog.Status.RUNNING
        row.save()
        self.assertEqual(facade.recover_running(), 1)
        row.refresh_from_db()
        self.assertEqual(row.status, AgencyDecisionLog.Status.PENDING)
        self.assertEqual(row.expected_revision, self.profile.goal_revision)

@override_settings(**AGENCY_SETTINGS)
class AgencySchedulerTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        reset_dispatcher_for_tests()
        from llmagent.tests import _bootstrap_test_registry

        _bootstrap_test_registry()
        self.profile = facade.activate(
            npc=self.char1,
            motive_key="gain_archive_access",
            motive_text="Obtain access to the archive.",
            goal_candidate_key="archive.access",
        )
        LLMAgentProfile.objects.create(
            npc=self.char1,
            persona="Persistent archive researcher.",
            max_tokens=8192,
        )

    def _run(self, content):
        row = facade.request_review(npc=self.char1, reason="test")
        claimed = scheduler._claim_next()
        self.assertEqual(claimed.id, row.id)
        scheduler.process_request(row.id, client=_FakeClient([content]))
        row.refresh_from_db()
        self.profile.refresh_from_db()
        return row

    def test_failure_then_alternative_method_then_checker_completion(self):
        first = self._run(
            self._content("keep", "agency.request_access")
        )
        self.assertEqual(first.outcome_status, AgencyDecisionLog.OutcomeStatus.FAILED)
        self.assertEqual(self.profile.consecutive_failures, 1)

        self.char1.attributes.add("pass_available", True)
        second = self._run(self._content("keep", "agency.search_pass"))
        self.assertEqual(
            second.outcome_status,
            AgencyDecisionLog.OutcomeStatus.SUCCEEDED,
            second.error,
        )
        self.assertTrue(self.char1.attributes.get("archive_access"))

        third = self._run(self._content("complete", "agency.search_pass"))
        self.assertEqual(third.status, AgencyDecisionLog.Status.SUCCEEDED)
        self.assertEqual(self.profile.goal_status, AgencyProfile.GoalStatus.COMPLETED)
        self.assertEqual(
            [
                first.action_id,
                second.action_id,
                third.action_id,
            ],
            [
                "agency.request_access",
                "agency.search_pass",
                "agency.search_pass",
            ],
        )

    def test_delayed_provider_callback_after_interrupt_does_not_execute(self):
        row = facade.request_review(npc=self.char1)
        scheduler._claim_next()
        gate = defer.Deferred()
        scheduler.process_request(row.id, client=_GateClient(gate))
        facade.interrupt(npc=self.char1, reason_code="target_left")
        gate.callback(self._content("keep", "agency.search_pass"))
        row.refresh_from_db()
        self.assertEqual(row.status, AgencyDecisionLog.Status.INTERRUPTED, row.error)
        self.assertFalse(self.char1.attributes.get("archive_access", default=False))

    def test_bad_json_fails_without_action(self):
        row = self._run("not json")
        self.assertEqual(row.status, AgencyDecisionLog.Status.FAILED)
        self.assertFalse(
            self.char1.attributes.get("last_agency_action", default=False)
        )

    def test_current_epoch_memory_evidence_reaches_prompt_but_only_action_executes(self):
        with override_settings(
            LLMAGENT_EDGE_MEMORY_ENABLED=True,
            LLMAGENT_MEMORY_GAME_UID="agency-memory-test",
            LLMAGENT_MEMORY_BACKEND="hindsight",
            LLMAGENT_MEMORY_EPOCH_GUARD_PATH="",
            LLMAGENT_HINDSIGHT_RECALL_MAX_TOKENS=800,
            LLMAGENT_HINDSIGHT_RECALL_TOP_K=6,
        ):
            space = memory_facade.ensure_space(owner=self.char1)
            trace = MemoryRecallTrace.objects.create(
                space=space,
                npc=self.char1,
                purpose="agency",
                query_hash="a" * 64,
                query_preview="archive access",
                status=MemoryRecallTrace.Status.SUCCEEDED,
                max_tokens=800,
                top_k=6,
                result_count=1,
                result_refs=[
                    {
                        "memory_id": "m-1",
                        "evidence_refs": ["activity:9"],
                    }
                ],
                context_text=(
                    "Long-term memory evidence: the administrator refused, "
                    "but searching for a public pass succeeded."
                ),
                finished_at=timezone.now(),
                expires_at=timezone.now() + timedelta(minutes=5),
            )
            self.char1.attributes.add("pass_available", True)
            row = facade.request_review(npc=self.char1, reason="memory-test")
            scheduler._claim_next()
            client = _CaptureClient(
                [self._content("keep", "agency.search_pass")]
            )
            scheduler.process_request(row.id, client=client)
            row.refresh_from_db()
            trace.refresh_from_db()
            self.assertTrue(client.prompts, row.error)
            self.assertIn("administrator refused", client.prompts[0])
            self.assertIn("cannot override the GoalChecker", client.prompts[0])
            self.assertEqual(
                row.parsed["candidate_snapshot"]["memory_recall_trace_id"],
                trace.id,
            )
            self.assertTrue(
                row.parsed["candidate_snapshot"]["memory_context_injected"]
            )
            self.assertEqual(row.action_id, "agency.search_pass")
            self.assertTrue(self.char1.attributes.get("archive_access"))
            self.assertTrue(trace.injected_at)

    def _content(self, goal_op, action_id):
        return (
            '{"version":"agency.decision.v1",'
            f'"motive_id":{self.profile.current_motive_id},'
            f'"goal_op":"{goal_op}","action_id":"{action_id}",'
            '"target_id":null,"params":{},"speech":"",'
            '"new_goal_candidate_key":"","review_after_seconds":1}'
        )


class AgencyCommandTests(EvenniaCommandTest):
    def test_non_builder_cannot_inspect_another_npc(self):
        self.call(
            CmdAgency(),
            f"/status {self.char1.dbref}",
            "Builder permission is required to inspect another object's Agency state.",
            caller=self.char2,
        )
