"""Neutral host integration tests; no gameplay project is imported."""
import json
from unittest.mock import patch
from django.test import override_settings
from evennia.utils.test_resources import EvenniaTest
from twisted.internet.defer import succeed
from agency.models import AgencyProfile
from llmagent.models import MemoryGenerationRequest, MemoryEvidenceCursor
from llmagent.test_host_runtime import config
from llmstore.context import ContextRequest
from llmstore.models import LLMStore
from cognition.context import Entry, Request, assemble
from cognition.host import CognitionHost
from cognition.models import Plan
from cognition.service import enqueue, apply_result, recover
from cognition.scheduler import process, pump
from cognition.protocol import parse


class FixtureHost(CognitionHost):
    """Explicit test facts only. This adapter is not installed or enabled by default."""
    evidence_source = 'fixture.fact'

    def ensure(self, npc):
        profile = AgencyProfile.objects.get(npc=npc, active=True)
        plan, _ = Plan.objects.get_or_create(npc=npc)
        return profile, plan

    def revision(self, npc):
        return npc.db.test_revision or 0

    def entries(self, domain, npc, request):
        if domain == 'background':
            return []
        return [Entry(domain, f'fixture.{domain}:{npc.pk}', 'A traveller observes a quiet gate.', (npc.pk,), True)]

    def plan_choices(self, npc):
        return [{'label': 'Observe', 'args': {'template': 'observe'}}]

    def goal_keys(self, npc):
        return []

    def evidence(self, npc, *, after, cutoff_tick):
        facts = npc.db.test_facts or []
        return [{'id': row['id'], 'ref': f"fixture.fact:{row['id']}", 'text': row['text'], 'required': True}
                for row in facts if row['id'] > after and row['tick'] <= cutoff_tick][:8]

    def references_visible(self, npc, refs, metadata):
        if npc.db.revoke_evidence:
            return False
        allowed = {e['ref'] for e in self.evidence(npc, after=0, cutoff_tick=metadata['cutoff_tick'])}
        for ref in refs:
            if ref in allowed:
                continue
            if not ref.startswith('memory:'):
                return False
            row = LLMStore.objects.filter(pk=int(ref.split(':')[1]), character=npc,
                                         status='active').exclude(memory_state__in=['forgotten','superseded']).first()
            if not row or not set(row.metadata.get('evidence_refs', [])) <= allowed:
                return False
        return True

    def store_request(self, npc, request):
        return ContextRequest(character=npc, account=npc.account, location=npc.location,
                              input_text=request.query, token_budget=100000, defer_llmstore_budget=True)

    def store_visible(self, row, request):
        return row.character_id == request.character.pk and row.metadata.get('kind') not in {'persona','background'}

    def memory_visible(self, npc, entry, cutoff_tick):
        return self.references_visible(npc, entry.metadata.get('evidence_refs', []), {'cutoff_tick':cutoff_tick})

    def validate_background(self, npc, entries):
        if entries:
            raise ValueError('This fixture has no published backgrounds')

    def model_config(self):
        return config(max_tokens=800)

    def model_client(self):
        raise AssertionError('Regression tests must inject a model explicitly')


NOOP = {'memories': [], 'goal_op': 'keep', 'goal_key': '', 'plan': None}


