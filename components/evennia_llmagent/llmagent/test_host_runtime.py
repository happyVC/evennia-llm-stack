from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from twisted.internet.defer import succeed
from llmagent.host_runtime import StrictHostClient, parse_proposal, request
from llmagent import diagnostics
from llmagent.registry import ResolvedLLMConfig
from llmstore.runtime import Entry, ContextEngine, ContextError


def config(**changes):
    values = dict(purpose='host.test', endpoint_key='local', preset_key='test', adapter_key='openai_compatible',
                  base_url='http://127.0.0.1:1234/v1', model='test', api_key='never-record-this', timeout=10,
                  max_tokens=100, response_format='none', provider_options={}, prompt_suffix='suffix', source='test')
    values.update(changes)
    return ResolvedLLMConfig(**values)


class HostRuntimeTests(TestCase):
    def setUp(self):
        with diagnostics._lock:
            diagnostics._records.clear()

    def test_proposals_do_not_allow_world_patches(self):
        candidates = [{'action': 'wait', 'args': {'ticks': 1}}]
        proposal = parse_proposal('{"choice":0,"text":"wait"}', state='Life', output='choice', choices=candidates)
        proposal.intent['args']['ticks'] = 9
        self.assertEqual(candidates[0]['args']['ticks'], 1)
        for text in ('{"choice":true,"text":"x"}', '{"choice":1,"text":"x"}',
                     '{"choice":0,"text":"x","reward":100}'):
            with self.assertRaises(ValueError):
                parse_proposal(text, state='Life', output='choice', choices=candidates)
        with self.assertRaises(ValueError):
            parse_proposal('{"command":"attack"}', state='Chat', output='text')

    def test_strict_transport_does_not_fallback(self):
        client = StrictHostClient()
        with patch.object(client, '_post', side_effect=ValueError('unsupported')) as post:
            with self.assertRaises(ValueError):
                client._post_with_response_format(config(response_format='json_object'), {})
            self.assertEqual(post.call_count, 1)

    def test_actual_request_diagnostics_and_choice_boundary(self):
        class Client:
            def complete_resolved(self, conf, prompt, *, system):
                self.prompt = prompt
                return succeed('{"choice":0,"text":"wait"}')
        client = Client()
        options = dict(engines={'scene': ContextEngine('scene')}, states={'Life': ('scene',)},
                       budgets={'scene': 300, 'operations': 500}, capacity=3000, safety=100, wrapper=100)
        results = []
        request(config(), state='Life', actor='npc', sources=lambda name: [Entry('s','scene','world','Quiet.','fixture')],
                context_options=options, output='choice', choices=[{'action':'wait'}], client=client).addCallback(results.append)
        self.assertEqual(results[0].intent, {'action':'wait'})
        self.assertIn('request.legal_candidates', client.prompt)
        record = diagnostics.recent()[0]
        self.assertTrue(record['prompt'].endswith('suffix'))
        self.assertNotIn('never-record-this', str(record))
        record['messages'].clear()
        self.assertEqual(len(diagnostics.recent()[0]['messages']), 2)

    def test_diagnostics_have_count_and_byte_limits(self):
        for i in range(25):
            diagnostics.record('test','Chat',str(i),config(),'system','hello')
        self.assertEqual(len(diagnostics.recent()),20)
        self.assertIsNone(diagnostics.record('test','Chat','x',config(),'system','x' * 2_000_001))
        self.assertEqual(len(diagnostics.recent()),20)
