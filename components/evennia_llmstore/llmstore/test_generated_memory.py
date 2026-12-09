from django.test import override_settings
from evennia.utils.test_resources import EvenniaTest

from activity.models import ActivityEvent
from llmstore.context import ContextAssembler, ContextRequest
from llmstore.models import LLMStore
from llmstore.services import apply_generated_memory, rebuild_generated_summary


class GeneratedMemoryWriteTests(EvenniaTest):
    def _event(self, *, actor=None, target=None, receiver=None, body="Observed event"):
        return ActivityEvent.objects.create(
            event_type="conversation",
            actor=actor,
            target=target,
            receiver=receiver,
            location=self.room1,
            game_second=100,
            body=body,
        )

    def _write(self, event, body, request_id=1):
        return apply_generated_memory(
            {
                "entry_type": "memory_event",
                "body": body,
                "kind": "event",
                "importance": 85,
                "confidence": 0.95,
                "evidence_ids": [event.id],
                "target_id": event.target_id,
                "location_id": event.location_id,
                "keys": ["meeting"],
            },
            actor=self.char1,
            source_namespace="llmagent.memory:test",
            source_ref=f"request:{request_id}",
            request_id=request_id,
        )

    def test_unrelated_or_fabricated_evidence_writes_nothing(self):
        unrelated = self._event(actor=self.char2)
        result = self._write(unrelated, "This must be rejected.")
        self.assertFalse(result.accepted)
        missing = apply_generated_memory(
            {
                "entry_type": "memory_event",
                "body": "Missing evidence.",
                "kind": "event",
                "importance": 90,
                "confidence": 0.99,
                "evidence_ids": [unrelated.id + 999],
            },
            actor=self.char1,
            source_namespace="llmagent.memory:test",
            source_ref="missing",
            request_id=2,
        )
        self.assertFalse(missing.accepted)
        self.assertEqual(LLMStore.objects.count(), 0)

    def test_invalid_namespace_identifiers_and_duplicate_evidence_write_nothing(self):
        event = self._event(actor=self.char1)
        invalid_namespace = apply_generated_memory(
            {
                "entry_type": "memory_event",
                "body": "Wrong namespace.",
                "evidence_ids": [event.id],
            },
            actor=self.char1,
            source_namespace="project.memory:test",
            source_ref="invalid-namespace",
            request_id=1,
        )
        invalid_identifier = apply_generated_memory(
            {
                "entry_type": "memory_event",
                "body": "Wrong target identifier.",
                "evidence_ids": [event.id],
                "target_id": "not-an-id",
            },
            actor=self.char1,
            source_namespace="llmagent.memory:test",
            source_ref="invalid-identifier",
            request_id=2,
        )
        duplicated = apply_generated_memory(
            {
                "entry_type": "memory_event",
                "body": "Duplicated evidence.",
                "evidence_ids": [event.id, event.id],
            },
            actor=self.char1,
            source_namespace="llmagent.memory:test",
            source_ref="duplicated-evidence",
            request_id=3,
        )
        self.assertFalse(invalid_namespace.accepted)
        self.assertFalse(invalid_identifier.accepted)
        self.assertFalse(duplicated.accepted)
        self.assertEqual(LLMStore.objects.count(), 0)

    def test_generated_write_is_llm_only_and_hash_idempotent(self):
        event = self._event(actor=self.char1, target=self.char2)
        first = self._write(event, "They agreed to meet tomorrow.")
        second = self._write(event, "They agreed to meet tomorrow.", request_id=2)
        self.assertTrue(first.accepted)
        self.assertEqual(first.entry.id, second.entry.id)
        self.assertEqual(first.entry.visibility, LLMStore.Visibility.LLM_ONLY)
        self.assertEqual(first.entry.entry_type, LLMStore.EntryType.MEMORY_EVENT)
        self.assertEqual(LLMStore.objects.count(), 1)

    def test_every_seven_events_rebuilds_and_supersedes_summary(self):
        event = self._event(actor=self.char1)
        for index in range(7):
            self._write(event, f"First cycle memory {index}.", request_id=index + 1)
        first = rebuild_generated_summary(
            actor=self.char1, source_namespace="llmagent.memory:test", interval=7
        )
        self.assertIsNotNone(first)
        for index in range(7, 14):
            self._write(event, f"Second cycle memory {index}.", request_id=index + 1)
        second = rebuild_generated_summary(
            actor=self.char1, source_namespace="llmagent.memory:test", interval=7
        )
        first.refresh_from_db()
        self.assertEqual(first.memory_state, LLMStore.MemoryState.SUPERSEDED)
        self.assertEqual(second.memory_state, LLMStore.MemoryState.PINNED)

    def test_summary_boundary_is_not_skipped_by_multi_entry_batch(self):
        event = self._event(actor=self.char1)
        for index in range(9):
            self._write(event, f"Batched memory {index}.", request_id=index + 1)
        summary = rebuild_generated_summary(
            actor=self.char1, source_namespace="llmagent.memory:test", interval=7
        )
        self.assertIsNotNone(summary)
        self.assertEqual(summary.metadata["generation"], 1)


