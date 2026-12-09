from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from twisted.internet import defer

from evennia.utils.test_resources import EvenniaTest

from activity.models import ActivityEvent
from llmagent.edge_memory.backend import MemoryBackendError
from llmagent.edge_memory.facade import (
    EdgeMemoryPermissionError,
    EdgeMemoryRollbackError,
    facade,
)
from llmagent.edge_memory.events import handle_activity_event
from llmagent.edge_memory.hindsight import HindsightBackend
from llmagent.edge_memory.scheduler import scheduler
from llmagent.edge_memory.types import (
    HealthResult,
    MemoryHit,
    MemoryReceipt,
    RecallResult,
)
from llmagent.models import (
    MemoryEpoch,
    MemoryEvidenceClaim,
    MemoryRecallTrace,
    MemoryRetainOperation,
    MemorySpace,
    LLMAgentProfile,
    RPAudienceEmission,
    RPBeat,
    RPObservationReceipt,
    RPResolution,
    RPScene,
)


EDGE_SETTINGS = {
    "LLMAGENT_EDGE_MEMORY_ENABLED": True,
    "LLMAGENT_MEMORY_GAME_UID": "edge-test-world",
    "LLMAGENT_MEMORY_BACKEND": "hindsight",
    "LLMAGENT_MEMORY_EPOCH_GUARD_PATH": "",
    "LLMAGENT_HINDSIGHT_RETAIN_ASYNC": True,
    "LLMAGENT_HINDSIGHT_RECALL_MAX_TOKENS": 800,
    "LLMAGENT_HINDSIGHT_RECALL_TOP_K": 6,
    "LLMAGENT_EDGE_MEMORY_RECALL_CACHE_SECONDS": 300,
    "LLMAGENT_EDGE_MEMORY_TRIGGER_ACTIVITY_KEYS": ("sleep",),
}


class FakeBackend:
    key = "fake"

    def __init__(self, *, hits=()):
        self.hits = tuple(hits)
        self.retains = []
        self.operation_ids = []

    def health(self):
        return defer.succeed(HealthResult("fake", True, "ok"))

    def retain(self, space, episode, *, operation_id):
        self.retains.append((space.external_bank_id, episode, operation_id))
        return defer.succeed(
            MemoryReceipt(
                backend="fake",
                external_document_id=episode.document_id,
                external_operation_id=operation_id,
                status="accepted",
                trace={"phase": "submit"},
            )
        )

    def operation(self, space, operation_id):
        self.operation_ids.append(operation_id)
        return defer.succeed(
            {
                "operation_id": operation_id,
                "status": "completed",
                "trace": {"phase": "poll"},
            }
        )

    def recall(self, space, query):
        return defer.succeed(
            RecallResult(
                backend="fake",
                hits=self.hits,
                trace={"bank": space.external_bank_id},
            )
        )

    def seal(self, space):
        return defer.succeed(
            MemoryReceipt("fake", "", "", "sealed", {})
        )


class OfflineBackend(FakeBackend):
    def retain(self, space, episode, *, operation_id):
        return defer.fail(MemoryBackendError("sidecar offline"))

    def recall(self, space, query):
        return defer.fail(MemoryBackendError("sidecar offline"))


