from django.test.utils import CaptureQueriesContext
from django.db import connection
from evennia.utils.test_resources import EvenniaTest
from llmstore.services import create_entry
from llmstore.runtime_store import entries


class RuntimeStoreTests(EvenniaTest):
    def test_private_scope_and_side_effect_free_reads(self):
        mine = create_entry(entry_type='character_lore', body='Owned detail', character=self.char1,
                            scope='character', visibility='private')
        create_entry(entry_type='character_lore', body='Other secret', character=self.char2,
                     scope='character', visibility='private')
        with CaptureQueriesContext(connection) as queries:
            selected = entries(character=self.char1, location=self.room1, account=self.account)
        self.assertEqual([row.body for row in selected], ['Owned detail'])
        self.assertTrue(all(query['sql'].lstrip().upper().startswith('SELECT') for query in queries))
        mine.refresh_from_db()
        self.assertIsNone(mine.last_used_at)

    def test_unsupported_scopes_and_unknown_conditions_are_denied(self):
        for i, args in enumerate(({'scope':'faction'}, {'scope':'global','condition':'hidden'},
                                  {'scope':'global','visibility':'staff'}, {'scope':'global','metadata':{'knowledge':{'requires':['key']}}})):
            create_entry(entry_type='world_lore', body=f'Conditional {i}', **args)
        self.assertEqual(entries(character=self.char1), [])

    def test_room_scope_needs_exact_current_room(self):
        create_entry(entry_type='location_lore', body='Nearby', location=self.room1, scope='room', visibility='room')
        create_entry(entry_type='location_lore', body='Elsewhere', location=self.room2, scope='room', visibility='room')
        self.assertEqual([e.body for e in entries(character=self.char1, location=self.room1)], ['Nearby'])
