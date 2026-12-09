import json
from dataclasses import replace
from unittest.mock import patch

from django.test import override_settings
from evennia.utils.create import create_object
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest
from twisted.internet import defer, task

from activity.models import ActivityEvent
from llmagent.client import OpenAICompatibleClient, _ResponseFormatRejected
from llmagent.commands import CmdLLMMemory
from llmagent.dispatcher import LLMAgentDispatcher, reset_dispatcher_for_tests
from llmagent.memory.evidence import collect_evidence
from llmagent.memory.protocol import MEMORY_SCHEMA_VERSION, MemoryProtocolError, parse_memory_response
from llmagent.memory.scheduler import scheduler
from llmagent.memory.service import save_generation_result
from llmagent.memory.tools import MemoryToolError, tools as memory_tools
from llmagent.models import LLMAgentProfile, MemoryEvidenceCursor, MemoryGenerationRequest
from llmstore.models import LLMStore


def _episode(event, *, confidence=0.95, kind="event", summary="A durable event happened."):
    return {
        "summary": summary,
        "kind": kind,
        "importance": 75,
        "confidence": confidence,
        "evidence_event_ids": [event.id],
        "target_id": event.target_id,
        "location_id": event.location_id,
        "keys": ["durable-event"],
        "durability": "stable",
    }


class MemoryProtocolTests(EvenniaTest):
    def test_invalid_json_and_out_of_snapshot_evidence_are_rejected(self):
        with self.assertRaises(MemoryProtocolError):
            parse_memory_response("not json", allowed_event_ids={1})
        payload = {
            "version": MEMORY_SCHEMA_VERSION,
            "episodes": [
                {
                    "summary": "Invented evidence.",
                    "kind": "event",
                    "importance": 90,
                    "confidence": 0.99,
                    "evidence_event_ids": [999],
                    "target_id": None,
                    "location_id": None,
                    "keys": [],
                    "durability": "stable",
                }
            ],
        }
        with self.assertRaises(MemoryProtocolError):
            parse_memory_response(json.dumps(payload), allowed_event_ids={1})

    def test_duplicate_evidence_ids_are_rejected(self):
        payload = {
            "version": MEMORY_SCHEMA_VERSION,
            "episodes": [
                {
                    "summary": "Repeated evidence must not inflate support.",
                    "kind": "event",
                    "importance": 70,
                    "confidence": 0.9,
                    "evidence_event_ids": [1, 1],
                    "target_id": None,
                    "location_id": None,
                    "keys": [],
                    "durability": "stable",
                }
            ],
        }
        with self.assertRaises(MemoryProtocolError):
            parse_memory_response(json.dumps(payload), allowed_event_ids={1})

    def test_schema_fallback_still_rejects_wrong_field_types_and_extra_fields(self):
        payload = {
            "version": MEMORY_SCHEMA_VERSION,
            "episodes": [
                {
                    "summary": "Malformed confidence.",
                    "kind": "event",
                    "importance": 70,
                    "confidence": "high",
                    "evidence_event_ids": [1],
                    "target_id": None,
                    "location_id": None,
                    "keys": [],
                    "durability": "stable",
                    "unexpected": True,
                }
            ],
        }
        with self.assertRaises(MemoryProtocolError):
            parse_memory_response(json.dumps(payload), allowed_event_ids={1})

    @override_settings(
        LLMAGENT_MEMORY_MAX_TOKENS=1024,
        LLMAGENT_REQUEST_BODY={"max_tokens": 50000, "temperature": 0.7, "top_p": 0.8},
    )
    def test_custom_schema_falls_back_without_losing_memory_limits(self):
        class CapturingClient(OpenAICompatibleClient):
            def __init__(self):
                self.calls = []

            def _post(self, config, payload):
                self.calls.append(payload)
                if len(self.calls) == 1:
                    return defer.fail(_ResponseFormatRejected(400, "schema unsupported"))
                return defer.succeed('{"version":"ok"}')

        from llmagent.tests import _fake_resolved

        config = replace(
            _fake_resolved(response_format="json_schema"),
            temperature=0.2,
            max_tokens=1024,
            top_p=0.8,
        )
        client = CapturingClient()
        values = []
        client.complete_structured_resolved(
            config,
            "prompt",
            system="system",
            schema_name="memory_schema",
            schema={"type": "object"},
        ).addCallback(values.append)
        self.assertEqual(values, ['{"version":"ok"}'])
        self.assertEqual(client.calls[0]["response_format"]["type"], "json_schema")
        self.assertEqual(client.calls[1]["response_format"], {"type": "json_object"})
        for payload in client.calls:
            self.assertEqual(payload["max_tokens"], 1024)
            self.assertEqual(payload["temperature"], 0.2)
            self.assertEqual(payload["top_p"], 0.8)

    @override_settings(
        LLMAGENT_REQUEST_BODY={"response_format": {"type": "project_default"}},
    )
    def test_structured_fallback_can_remove_project_response_format(self):
        class CapturingClient(OpenAICompatibleClient):
            def __init__(self):
                self.calls = []

            def _post(self, config, payload):
                self.calls.append(payload)
                if len(self.calls) < 3:
                    return defer.fail(_ResponseFormatRejected(400, "format unsupported"))
                return defer.succeed('{"version":"ok"}')

        from llmagent.tests import _fake_resolved

        config = replace(
            _fake_resolved(
                response_format="json_schema",
                provider_options={"response_format": {"type": "project_default"}},
            ),
            max_tokens=256,
        )
        client = CapturingClient()
        values = []
        client.complete_structured_resolved(
            config,
            "prompt",
            system="system",
            schema_name="memory_schema",
            schema={"type": "object"},
        ).addCallback(values.append)
        self.assertEqual(values, ['{"version":"ok"}'])
        self.assertNotIn("response_format", client.calls[2])