@override_settings(**EDGE_SETTINGS)
class EdgeMemoryControlPlaneTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        self.char1.key = "Listener"
        self.char1.save()
        self.char2.key = "Enemy"
        self.char2.save()

    def _receipt(self, *, observer=None):
        observer = observer or self.char1
        scene = RPScene.objects.create(
            scope_object=self.room1,
            scene_kind=f"memory-test-{observer.id}",
        )
        beat = RPBeat.objects.create(
            scene=scene,
            beat_index=1,
            status=RPBeat.Status.COMMITTED,
            membership_revision=1,
        )
        RPResolution.objects.create(
            beat=beat,
            resolver_id="test",
            canonical_facts=[
                {
                    "fact_id": "secret-map",
                    "kind": "action",
                    "payload": {"description": "The secret map changed hands."},
                }
            ],
        )
        view = {
            "observer_id": observer.id,
            "facts": [
                {
                    "fact_id": "heard-voice",
                    "kind": "speech",
                    "modalities": ["auditory"],
                    "actor_id": None,
                    "payload": {"text": "Meet after midnight."},
                }
            ],
            "redactions": ["secret-map:not_audible"],
        }
        emission = RPAudienceEmission.objects.create(
            beat=beat,
            view_hash=f"view-{observer.id}",
            observation_view=view,
            text="An unfamiliar voice says, “Meet after midnight.”",
            status=RPAudienceEmission.Status.SUCCEEDED,
            idempotency_key=f"memory-emission-{observer.id}",
        )
        return RPObservationReceipt.objects.create(
            beat=beat,
            observer=observer,
            emission=emission,
            view_hash=emission.view_hash,
            fact_refs=["heard-voice"],
            observation_view=view,
            modalities=["auditory"],
            identified_entities=[],
            redactions=["secret-map:not_audible"],
            emission_text=emission.text,
            delivery_status=RPObservationReceipt.DeliveryStatus.DELIVERED,
            idempotency_key=f"memory-receipt-{observer.id}",
        )

    def test_epoch_space_address_is_stable_and_rotation_isolates(self):
        first = facade.ensure_active_epoch()
        same = facade.ensure_active_epoch()
        self.assertEqual(first.id, same.id)
        space = facade.ensure_space(owner=self.char1)
        owner_uid = space.owner_uid
        self.assertNotIn(self.char1.key.lower(), space.external_bank_id)
        self.assertFalse(
            space.external_bank_id.endswith(f"-npc-{self.char1.id}")
        )
        self.assertTrue(space.external_bank_id.endswith(owner_uid))
        other_backend_space = facade.ensure_space(
            owner=self.char1,
            backend="secondary",
        )
        self.assertNotEqual(
            other_backend_space.external_bank_id,
            space.external_bank_id,
        )
        self.assertIn("-secondary-", other_backend_space.external_bank_id)

        second = facade.rotate_epoch(reason="hard reset")
        first.refresh_from_db()
        space.refresh_from_db()
        self.assertEqual(first.status, MemoryEpoch.Status.SEALED)
        self.assertEqual(space.status, MemorySpace.Status.SEALED)
        self.assertEqual(second.parent_id, first.id)
        next_space = facade.ensure_space(owner=self.char1)
        self.assertEqual(next_space.owner_uid, owner_uid)
        self.assertNotEqual(next_space.external_bank_id, space.external_bank_id)

    def test_selected_and_core_only_inheritance_create_derived_documents(self):
        parent = facade.ensure_active_epoch()
        parent_space = facade.ensure_space(owner=self.char1)
        selected = facade.rotate_epoch(
            reason="selected branch",
            inherit_policy=MemoryEpoch.InheritPolicy.SELECTED,
        )
        operation = facade.queue_inherited_memory(
            npc=self.char1,
            derived_from_epoch=parent,
            derived_from_memory_id="memory-17",
            text="The listener remembers a deliberately selected warning.",
            transfer_reason="builder selected this warning for the branch",
            memory_type="experience",
        )
        metadata = operation.payload["metadata"]
        self.assertEqual(operation.space.epoch_id, selected.id)
        self.assertEqual(
            metadata["derived_from_epoch"],
            str(parent.epoch_uid),
        )
        self.assertEqual(metadata["derived_from_memory_id"], "memory-17")
        self.assertEqual(
            metadata["source_bank_id"],
            parent_space.external_bank_id,
        )
        self.assertEqual(operation.trigger, "inheritance")

        selected_space = operation.space
        core_epoch = facade.rotate_epoch(
            reason="core branch",
            inherit_policy=MemoryEpoch.InheritPolicy.CORE_ONLY,
        )
        with self.assertRaises(EdgeMemoryPermissionError):
            facade.queue_inherited_memory(
                npc=self.char1,
                derived_from_epoch=selected,
                derived_from_memory_id="memory-18",
                text="An ordinary experience must not cross a core-only branch.",
                transfer_reason="negative test",
                memory_type="experience",
            )
        core = facade.queue_inherited_memory(
            npc=self.char1,
            derived_from_epoch=selected,
            derived_from_memory_id="core-1",
            text="A deliberately curated core identity statement.",
            transfer_reason="preserve the selected core identity",
            memory_type="core",
        )
        self.assertEqual(core.space.epoch_id, core_epoch.id)
        self.assertEqual(
            core.payload["metadata"]["source_bank_id"],
            selected_space.external_bank_id,
        )

    def test_external_epoch_guard_fails_closed_after_database_rollback(self):
        guard_directory = Path(settings.GAME_DIR) / ".test-tmp"
        guard_directory.mkdir(parents=True, exist_ok=True)
        guard_path = guard_directory / f"epoch-guard-{uuid4().hex}.json"
        try:
            with override_settings(
                LLMAGENT_MEMORY_EPOCH_GUARD_PATH=str(guard_path)
            ):
                first = facade.ensure_active_epoch()
                self.assertTrue(guard_path.exists())
                second = facade.rotate_epoch(reason="future branch")
                self.assertEqual(
                    facade.epoch_guard_status()["guard_epoch_uid"],
                    str(second.epoch_uid),
                )

                # Simulate restoring only an older database snapshot while the
                # database-external guard remains at the newer timeline.
                second.status = MemoryEpoch.Status.SEALED
                second.save(update_fields=["status", "updated_at"])
                first.status = MemoryEpoch.Status.ACTIVE
                first.sealed_at = None
                first.save(
                    update_fields=["status", "sealed_at", "updated_at"]
                )
                with self.assertRaises(EdgeMemoryRollbackError):
                    facade.ensure_active_epoch()
                self.assertEqual(
                    facade.epoch_guard_status(epoch=first)["status"],
                    "mismatch",
                )

                recovered = facade.branch_epoch(
                    parent_epoch=first,
                    reason="operator recovery after rollback",
                )
                self.assertEqual(
                    facade.epoch_guard_status(epoch=recovered)["status"],
                    "ok",
                )
        finally:
            if guard_path.exists():
                guard_path.unlink()

    def test_retain_uses_only_owned_receipt_view_not_canonical_facts(self):
        own = self._receipt(observer=self.char1)
        operation = facade.queue_sleep_retain(
            npc=self.char1,
            receipt_ids=[own.id],
            source_ref="sleep-one",
        )
        encoded = operation.payload["text"]
        self.assertIn("Meet after midnight", encoded)
        self.assertIn("secret-map:not_audible", encoded)
        self.assertNotIn("The secret map changed hands", encoded)
        self.assertEqual(operation.evidence_refs, [f"receipt:{own.id}"])

        with self.assertRaises(EdgeMemoryPermissionError):
            facade.queue_sleep_retain(
                npc=self.char2,
                receipt_ids=[own.id],
                source_ref="stolen-memory",
            )

    def test_activity_authorization_and_evidence_dedupe(self):
        event = ActivityEvent.objects.create(
            event_type="activity_completed",
            receiver=self.char1,
            actor=self.char1,
            target=self.char2,
            location=self.room1,
            game_second=100,
            body="Listener completed a private search.",
        )
        operation = facade.queue_sleep_retain(
            npc=self.char1,
            activity_event_ids=[event.id],
            source_ref="sleep-activity",
        )
        same = facade.queue_sleep_retain(
            npc=self.char1,
            activity_event_ids=[event.id],
            source_ref="another-source-name",
        )
        self.assertEqual(operation.id, same.id)
        self.assertEqual(MemoryEvidenceClaim.objects.count(), 1)

        outsider = self.account.create_character(
            key="Outsider",
            location=self.room1,
            home=self.room1,
        )[0]
        with self.assertRaises(EdgeMemoryPermissionError):
            facade.queue_sleep_retain(
                npc=outsider,
                activity_event_ids=[event.id],
                source_ref="unauthorized",
            )

    def test_explicit_sleep_activity_queues_outbox_without_http(self):
        LLMAgentProfile.objects.create(
            npc=self.char1,
            persona="A tired observer.",
        )
        event = ActivityEvent.objects.create(
            event_type="activity_completed",
            receiver=self.char1,
            actor=self.char1,
            location=self.room1,
            game_second=200,
            body="Listener completed sleep.",
            metadata={"activity_key": "sleep"},
        )
        rows = handle_activity_event(event)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, MemoryRetainOperation.Status.PENDING)
        self.assertIn(f"activity:{event.id}", rows[0].evidence_refs)

    def test_async_retain_tracks_stable_operation_and_recovers(self):
        receipt = self._receipt()
        operation = facade.queue_sleep_retain(
            npc=self.char1,
            receipt_ids=[receipt.id],
            source_ref="sleep-async",
        )
        backend = FakeBackend()
        operation.status = MemoryRetainOperation.Status.RUNNING
        operation.attempts = 1
        operation.backend_status = "submitting"
        operation.save()
        result = scheduler.process_retain(operation.id, backend=backend)
        self.assertTrue(result.called)
        operation.refresh_from_db()
        self.assertEqual(operation.status, MemoryRetainOperation.Status.WAITING)
        self.assertEqual(
            operation.external_operation_id,
            str(operation.operation_uuid),
        )

        operation.status = MemoryRetainOperation.Status.RUNNING
        operation.backend_status = "polling"
        operation.save()
        result = scheduler.process_retain(operation.id, backend=backend)
        self.assertTrue(result.called)
        operation.refresh_from_db()
        self.assertEqual(operation.status, MemoryRetainOperation.Status.COMMITTED)
        self.assertEqual(
            backend.retains[0][2],
            backend.operation_ids[0],
        )

        operation.status = MemoryRetainOperation.Status.RUNNING
        operation.save()
        scheduler.recover_running()
        operation.refresh_from_db()
        self.assertEqual(operation.status, MemoryRetainOperation.Status.RETRY)

    def test_twenty_five_sleep_jobs_wait_for_idle_and_start_one_retain(self):
        for index in range(25):
            event = ActivityEvent.objects.create(
                event_type="activity_completed",
                receiver=self.char1,
                actor=self.char1,
                location=self.room1,
                game_second=300 + index,
                body=f"Bounded sleep evidence {index}.",
            )
            facade.queue_sleep_retain(
                npc=self.char1,
                activity_event_ids=[event.id],
                source_ref=f"bounded-sleep-{index}",
            )
        self.assertEqual(
            MemoryRetainOperation.objects.filter(
                status=MemoryRetainOperation.Status.PENDING
            ).count(),
            25,
        )
        busy_dispatcher = SimpleNamespace(
            snapshot=lambda: {"in_flight": 1, "queued": 2}
        )
        with patch(
            "llmagent.edge_memory.scheduler.get_dispatcher",
            return_value=busy_dispatcher,
        ):
            self.assertEqual(scheduler.pump(), 0)

        idle_dispatcher = SimpleNamespace(
            snapshot=lambda: {"in_flight": 0, "queued": 0}
        )
        with (
            patch(
                "llmagent.edge_memory.scheduler.get_dispatcher",
                return_value=idle_dispatcher,
            ),
            patch.object(scheduler, "process_retain") as process,
        ):
            self.assertEqual(scheduler.pump(), 1)
            process.assert_called_once()
        self.assertEqual(
            MemoryRetainOperation.objects.filter(
                status=MemoryRetainOperation.Status.RUNNING
            ).count(),
            1,
        )
        self.assertEqual(
            MemoryRetainOperation.objects.filter(
                status=MemoryRetainOperation.Status.PENDING
            ).count(),
            24,
        )

    def test_recall_is_bounded_cached_and_current_epoch_only(self):
        trace = facade.request_recall(
            npc=self.char1,
            query="How did I obtain archive access?",
            purpose="agency",
        )
        trace.status = MemoryRecallTrace.Status.RUNNING
        trace.attempts = 1
        trace.save()
        backend = FakeBackend(
            hits=(
                MemoryHit(
                    backend="fake",
                    external_memory_id="memory-1",
                    text="The administrator refused, but a public pass was later found.",
                    memory_type="experience",
                    score=0.9,
                    evidence_refs=("receipt:7", "activity:9"),
                ),
            )
        )
        result = scheduler.process_recall(trace.id, backend=backend)
        self.assertTrue(result.called)
        trace.refresh_from_db()
        self.assertEqual(trace.status, MemoryRecallTrace.Status.SUCCEEDED)
        self.assertIn("administrator refused", trace.context_text)
        self.assertEqual(
            trace.result_refs[0]["evidence_refs"],
            ["receipt:7", "activity:9"],
        )
        old_space_id = trace.space_id

        facade.rotate_epoch(reason="rollback branch")
        old = MemoryRecallTrace.objects.get(id=trace.id)
        self.assertEqual(old.space_id, old_space_id)
        self.assertFalse(
            MemoryRecallTrace.objects.filter(
                space_id=old_space_id,
                space__status=MemorySpace.Status.ACTIVE,
            ).exists()
        )
        new_trace = facade.request_recall(
            npc=self.char1,
            query="How did I obtain archive access?",
            purpose="agency",
        )
        self.assertNotEqual(new_trace.space_id, old_space_id)
        self.assertEqual(new_trace.status, MemoryRecallTrace.Status.PENDING)

    def test_offline_recall_fails_empty_without_touching_world(self):
        self.char1.attributes.add("archive_access", False)
        trace = facade.request_recall(
            npc=self.char1,
            query="Can memory grant archive access?",
        )
        trace.status = MemoryRecallTrace.Status.RUNNING
        trace.save()
        result = scheduler.process_recall(trace.id, backend=OfflineBackend())
        self.assertTrue(result.called)
        trace.refresh_from_db()
        self.assertEqual(trace.status, MemoryRecallTrace.Status.FAILED)
        self.assertEqual(trace.context_text, "")
        self.assertFalse(self.char1.attributes.get("archive_access"))

    def test_recall_timeout_is_audited_as_empty_timed_out_result(self):
        trace = facade.request_recall(
            npc=self.char1,
            query="This backend request will time out.",
        )
        trace.status = MemoryRecallTrace.Status.RUNNING
        trace.save()
        scheduler._fail_recall(
            trace.id,
            MemoryBackendError("timeout waiting for sidecar"),
            started=timezone.now(),
        )
        trace.refresh_from_db()
        self.assertEqual(trace.status, MemoryRecallTrace.Status.TIMED_OUT)
        self.assertEqual(trace.context_text, "")
        self.assertEqual(trace.result_refs, [])