@override_settings(COGNITION_ENABLED=True, COGNITION_HOST_ADAPTER='cognition.tests.FixtureHost')
class CognitionTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        AgencyProfile.objects.create(npc=self.char1, goal_text='Observe the gate', goal_status='active')
        self.char1.db.test_facts = [{'id': 1, 'tick': 1, 'text': 'The gate was closed.'}]

    def task(self, kind='plan', source='test', cutoff=1):
        return enqueue(self.char1, kind=kind, source_ref=source, cutoff_tick=cutoff)

    def run_result(self, req, result):
        class Client:
            calls = 0
            def complete_structured_resolved(self, *args, **kwargs):
                self.calls += 1
                return succeed(json.dumps(result))
        client = Client()
        out, errors = [], []
        process(req.pk, client=client).addCallbacks(out.append, errors.append)
        self.assertFalse(errors, errors)
        req.refresh_from_db()
        return req, client.calls

    def memory(self, **updates):
        row = {'body': 'The gate was closed.', 'kind': 'event', 'evidence': ['fixture.fact:1'], 'confidence': 0.9}
        row.update(updates)
        return {**NOOP, 'memories': [row]}

    def test_disabled_does_not_create_tasks(self):
        with override_settings(COGNITION_ENABLED=False):
            with self.assertRaises(ValueError):
                self.task()
        self.assertFalse(MemoryGenerationRequest.objects.exists())

    def test_host_required_and_not_implicitly_enabled(self):
        with override_settings(COGNITION_HOST_ADAPTER=''):
            with self.assertRaises(ValueError):
                self.task()

    def test_plan_is_intention_not_world_action(self):
        req = self.task()
        result = {**NOOP, 'plan': {'milestones':['Observe'], 'steps':[{'template':'observe','condition':'when free'}],
                                  'blocked_reason':'', 'evidence':[]}}
        req, calls = self.run_result(req, result)
        self.assertEqual(req.status, 'committed')
        self.assertEqual(calls, 1)
        self.assertEqual(Plan.objects.get(npc=self.char1).steps[0]['template'], 'observe')
        self.assertEqual(self.char1.location, self.room1)

    def test_dedupe_and_frozen_world(self):
        req = self.task()
        self.assertEqual(self.task().pk, req.pk)
        self.char1.db.test_facts = [{'id':2,'tick':2,'text':'Later fact'}]
        req.refresh_from_db()
        self.assertEqual(req.metadata['evidence'][0]['ref'], 'fixture.fact:1')
        self.assertNotIn('Later fact', str(req.metadata['context']))

    def test_private_memory_and_replay(self):
        req, calls = self.run_result(self.task('consolidate'), self.memory())
        self.assertEqual(req.status, 'committed', req.error)
        entry = LLMStore.objects.get(pk=req.committed_memory_ids[0])
        self.assertEqual(entry.character_id, self.char1.pk)
        self.assertEqual(entry.visibility, 'llm_only')
        self.assertEqual(entry.metadata['known_tick'], 1)
        apply_result(req.pk, self.memory())
        self.assertEqual(LLMStore.objects.filter(character=self.char1).count(), 1)

    def test_repeat_evidence_does_not_call_model(self):
        earlier = self.task('consolidate', 'earlier')
        later = self.task('consolidate', 'later')
        self.run_result(earlier, self.memory())
        later, calls = self.run_result(later, self.memory())
        self.assertEqual(calls, 0)
        self.assertEqual(later.status, 'noop')

    def test_low_confidence_does_not_become_retrievable_memory(self):
        req, _ = self.run_result(self.task('consolidate'), self.memory(confidence=0.2))
        self.assertFalse(req.committed_memory_ids)
        self.assertEqual(req.result_json['memories'][0]['confidence'], 0.2)

    def test_revoked_evidence_rejects_application(self):
        req = self.task('consolidate')
        self.char1.db.revoke_evidence = True
        req, _ = self.run_result(req, self.memory())
        self.assertEqual(req.status, 'retry')
        self.assertFalse(LLMStore.objects.filter(character=self.char1).exists())

    def test_stale_plan_does_not_override_current_world(self):
        req = self.task()
        self.char1.db.test_revision = 1
        result = {**NOOP, 'plan': {'milestones':['Old'], 'steps':[], 'blocked_reason':'', 'evidence':[]}}
        req, _ = self.run_result(req, result)
        self.assertEqual(req.metadata['application'], 'stale')
        self.assertEqual(Plan.objects.get(npc=self.char1).revision, 0)

    def test_ready_result_replays_without_new_generation(self):
        req = self.task()
        req.status, req.result_json = 'ready', NOOP
        req.save()
        req, calls = self.run_result(req, NOOP)
        self.assertEqual((req.status, calls), ('noop', 0))

    def test_recovery_and_legacy_queue_isolation(self):
        from llmagent.memory.scheduler import scheduler
        from llmagent.memory.service import finalize_request, MemoryGenerationError
        req = self.task()
        self.assertIsNone(scheduler._claim_next())
        req.status = 'running'
        req.save()
        self.assertEqual(scheduler.recover_running(), 0)
        self.assertIsNone(scheduler.process_request(req.pk))
        self.assertEqual(recover(), 1)
        with self.assertRaises(MemoryGenerationError):
            finalize_request(req.pk, force=True)

    def test_full_request_budget_prevents_network(self):
        req = self.task()
        with override_settings(COGNITION_CONTEXT_CAPACITY=100):
            req, calls = self.run_result(req, NOOP)
        self.assertEqual(calls, 0)
        self.assertEqual(req.status, 'retry')

    def test_protocol_rejects_world_writes_and_fake_refs(self):
        for result in ({**NOOP,'reward':10}, self.memory(evidence=['fixture.fact:999']),
                       {**NOOP,'plan':{'milestones':[],'steps':[{'template':'attack','condition':'now'}],
                                     'blocked_reason':'','evidence':[]}}):
            with self.assertRaises(ValueError):
                parse(json.dumps(result), state='plan', allowed_refs={'fixture.fact:1'}, allowed_templates={'observe'}, goal_keys=set())

    def test_required_cognitive_entries_cannot_bypass_permissions(self):
        class Engines:
            def collect(self, domain, request):
                return [Entry(domain,'private:1','secret',(self.char2.pk,),True)]
        engines = Engines()
        engines.char2 = self.char2
        with self.assertRaises(ValueError):
            assemble(Request(self.char1.pk,'plan',1), engines, policy={'persona':1000})