class MemoryDispatcherTests(EvenniaTest):
    def test_queued_rp_runs_before_memory(self):
        clock = task.Clock()
        dispatcher = LLMAgentDispatcher(max_in_flight=1, max_queue=4, clock=clock)
        gate = defer.Deferred()
        order = []
        dispatcher.submit(npc_id=1, factory=lambda: gate, priority=100, kind="rp")
        dispatcher.submit(
            npc_id=2,
            factory=lambda: order.append("memory") or defer.succeed(None),
            priority=10,
            kind="memory",
        )
        dispatcher.submit(
            npc_id=3,
            factory=lambda: order.append("rp") or defer.succeed(None),
            priority=100,
            kind="rp",
        )
        gate.callback(None)
        self.assertEqual(order, ["rp", "memory"])


@override_settings(
    LLMAGENT_MEMORY_WRITE_MODE="auto",
    LLMAGENT_MEMORY_CONFIDENCE_THRESHOLD=0.8,
    LLMAGENT_MEMORY_MAX_EVENTS=40,
)
class MemoryGenerationTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        reset_dispatcher_for_tests()
        from llmagent.tests import _bootstrap_test_registry

        _bootstrap_test_registry()

    def tearDown(self):
        reset_dispatcher_for_tests()
        super().tearDown()

    def _event(self, *, actor=None, target=None, receiver=None, body="A meaningful exchange."):
        return ActivityEvent.objects.create(
            event_type="conversation",
            actor=actor,
            target=target,
            receiver=receiver,
            location=self.room1,
            game_second=100,
            body=body,
        )

    def _request(self, event, source_ref="activity:1"):
        return memory_tools.request_generation(
            npc=self.char1,
            source="test.sleep",
            source_ref=source_ref,
            evidence_until_event_id=event.id,
            commit_policy="confirmed",
        )

    def test_request_is_idempotent_and_cursor_sets_next_range(self):
        event = self._event(actor=self.char1)
        cursor = MemoryEvidenceCursor.objects.create(
            npc=self.char1, last_committed_event_id=max(0, event.id - 1)
        )
        first = self._request(event)
        second = self._request(event)
        self.assertEqual(first.id, second.id)
        self.assertEqual(first.evidence_start_event_id, cursor.last_committed_event_id + 1)
        self.assertEqual(first.evidence_end_event_id, event.id)

    def test_source_ref_collision_across_npcs_is_reported_as_ambiguous(self):
        event = self._event(actor=self.char1)
        shared_ref = "activity:shared"
        self._request(event, source_ref=shared_ref)
        memory_tools.request_generation(
            npc=self.char2,
            source="test.sleep",
            source_ref=shared_ref,
            evidence_until_event_id=event.id,
            commit_policy="confirmed",
        )
        with self.assertRaisesRegex(MemoryToolError, "ambiguous"):
            memory_tools.confirm_generation(source="test.sleep", source_ref=shared_ref)

    def test_evidence_requires_explicit_participation_and_deduplicates(self):
        unrelated = self._event(actor=self.char2, body="Same routine line.")
        kept = self._event(receiver=self.char1, actor=self.char2, body="Same routine line.")
        duplicate = self._event(receiver=self.char1, actor=self.char2, body="Same routine line.")
        request = self._request(duplicate, source_ref="activity:dedupe")
        ids = [event.id for event in collect_evidence(request)]
        self.assertNotIn(unrelated.id, ids)
        self.assertEqual(ids, [duplicate.id])

    def test_confirm_before_ready_commits_exactly_once(self):
        event = self._event(actor=self.char1, target=self.char2)
        request = self._request(event, source_ref="activity:early")
        memory_tools.confirm_generation(source=request.source, source_ref=request.source_ref)
        request.refresh_from_db()
        self.assertIsNotNone(request.commit_authorized_at)
        request.status = MemoryGenerationRequest.Status.RUNNING
        request.save(update_fields=["status", "updated_at"])
        save_generation_result(
            request.id,
            {"version": MEMORY_SCHEMA_VERSION, "episodes": [_episode(event)]},
            [event.id],
        )
        request.refresh_from_db()
        self.assertEqual(request.status, MemoryGenerationRequest.Status.COMMITTED)
        self.assertEqual(len(request.committed_memory_ids), 1)
        entry_count = LLMStore.objects.filter(id__in=request.committed_memory_ids).count()
        memory_tools.confirm_generation(source=request.source, source_ref=request.source_ref)
        self.assertEqual(entry_count, 1)
        self.assertEqual(LLMStore.objects.filter(id__in=request.committed_memory_ids).count(), 1)
        self.assertEqual(
            MemoryEvidenceCursor.objects.get(npc=self.char1).last_committed_event_id,
            event.id,
        )

    def test_low_confidence_routes_whole_batch_to_review_without_cursor(self):
        event = self._event(actor=self.char1)
        request = self._request(event, source_ref="activity:review")
        memory_tools.confirm_generation(source=request.source, source_ref=request.source_ref)
        request.status = MemoryGenerationRequest.Status.RUNNING
        request.save(update_fields=["status", "updated_at"])
        save_generation_result(
            request.id,
            {"version": MEMORY_SCHEMA_VERSION, "episodes": [_episode(event, confidence=0.79)]},
            [event.id],
        )
        request.refresh_from_db()
        self.assertEqual(request.status, MemoryGenerationRequest.Status.REVIEW)
        self.assertFalse(request.committed_memory_ids)
        self.assertEqual(
            MemoryEvidenceCursor.objects.get(npc=self.char1).last_committed_event_id,
            0,
        )
        request = memory_tools.commit_request(request.id)
        self.assertEqual(request.status, MemoryGenerationRequest.Status.COMMITTED)
        self.assertEqual(len(request.committed_memory_ids), 1)

    def test_cancel_never_advances_cursor_or_commits_ready_result(self):
        event = self._event(actor=self.char1)
        request = self._request(event, source_ref="activity:cancel")
        request.status = MemoryGenerationRequest.Status.READY
        request.result_json = {"version": MEMORY_SCHEMA_VERSION, "episodes": [_episode(event)]}
        request.evidence_event_ids = [event.id]
        request.save(update_fields=["status", "result_json", "evidence_event_ids", "updated_at"])
        memory_tools.cancel_generation(
            source=request.source, source_ref=request.source_ref, reason="sleep moved"
        )
        request.refresh_from_db()
        self.assertEqual(request.status, MemoryGenerationRequest.Status.CANCELLED)
        self.assertEqual(
            MemoryEvidenceCursor.objects.get(npc=self.char1).last_committed_event_id,
            0,
        )
        self.assertFalse(LLMStore.objects.filter(metadata__request_id=request.id).exists())

    @override_settings(
        LLMAGENT_MEMORY_ENABLED=True,
        LLMAGENT_MEMORY_EXCLUDED_EVENT_TYPES=("host_sleep_started",),
    )
    def test_empty_evidence_is_noop_without_model_call(self):
        event = ActivityEvent.objects.create(
            event_type="host_sleep_started",
            actor=self.char1,
            receiver=self.char1,
            location=self.room1,
            game_second=100,
            body="Sleep started.",
        )
        LLMAgentProfile.objects.create(npc=self.char1, persona="Test persona")
        request = memory_tools.request_generation(
            npc=self.char1,
            source="test.sleep",
            source_ref="activity:noop",
            evidence_until_event_id=event.id,
            commit_policy="immediate",
        )

        class NoCallClient:
            def complete_structured_resolved(self, *args, **kwargs):
                raise AssertionError("empty evidence must not call the model")

        request.status = MemoryGenerationRequest.Status.RUNNING
        request.attempts = 1
        request.save(update_fields=["status", "attempts", "updated_at"])
        scheduler.process_request(request.id, client=NoCallClient())
        request.refresh_from_db()
        self.assertEqual(request.status, MemoryGenerationRequest.Status.NOOP)

    def test_host_event_types_are_not_excluded_without_configuration(self):
        event = ActivityEvent.objects.create(
            event_type="host_sleep_started",
            actor=self.char1,
            receiver=self.char1,
            location=self.room1,
            game_second=100,
            body="A host-defined event occurred.",
        )
        request = self._request(event, source_ref="activity:host-event")
        self.assertEqual([row.id for row in collect_evidence(request)], [event.id])

    def test_restart_recovery_requeues_running_requests(self):
        event = self._event(actor=self.char1)
        request = self._request(event, source_ref="activity:restart")
        request.status = MemoryGenerationRequest.Status.RUNNING
        request.started_at = request.queued_at
        request.save(update_fields=["status", "started_at", "updated_at"])
        self.assertEqual(scheduler.recover_running(), 1)
        request.refresh_from_db()
        self.assertEqual(request.status, MemoryGenerationRequest.Status.RETRY)
        self.assertIsNone(request.started_at)

    @override_settings(LLMAGENT_MEMORY_ENABLED=True, LLMAGENT_MEMORY_MAX_IN_FLIGHT=1)
    def test_twenty_five_sleep_requests_start_at_most_one_background_job(self):
        npcs = [self.char1, self.char2]
        for index in range(23):
            npcs.append(create_object("typeclasses.characters.Character", key=f"Memory NPC {index}"))
        for npc in npcs:
            event = ActivityEvent.objects.create(
                event_type="conversation",
                actor=npc,
                location=self.room1,
                game_second=100,
                body=f"Meaningful event for {npc.key}.",
            )
            memory_tools.request_generation(
                npc=npc,
                source="load.sleep",
                source_ref=f"activity:{npc.id}",
                evidence_until_event_id=event.id,
                commit_policy="confirmed",
            )
        with patch.object(scheduler, "process_request") as process:
            for _index in range(30):
                scheduler.pump()
        self.assertEqual(process.call_count, 1)
        self.assertEqual(
            MemoryGenerationRequest.objects.filter(
                status=MemoryGenerationRequest.Status.RUNNING
            ).count(),
            1,
        )
        self.assertEqual(
            MemoryGenerationRequest.objects.filter(
                status=MemoryGenerationRequest.Status.PENDING
            ).count(),
            24,
        )