class _FakeAgent:
    def __init__(self):
        self.requests = []

    def request(self, method, url, headers, producer):
        self.requests.append((method, url, headers, producer))
        return defer.succeed(SimpleNamespace(code=200))


@override_settings(
    LLMAGENT_HINDSIGHT_RETAIN_ASYNC=True,
    LLMAGENT_HINDSIGHT_RECALL_BUDGET="low",
)
class HindsightAdapterTests(EvenniaTest):
    def test_official_retain_and_recall_shapes_are_parsed(self):
        agent = _FakeAgent()
        backend = HindsightBackend(
            agent=agent,
            base_url="http://memory.invalid",
            api_key="secret-not-persisted",
        )
        space = SimpleNamespace(external_bank_id="bank-1")
        from llmagent.edge_memory.types import MemoryEpisode, MemoryQuery

        episode = MemoryEpisode(
            document_id="scene-1",
            text="Observed a quiet exchange.",
            occurred_at=timezone.now(),
            evidence_refs=("receipt:1",),
            tags=("visibility:private",),
            metadata={"receipt_ids": [1]},
        )
        with patch(
            "llmagent.edge_memory.hindsight.readBody",
            side_effect=[
                defer.succeed(
                    json.dumps(
                        {"operation_id": "op-1", "status": "accepted"}
                    ).encode("utf-8")
                ),
                defer.succeed(
                    json.dumps(
                        {
                            "results": [
                                {
                                    "id": "m-1",
                                    "content": "Observed a quiet exchange.",
                                    "type": "observation",
                                    "scores": {"final": 0.8},
                                    "metadata": {
                                        "evidence_refs": '["receipt:1"]'
                                    },
                                }
                            ],
                            "trace": {"request_id": "r-1"},
                        }
                    ).encode("utf-8")
                ),
            ],
        ):
            retained = backend.retain(
                space,
                episode,
                operation_id="00000000-0000-0000-0000-000000000001",
            )
            recalled = backend.recall(
                space,
                MemoryQuery(text="What happened?", max_tokens=800),
            )
        self.assertTrue(retained.called)
        self.assertTrue(recalled.called)
        self.assertEqual(retained.result.external_operation_id, "op-1")
        self.assertEqual(recalled.result.hits[0].evidence_refs, ("receipt:1",))
        self.assertEqual(recalled.result.hits[0].score, 0.8)
        self.assertIn(
            b"/v1/default/banks/bank-1/memories",
            agent.requests[0][1],
        )
        retain_body = json.loads(agent.requests[0][3].body.decode("utf-8"))
        self.assertNotIn("observation_scopes", retain_body["items"][0])
        self.assertEqual(
            retain_body["items"][0]["tags"],
            ["visibility:private"],
        )
        recall_body = json.loads(agent.requests[1][3].body.decode("utf-8"))
        self.assertEqual(
            recall_body["types"],
            ["world", "experience", "observation"],
        )
        self.assertIn(
            b"/v1/default/banks/bank-1/memories/recall",
            agent.requests[1][1],
        )
