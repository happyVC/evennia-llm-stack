from django.conf import settings
from django.test import SimpleTestCase, override_settings
from evennia.utils.create import create_object
from evennia.utils.test_resources import EvenniaTest
from twisted.internet import defer

from llmstore.context import ContextRequest, ContextTrace

from llmagent.conversation.context import ConversationContextProvider
from llmagent.conversation.protocol import (
    ConversationProtocolError,
    ResponseDecision,
    TurnDecision,
    parse_invitation,
)
from llmagent.conversation.scheduler import _bounded_int, scheduler
from llmagent.conversation.tools import ConversationToolError, tools
from llmagent.dispatcher import reset_dispatcher_for_tests
from llmagent.models import (
    ConversationParticipant,
    ConversationSession,
    ConversationTurn,
    ConversationTurnRequest,
)
from llmagent.tools import tools as llmagent_tools


CONVERSATION_SETTINGS = {
    "LLMAGENT_CONVERSATION_ENABLED": True,
    "LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED": True,
    "LLMAGENT_CONVERSATION_POLICY_CLASS": "llmagent.conversation.policy.DefaultConversationPolicy",
    "LLMAGENT_CONVERSATION_MAX_TURNS": 8,
    "LLMAGENT_CONVERSATION_CLOSING_TURNS": 1,
    "LLMAGENT_CONVERSATION_MAX_FAILURES": 2,
    "LLMAGENT_CONVERSATION_CONTEXT_TURNS": 8,
    "LLMAGENT_CONVERSATION_CONTEXT_TOKEN_BUDGET": 1600,
}


class ConversationConfigurationTests(SimpleTestCase):
    @override_settings(LLMAGENT_CONVERSATION_MAX_TOKENS=30000)
    def test_long_conversation_token_limit_is_not_clipped_to_legacy_ceiling(self):
        self.assertEqual(
            _bounded_int("LLMAGENT_CONVERSATION_MAX_TOKENS", 1200, 64, 50000),
            30000,
        )


class _FakeClient:
    def __init__(self, content):
        self.content = content

    def complete_structured_resolved(self, *args, **kwargs):
        return defer.succeed(self.content)