@override_settings(
    LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
    LLMSTORE_RECENT_EVENT_LIMIT=0,
    LLMSTORE_MEMORY_TOP_K=6,
    LLMSTORE_MEMORY_TOKEN_LIMIT=3000,
    LLMSTORE_MEMORY_SUMMARY_TOKEN_LIMIT=800,
)
class GeneratedMemorySelectionTests(EvenniaTest):
    def _memory(self, body, *, target=None, importance=50, token_estimate=16):
        return LLMStore.objects.create(
            entry_type=LLMStore.EntryType.MEMORY_EVENT,
            source_type=LLMStore.SourceType.OBSERVED,
            visibility=LLMStore.Visibility.LLM_ONLY,
            scope=LLMStore.Scope.CHARACTER,
            body=body,
            actor=self.char1,
            character=self.char1,
            target=target,
            importance=importance,
            priority=importance,
            token_estimate=token_estimate,
            insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
        )

    def test_actor_only_does_not_load_ordinary_situational_memory(self):
        self._memory("An unrelated recollection without matching context.", importance=50)
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, location=self.room1, target=self.char2)
        )
        self.assertNotIn("An unrelated recollection", result.text)

    def test_target_match_loads_memory_and_top_k_caps_salient_events(self):
        self._memory("A target-specific recollection.", target=self.char2, importance=100)
        for index in range(8):
            self._memory(f"SALIENT-MEMORY-{index}", importance=80 + index)
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, location=self.room1, target=self.char2, token_budget=10000)
        )
        self.assertIn("A target-specific recollection.", result.text)
        self.assertLessEqual(result.text.count("SALIENT-MEMORY-"), 5)
        self.assertIn("memory top-k exhausted", result.trace.render())

    def test_superseded_and_over_budget_summary_are_never_injected(self):
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.MEMORY_SUMMARY,
            source_type=LLMStore.SourceType.INFERRED,
            visibility=LLMStore.Visibility.LLM_ONLY,
            scope=LLMStore.Scope.CHARACTER,
            body="SUPERSEDED SUMMARY",
            actor=self.char1,
            character=self.char1,
            memory_state=LLMStore.MemoryState.SUPERSEDED,
            importance=90,
            token_estimate=16,
            insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
        )
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.MEMORY_SUMMARY,
            source_type=LLMStore.SourceType.INFERRED,
            visibility=LLMStore.Visibility.LLM_ONLY,
            scope=LLMStore.Scope.CHARACTER,
            body="OVER BUDGET SUMMARY",
            actor=self.char1,
            character=self.char1,
            memory_state=LLMStore.MemoryState.PINNED,
            importance=90,
            token_estimate=801,
            insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
        )
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, location=self.room1, target=self.char2, token_budget=10000)
        )
        self.assertNotIn("SUPERSEDED SUMMARY", result.text)
        self.assertNotIn("OVER BUDGET SUMMARY", result.text)
        self.assertIn("memory summary token budget exhausted", result.trace.render())
