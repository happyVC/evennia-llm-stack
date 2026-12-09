import json
from dataclasses import replace
from unittest import TestCase
from llmstore.runtime import (Binding, ContextEngine, ContextError, Entry, assemble,
                              compact_planning_choices, freeze, restore, token_cost, validate_messages)


class RuntimeTests(TestCase):
    def entry(self, key='identity', **kwargs):
        return Entry(key, 'persona', 'npc', 'A reserved traveller.', 'fixture', **kwargs)

    def build(self, sources, *, engines=None, budgets=None, **kwargs):
        engines = engines or {name: ContextEngine(name) for name in sources}
        options = dict(state='Chat', actor='npc', sources=sources.__getitem__, engines=engines,
                       states={'Chat': tuple(sources)}, budgets=budgets or {name: 1000 for name in sources},
                       capacity=6000, output_reserve=1000, safety=100, wrapper=100)
        options.update(kwargs)
        return assemble(**options)

    def test_required_permission_and_revision(self):
        engine = {'persona': ContextEngine('persona', (Binding(key='identity', revision='2'),))}
        for entry in (self.entry(), self.entry(revision='2', access=('other',)), self.entry(revision='2', valid=False)):
            with self.subTest(entry=entry), self.assertRaises(ContextError):
                self.build({'persona': [entry]}, engines=engine)
        with self.assertRaises(ContextError):
            self.build({'persona': []}, engines=engine)

    def test_required_overflow_is_not_truncated(self):
        with self.assertRaises(ContextError):
            self.build({'persona': [self.entry(tags=('required',))]}, budgets={'persona': 1})

    def test_optional_skip_then_select(self):
        large = replace(self.entry('large', score=100), body='x' * 5000)
        small = self.entry('small')
        result = self.build({'knowledge': [large, small]}, budgets={'knowledge': 100})
        self.assertEqual([e.key for e in result.entries], ['small'])
        self.assertEqual(result.entries[0].body, small.body)

    def test_duplicate_is_billed_once_but_conflict_always_rejected(self):
        entry = self.entry()
        result = self.build({'a': [entry], 'b': [entry]})
        self.assertEqual(len(result.entries), 1)
        self.assertEqual(result.budgets['b'], 0)
        for other in (replace(entry, body='changed'), replace(entry, access=('other',)), replace(entry, valid=False)):
            with self.assertRaises(ContextError):
                self.build({'a': [entry], 'b': [other]})

    def test_history_is_contiguous_suffix(self):
        newest, old = self.entry('new'), self.entry('old')
        middle = replace(self.entry('middle'), body='z' * 5000)
        result = self.build({'history': [newest, middle, old]},
                            engines={'history': ContextEngine('history', continuous=True)}, budgets={'history': 100})
        self.assertEqual([e.key for e in result.entries], ['new'])

    def test_domain_reserves_and_invalid_budget(self):
        for changes in ({'capacity': 100}, {'budgets': {'a': -1}}, {'budgets': {'a': True}},
                        {'extra_engines': ('a',)}, {'extra_engines': ('missing',)}):
            with self.assertRaises(ContextError):
                self.build({'a': []}, **changes)

    def test_complete_messages_include_suffix(self):
        messages = [{'role': 'user', 'content': 'q' + 'long suffix' * 100}]
        with self.assertRaises(ContextError):
            validate_messages(messages, capacity=100, output_reserve=10, safety=5)

    def test_snapshot_detached_and_revalidated(self):
        data = {'a': [self.entry(access=('npc',))]}
        snapshot = json.loads(json.dumps(freeze(data.__getitem__, ('a',))))
        data['a'].clear()
        result = restore(snapshot, revalidate=lambda entry: entry.revision == '1')
        self.assertEqual(result['a'][0].access, ('npc',))
        with self.assertRaises(ContextError):
            restore(snapshot, revalidate=lambda entry: False)

    def test_choice_codec_preserves_candidates_without_commands(self):
        original = {'choices': [{'choice': i, 'label': 'Wait', 'action': 'wait', 'args': {'ticks': i}}
                                 for i in range(20)]}
        value = json.loads(compact_planning_choices(json.dumps(original)))
        self.assertEqual(len(value['choices']), 20)
        self.assertIn('choice', value['choice_columns'])
        self.assertEqual(value['choice_defaults']['action'], 'wait')