class MemoryBuilderCommandTests(EvenniaCommandTest):
    def setUp(self):
        super().setUp()
        self.char1.permissions.add("Builder")
        event = ActivityEvent.objects.create(
            event_type="conversation",
            actor=self.char2,
            location=self.room1,
            game_second=100,
            body="Builder command evidence.",
        )
        self.request = memory_tools.request_generation(
            npc=self.char2,
            source="command.test",
            source_ref="activity:builder",
            evidence_until_event_id=event.id,
        )

    def test_status_list_show_and_reject(self):
        self.call(CmdLLMMemory(), "/status", "Memory requests:", caller=self.char1)
        self.call(CmdLLMMemory(), "/list", f"#{self.request.id} Char2", caller=self.char1)
        self.call(CmdLLMMemory(), f"/show {self.request.id}", f"#{self.request.id} Char2", caller=self.char1)
        self.call(
            CmdLLMMemory(),
            f"/reject {self.request.id}",
            f"Memory request #{self.request.id} is now cancelled.",
            caller=self.char1,
        )
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, MemoryGenerationRequest.Status.CANCELLED)

    def test_retry_failed_request(self):
        self.request.status = MemoryGenerationRequest.Status.FAILED
        self.request.error = "provider offline"
        self.request.save(update_fields=["status", "error", "updated_at"])
        self.call(
            CmdLLMMemory(),
            f"/retry {self.request.id}",
            f"Memory request #{self.request.id} is now pending.",
            caller=self.char1,
        )
        self.request.refresh_from_db()
        self.assertEqual(self.request.status, MemoryGenerationRequest.Status.PENDING)