@override_settings(**CONVERSATION_SETTINGS)
class ConversationToolTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        reset_dispatcher_for_tests()
        from llmagent.tests import _bootstrap_test_registry

        _bootstrap_test_registry()
        self.char1.move_to(self.room2, quiet=True)
        self.char2.move_to(self.room2, quiet=True)
        typeclass = getattr(
            settings,
            "CRAWLERBRAIN_NPC_TYPECLASS",
            getattr(settings, "BASE_CHARACTER_TYPECLASS", "typeclasses.characters.Character"),
        )
        self.npc1 = create_object(typeclass, key="Conversation A", location=self.room1, home=self.room1)
        self.npc2 = create_object(typeclass, key="Conversation B", location=self.room1, home=self.room1)
        llmagent_tools.ensure_profile(self.npc1, persona="A sociable test NPC")
        llmagent_tools.ensure_profile(self.npc2, persona="A careful test NPC")

    def test_candidates_are_same_room_and_addressable(self):
        candidates = tools.candidates(self.npc1)
        self.assertEqual([candidate.obj for candidate in candidates], [self.npc2])
        self.npc2.move_to(self.room2, quiet=True)
        self.assertEqual(tools.candidates(self.npc1), [])

    def test_one_active_reservation_per_participant(self):
        session = tools.propose(
            initiator=self.npc1,
            invitee=self.npc2,
            topic="weather",
            source="api",
            visible_text="Talk?",
        )
        self.assertEqual(session.status, ConversationSession.Status.PROPOSED)
        with self.assertRaises(ConversationToolError):
            tools.propose(
                initiator=self.npc1,
                invitee=self.npc2,
                topic="another topic",
                source="player",
            )

    def test_host_managed_session_ignores_generic_time_expiry(self):
        session = tools.start_accepted(
            initiator=self.npc1,
            invitee=self.npc2,
            authority_mode="full_beat",
            schedule_turns=False,
            lifecycle_policy="host_managed",
            source="host-test",
        )
        self.assertIsNone(session.deadline_game_second)
        self.assertIsNone(session.idle_expires_at)
        self.assertEqual(
            session.metadata["lifecycle_policy"],
            "host_managed",
        )

        tools.expire_due()
        session.refresh_from_db()
        self.assertEqual(session.status, ConversationSession.Status.ACTIVE)

    def test_accept_and_max_turns_close_deterministically(self):
        session = tools.propose(
            initiator=self.npc1,
            invitee=self.npc2,
            topic="short test",
            source="api",
            visible_text="Talk?",
        )
        tools.accept(session_id=session.id, responder=self.npc2)
        session.refresh_from_db()
        session.max_turns = 1
        session.save(update_fields=["max_turns"])
        pending = session.turn_requests.filter(status=ConversationTurnRequest.Status.PENDING).first()
        pending.status = ConversationTurnRequest.Status.EXPIRED
        pending.save(update_fields=["status"])
        tools.append_player_turn(session_id=session.id, speaker=self.npc1, text="One bounded turn.")
        session.refresh_from_db()
        self.assertEqual(session.status, ConversationSession.Status.CLOSED)
        self.assertEqual(session.end_reason, "max_turns")
        self.assertEqual(session.turns.count(), 1)
        self.assertFalse(session.participants.filter(active=True).exists())

    def test_closing_allows_only_one_farewell(self):
        session = tools.propose(
            initiator=self.npc1,
            invitee=self.npc2,
            topic="closing test",
            source="api",
            visible_text="Talk?",
        )
        tools.accept(session_id=session.id, responder=self.npc2)
        request = session.turn_requests.filter(status=ConversationTurnRequest.Status.PENDING).latest("id")
        request.status = ConversationTurnRequest.Status.RUNNING
        request.attempts = 1
        request.save(update_fields=["status", "attempts"])
        tools.apply_turn_result(
            request.id,
            TurnDecision("end", self.npc2.id, "We should stop here.", "natural_end"),
        )
        session.refresh_from_db()
        self.assertEqual(session.status, ConversationSession.Status.CLOSING)
        farewell = session.turn_requests.filter(status=ConversationTurnRequest.Status.PENDING).latest("id")
        farewell.status = ConversationTurnRequest.Status.RUNNING
        farewell.attempts = 1
        farewell.save(update_fields=["status", "attempts"])
        tools.apply_turn_result(
            farewell.id,
            TurnDecision("end", self.npc1.id, "Goodbye.", "natural_end"),
        )
        session.refresh_from_db()
        self.assertEqual(session.status, ConversationSession.Status.CLOSED)
        self.assertEqual(session.turns.count(), 2)
        self.assertFalse(session.turn_requests.filter(status=ConversationTurnRequest.Status.PENDING).exists())

    def test_context_is_scoped_to_active_session(self):
        session = tools.propose(
            initiator=self.npc1,
            invitee=self.npc2,
            topic="context test",
            source="api",
            visible_text="Talk?",
        )
        tools.accept(session_id=session.id, responder=self.npc2)
        block = ConversationContextProvider().collect(
            ContextRequest(character=self.npc1, location=self.room1),
            ContextTrace(),
        )[0]
        self.assertEqual(block.slot, "conversation")
        self.assertIn(f"session_id: {session.id}", block.body)
        self.assertIn("context test", block.body)

    def test_autonomous_scheduler_runs_invite_and_response_protocols(self):
        session = tools.propose(
            initiator=self.npc1,
            invitee=self.npc2,
            topic="scheduler test",
            source="crawler",
        )
        invitation = session.turn_requests.get(kind=ConversationTurnRequest.Kind.INVITATION)
        invitation.status = ConversationTurnRequest.Status.RUNNING
        invitation.attempts = 1
        invitation.save(update_fields=["status", "attempts"])
        scheduler.process_request(
            invitation.id,
            client=_FakeClient(
                '{"version":"conversation.invite.v1","action":"invite",'
                f'"target_id":{self.npc2.id},"topic":"scheduler test","visible_text":"Shall we talk?"}}'
            ),
        )
        invitation.refresh_from_db()
        session.refresh_from_db()
        self.assertEqual(invitation.status, ConversationTurnRequest.Status.SUCCEEDED)
        response = session.turn_requests.get(kind=ConversationTurnRequest.Kind.INVITATION_RESPONSE)
        response.status = ConversationTurnRequest.Status.RUNNING
        response.attempts = 1
        response.save(update_fields=["status", "attempts"])
        scheduler.process_request(
            response.id,
            client=_FakeClient(
                '{"version":"conversation.response.v1","decision":"accept",'
                '"visible_text":"Yes.","reason_code":"interested"}'
            ),
        )
        session.refresh_from_db()
        self.assertEqual(session.status, ConversationSession.Status.ACTIVE)
        self.assertTrue(session.turn_requests.filter(kind=ConversationTurnRequest.Kind.NORMAL).exists())

    def test_stale_request_is_not_applied(self):
        session = tools.propose(
            initiator=self.npc1,
            invitee=self.npc2,
            topic="stale test",
            source="api",
            visible_text="Talk?",
        )
        request = session.turn_requests.get(kind=ConversationTurnRequest.Kind.INVITATION_RESPONSE)
        request.status = ConversationTurnRequest.Status.RUNNING
        request.attempts = 1
        request.save(update_fields=["status", "attempts"])
        session.revision += 1
        session.save(update_fields=["revision"])
        tools.apply_response_result(request.id, ResponseDecision("accept", "Yes.", "interested"))
        request.refresh_from_db()
        self.assertEqual(request.status, ConversationTurnRequest.Status.EXPIRED)

    def test_protocol_rejects_unreserved_target(self):
        with self.assertRaises(ConversationProtocolError):
            parse_invitation(
                '{"version":"conversation.invite.v1","action":"invite",'
                '"target_id":999999,"topic":"x","visible_text":"hello"}',
                allowed_target_ids={self.npc2.id},
            )
