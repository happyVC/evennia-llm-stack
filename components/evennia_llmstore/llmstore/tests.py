import json
from pathlib import Path

from django.test import override_settings
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest

from llmstore.commands import CmdContext, CmdLLMContext, CmdLore, CmdRemember
from llmstore.context import ContextAssembler, ContextRequest
from llmstore.blueprints import blueprint_service
from llmstore.models import ContextBlueprint, ContextBlueprintChange, LLMStore
from llmstore.services import apply_memory_write, ensure_demo_world_lore
from llmstore.token_budget import estimate_tokens, truncate_text
from llmstore.tools import LLMStoreToolError, tools as llmstore_tools


def _test_context_postprocessor(*, blocks, request, trace):
    blocks = list(blocks)
    blocks[0].body += "\npostprocessed"
    trace.budget.append(
        {
            "action": "postprocessed",
            "block_type": blocks[0].block_type,
            "title": blocks[0].title,
            "token_cost": 0,
            "reason": "test hook",
        }
    )
    return blocks


def _test_relation_formatter(*, character, target, request):
    return f"{character.key} -> {target.key}: trust=20"


class LLMStoreModelTests(EvenniaTest):
    def test_create_demo_lore(self):
        entry = ensure_demo_world_lore()
        self.assertEqual(entry.entry_type, LLMStore.EntryType.WORLD_LORE)
        self.assertIn("Example Harbor", entry.keys)

    def test_apply_memory_write_rejects_world_lore(self):
        result = apply_memory_write(
            {
                "entry_type": LLMStore.EntryType.WORLD_LORE,
                "body": "The world is secretly made of glass.",
                "confidence": 0.9,
                "evidence_ids": [1],
            },
            actor=self.char1,
            location=self.room1,
        )
        self.assertFalse(result.accepted)
        self.assertIsNone(result.entry)

    def test_apply_memory_write_accepts_character_lore(self):
        evidence = LLMStore.objects.create(
            entry_type=LLMStore.EntryType.MEMORY_EVENT,
            source_type=LLMStore.SourceType.OBSERVED,
            body="Char talked to Obj.",
            actor=self.char1,
            location=self.room1,
        )
        result = apply_memory_write(
            {
                "entry_type": LLMStore.EntryType.CHARACTER_LORE,
                "body": "Char is interested in old promises.",
                "confidence": 0.75,
                "evidence_ids": [evidence.id],
            },
            actor=self.char1,
            location=self.room1,
        )
        self.assertTrue(result.accepted)
        self.assertEqual(result.entry.source_type, LLMStore.SourceType.INFERRED)


class LLMStoreContextTests(EvenniaTest):
    @override_settings(
        LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
        LLMSTORE_CONTEXT_POSTPROCESSORS=("llmstore.tests._test_context_postprocessor",),
        LLMSTORE_CONTEXT_BLUEPRINTS={
            "npc.direct": {"providers": [{"key": "character", "order": 10}]}
        },
    )
    def test_host_context_postprocessor_runs_before_render(self):
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, purpose="npc.direct"),
            mode="npc_reaction",
        )
        self.assertIn("postprocessed", result.text)
        self.assertIn("reason=test hook", result.trace.render())

    @override_settings(
        LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
        LLMSTORE_CONTEXT_BLUEPRINTS={
            "npc.direct": {
                "token_budget": 512,
                "providers": [
                    {"key": "input", "order": 10, "token_limit": 80},
                    {"key": "character", "order": 20, "token_limit": 80},
                ],
                "system_prompt": "Blueprint system",
                "prompt_prefix": "Blueprint prefix",
            }
        },
    )
    def test_purpose_blueprint_controls_provider_order_budget_and_templates(self):
        result = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                input_text="Blueprint input",
                token_budget=900,
                purpose="npc.direct",
            ),
            mode="npc_reaction",
        )
        self.assertEqual([block.provider for block in result.blocks], ["input", "character"])
        self.assertEqual(result.system_prompt, "Blueprint system")
        self.assertEqual(result.prompt_prefix, "Blueprint prefix")
        self.assertEqual(result.trace.blueprint["token_budget"], 512)
        self.assertEqual(result.trace.blueprint["source"], "settings")

    @override_settings(
        LLMSTORE_CONTEXT_BLUEPRINTS={
            "npc.direct": {
                "token_budget": 512,
                "providers": [{"key": "character", "order": 10}],
            }
        }
    )
    def test_blueprint_bootstrap_edit_and_rollback_are_audited(self):
        plan = blueprint_service.bootstrap(apply=True, actor_ref="Builder")
        self.assertEqual(plan, [{"purpose": "npc.direct", "action": "create"}])
        row = blueprint_service.set_budget("npc.direct", 900, actor_ref="Builder")
        self.assertEqual(row.token_budget, 900)
        change = ContextBlueprintChange.objects.filter(purpose="npc.direct").first()
        rolled_back = blueprint_service.rollback(change.id, actor_ref="Builder")
        self.assertEqual(rolled_back.token_budget, 512)
        self.assertEqual(ContextBlueprint.objects.get(purpose="npc.direct").revision, 3)

    @override_settings(
        LLMSTORE_CONTEXT_BLUEPRINTS={
            "npc.direct": {"providers": [{"key": "character", "order": 10}]}
        }
    )
    def test_disabled_blueprint_remains_manageable_but_blocks_assembly(self):
        blueprint_service.bootstrap(apply=True, actor_ref="Builder")
        blueprint_service.set_enabled("npc.direct", False, actor_ref="Builder")
        self.assertFalse(blueprint_service.resolve("npc.direct").enabled)
        with self.assertRaisesRegex(ValueError, "disabled"):
            ContextAssembler().assemble(
                ContextRequest(character=self.char1, purpose="npc.direct"),
                mode="npc_reaction",
            )

    def test_character_scoped_always_on_lore_does_not_cross_actor_boundary(self):
        for actor, title in ((self.char1, "Char persona"), (self.char2, "Char2 persona")):
            LLMStore.objects.create(
                entry_type=LLMStore.EntryType.CHARACTER_LORE,
                source_type=LLMStore.SourceType.AUTHORED,
                title=title,
                body=title,
                character=actor,
                scope=LLMStore.Scope.CHARACTER,
                always_on=True,
                insertion_mode=LLMStore.InsertionMode.SYSTEM_BLOCK,
            )
        result = ContextAssembler().assemble(ContextRequest(character=self.char1, location=self.room1))
        self.assertIn("Char persona", result.text)
        self.assertNotIn("Char2 persona", result.text)

    def test_npc_reaction_global_budget_includes_headers_and_separators(self):
        result = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                account=self.account,
                location=self.room1,
                target=self.char2,
                input_text="x" * 2000,
                token_budget=64,
            ),
            mode="npc_reaction",
        )
        self.assertLessEqual(estimate_tokens(result.text), 64)
        self.assertTrue(result.trace.budget)

    def test_mixed_language_token_estimator_is_conservative_for_cjk(self):
        self.assertEqual(estimate_tokens("a" * 100), 25)
        self.assertGreaterEqual(estimate_tokens("通用长文本" * 100), 300)
        truncated = truncate_text("通用长文本" * 100, 64)
        self.assertLessEqual(estimate_tokens(truncated), 64)
        self.assertTrue(truncated.endswith("…"))

    @override_settings(
        LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
        LLMSTORE_RECENT_EVENT_LIMIT=5,
        LLMSTORE_RECENT_EVENT_EXCLUDED_TYPES=("scene_frame_updated",),
        LLMSTORE_RECENT_EVENT_TOKEN_LIMIT=40,
    )
    def test_activity_history_excludes_internal_frames_and_deduplicates_bodies(self):
        from activity.tools import tools as activity_tools

        for _ in range(2):
            activity_tools.create_event(
                event_type="llmnpc_say",
                actor=self.char2,
                location=self.room1,
                body="Guide gives the same short answer.",
                broadcast=False,
            )
        activity_tools.create_event(
            event_type="scene_frame_updated",
            actor=self.char2,
            location=self.room1,
            body="A complete internal scene snapshot that must not enter recent dialogue history.",
            broadcast=False,
        )
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char2, location=self.room1, target=self.char1),
            mode="npc_reaction",
        )
        self.assertEqual(result.text.count("Guide gives the same short answer."), 1)
        self.assertNotIn("complete internal scene snapshot", result.text)

    @override_settings(
        LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
        LLMSTORE_RECENT_EVENT_LIMIT=0,
    )
    def test_activity_history_can_be_delegated_to_one_project_provider(self):
        from activity.tools import tools as activity_tools

        activity_tools.create_event(
            event_type="llmnpc_say",
            actor=self.char2,
            location=self.room1,
            body="This event belongs to the project narrative provider.",
            broadcast=False,
        )
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char2, location=self.room1, target=self.char1),
            mode="npc_reaction",
        )
        self.assertNotIn("This event belongs to the project narrative provider.", result.text)

    @override_settings(
        LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
        LLMSTORE_RECENT_EVENT_LIMIT=0,
        LLMSTORE_CONTEXT_BLOCK_TOKEN_LIMITS={"memory": 32},
    )
    def test_per_block_budget_prevents_one_memory_from_starving_context(self):
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.MANUAL_NOTE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Long character note",
            body="通用长文本" * 100,
            character=self.char1,
            actor=self.char1,
            scope=LLMStore.Scope.CHARACTER,
            insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
        )
        result = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                location=self.room1,
                target=self.char2,
                input_text="Please use the note.",
                token_budget=512,
            ),
            mode="npc_reaction",
        )
        memory_blocks = [block for block in result.blocks if block.provider == "llmstore"]
        self.assertEqual(len(memory_blocks), 1)
        self.assertLessEqual(estimate_tokens(memory_blocks[0].render()), 32)
        self.assertTrue(memory_blocks[0].body.endswith("…"))
        self.assertIn("Please use the note.", result.text)

    def test_context_includes_character_location_lore_and_memory(self):
        self.room1.db.desc = "A corner of Example Harbor near a signal marker."
        ensure_demo_world_lore()
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.MANUAL_NOTE,
            source_type=LLMStore.SourceType.AUTHORED,
            body="Char promised to look for the Harbor Beacon.",
            character=self.char1,
            actor=self.char1,
            location=self.room1,
            scope=LLMStore.Scope.CHARACTER,
            insertion_mode=LLMStore.InsertionMode.MEMORY_BLOCK,
        )
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, account=self.account, location=self.room1, target=self.char2)
        )
        self.assertIn("Name: Char", result.text)
        self.assertIn("Example Harbor has an old signal beacon", result.text)
        self.assertIn("Char promised to look", result.text)

    @override_settings(
        LLMSTORE_CHARACTER_STATE_FIELDS=["stamina", "charm", "intelligence", "energy", "mood"],
        LLMSTORE_RELATION_FORMATTER="llmstore.tests._test_relation_formatter",
    )
    def test_context_includes_character_state_and_target_relation(self):
        self.char1.stamina = 64
        self.char1.charm = 55
        self.char1.intelligence = 72
        self.char1.energy = 48
        self.char1.mood = 61
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, account=self.account, location=self.room1, target=self.char2)
        )
        self.assertIn("[character_state] Current character state", result.text)
        self.assertIn("stamina: 64", result.text)
        self.assertIn("[relations] Relevant relations", result.text)
        self.assertIn("Char -> Char2: trust=20", result.text)

    @override_settings(LLMSTORE_RELATION_FORMATTER="")
    def test_relation_provider_is_silent_without_host_formatter(self):
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, target=self.char2)
        )
        self.assertNotIn("[relations]", result.text)
        self.assertNotIn("Relation state unavailable", result.text)

    @override_settings(
        LLMSTORE_CONTEXT_BLUEPRINTS={
            "npc.direct": {
                "token_budget": 512,
                "providers": [
                    {
                        "key": "character_state",
                        "order": 10,
                        "options": {
                            "include_name": False,
                            "fields": [
                                {"name": "vitals", "path": "energy", "label": "energy"},
                                {"name": "vitals", "path": "stress", "label": "stress"},
                                {"name": "missing", "label": "fallback", "default": 7},
                            ],
                        },
                    }
                ],
            }
        }
    )
    def test_character_state_uses_blueprint_allowlist_and_nested_paths(self):
        self.char1.db.vitals = {"energy": 80, "satiety": 70, "stress": 10}
        self.char1.db.libido = 99
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, purpose="npc.direct"),
            mode="npc_reaction",
        )
        self.assertIn("energy: 80", result.text)
        self.assertIn("stress: 10", result.text)
        self.assertIn("fallback: 7", result.text)
        self.assertNotIn("satiety", result.text)
        self.assertNotIn("libido", result.text)

    @override_settings(LLMSTORE_CHARACTER_STATE_FIELDS=[])
    def test_character_state_has_no_game_specific_default_fields(self):
        self.char1.db.libido = 99
        result = ContextAssembler().assemble(ContextRequest(character=self.char1))
        state = next(block for block in result.blocks if block.provider == "character_state")
        self.assertEqual(state.body, "Name: Char")
        self.assertNotIn("libido", result.text)

    def test_context_target_description_can_trigger_lore(self):
        self.char2.db.desc = "A quiet keeper of Example Harbor stories."
        ensure_demo_world_lore()
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, account=self.account, location=self.room1, target=self.char2)
        )
        self.assertIn("Example Harbor has an old signal beacon", result.text)

    def test_context_provider_can_include_activity_scene(self):
        from activity.tools import tools as activity_tools

        event = activity_tools.create_event(
            event_type="test",
            actor=self.char1,
            target=self.char2,
            location=self.room1,
            body="Char asked Guide about the north road caravan.",
            broadcast=False,
        )
        result = ContextAssembler().assemble(
            ContextRequest(
                character=self.char2,
                account=self.account,
                location=self.room1,
                target=self.char1,
                input_text="caravan",
                recent_events=(event,),
            ),
            mode="npc_reaction",
        )
        self.assertIn("[scene] Activity scene", result.text)
        self.assertIn("north road caravan", result.text)

    def test_selector_uses_secondary_keys_and_trace_metadata(self):
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.WORLD_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Promise marker",
            body="The marker matters.",
            keys=["unmatched"],
            secondary_keys=["promise"],
            scope=LLMStore.Scope.GLOBAL,
            priority=3,
            importance=4,
        )
        result = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                account=self.account,
                location=self.room1,
                input_text="Ask about the promise.",
            )
        )
        self.assertIn("The marker matters.", result.text)
        trace_text = result.trace.render()
        self.assertIn("provider=llmstore", trace_text)
        self.assertIn("score=", trace_text)
        self.assertIn("tokens=", trace_text)

    def test_selector_short_ascii_key_requires_exact_token(self):
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.WORLD_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="AI lab",
            body="AI lab access is restricted.",
            keys=["ai"],
        )
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.WORLD_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Rain garden",
            body="Rain garden lore should not appear.",
            keys=["rain"],
        )

        false_match = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                account=self.account,
                location=self.room1,
                input_text="The student said hello.",
            )
        )
        self.assertNotIn("AI lab access is restricted.", false_match.text)
        self.assertNotIn("Rain garden lore should not appear.", false_match.text)

        exact_match = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                account=self.account,
                location=self.room1,
                input_text="Ask about AI.",
            )
        )
        self.assertIn("AI lab access is restricted.", exact_match.text)
        self.assertNotIn("Rain garden lore should not appear.", exact_match.text)

    def test_selector_ignores_single_cjk_key_but_matches_cjk_phrase(self):
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.WORLD_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Door rumor",
            body="Single character door lore should not appear.",
            keys=["门"],
        )
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.WORLD_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Rooftop rumor",
            body="Rooftop phrase lore should appear.",
            keys=["天台"],
        )

        single_char = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                account=self.account,
                location=self.room1,
                input_text="她站在门口。",
            )
        )
        self.assertNotIn("Single character door lore should not appear.", single_char.text)

        phrase = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                account=self.account,
                location=self.room1,
                input_text="她想去天台看看。",
            )
        )
        self.assertIn("Rooftop phrase lore should appear.", phrase.text)

    def test_selector_budget_rejects_lower_ranked_matching_entry(self):
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.WORLD_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="High rank",
            body="High rank selected.",
            keys=["Example Harbor"],
            priority=10,
            importance=10,
            token_estimate=16,
        )
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.WORLD_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Low rank",
            body="Low rank rejected.",
            keys=["Example Harbor"],
            priority=1,
            importance=1,
            token_estimate=16,
        )
        result = ContextAssembler().assemble(
            ContextRequest(
                character=self.char1,
                account=self.account,
                location=self.room1,
                input_text="Example Harbor",
                token_budget=16,
            )
        )
        self.assertIn("High rank selected.", result.text)
        self.assertNotIn("Low rank rejected.", result.text)
        self.assertIn("token budget exhausted", result.trace.render())

    def test_selector_matches_location_and_target_links(self):
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.LOCATION_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Room secret",
            body="This room has a sealed vent.",
            location=self.room1,
            scope=LLMStore.Scope.ROOM,
        )
        LLMStore.objects.create(
            entry_type=LLMStore.EntryType.CHARACTER_LORE,
            source_type=LLMStore.SourceType.AUTHORED,
            title="Target secret",
            body="Char2 knows a shortcut.",
            target=self.char2,
            scope=LLMStore.Scope.NPC,
        )
        result = ContextAssembler().assemble(
            ContextRequest(character=self.char1, account=self.account, location=self.room1, target=self.char2)
        )
        self.assertIn("This room has a sealed vent.", result.text)
        self.assertIn("Char2 knows a shortcut.", result.text)


class LLMStorePackImportTests(EvenniaTest):
    def test_import_pack_minimal_lore_entry(self):
        self.char1.permissions.add("Builder")
        report = llmstore_tools.import_pack(_pack(_entry("example.room.secret")), caller=self.char1)
        self.assertEqual(report.created, 1)
        entry = LLMStore.objects.get(metadata__source_id="example.room.secret")
        self.assertEqual(entry.body, "Imported prompt.")
        self.assertEqual(entry.keys, ["secret"])

    def test_import_pack_memory_entry_uses_shared_structure(self):
        self.char1.permissions.add("Builder")
        data = _pack(
            {
                **_entry("example.memory.cry", entry_type=LLMStore.EntryType.MEMORY_EVENT),
                "placement": {"slot": LLMStore.InsertionMode.MEMORY_BLOCK, "importance": 60},
                "memory": {"state": LLMStore.MemoryState.RAW, "conversation_id": "scene-1", "turn_index": 7},
                "source": {"type": LLMStore.SourceType.OBSERVED, "confidence": 0.9},
            }
        )
        report = llmstore_tools.import_pack(data, caller=self.char1)
        self.assertEqual(report.created, 1)
        entry = LLMStore.objects.get(metadata__source_id="example.memory.cry")
        self.assertEqual(entry.entry_type, LLMStore.EntryType.MEMORY_EVENT)
        self.assertEqual(entry.insertion_mode, LLMStore.InsertionMode.MEMORY_BLOCK)
        self.assertEqual(entry.conversation_id, "scene-1")
        self.assertEqual(entry.turn_index, 7)

    def test_import_pack_updates_same_source_id(self):
        self.char1.permissions.add("Builder")
        report1 = llmstore_tools.import_pack(_pack(_entry("example.room.secret")), caller=self.char1)
        updated = _entry("example.room.secret")
        updated["prompt"] = "Updated prompt."
        report2 = llmstore_tools.import_pack(_pack(updated), caller=self.char1)
        self.assertEqual(report1.created, 1)
        self.assertEqual(report2.updated, 1)
        self.assertEqual(LLMStore.objects.filter(metadata__source_id="example.room.secret").count(), 1)
        self.assertEqual(LLMStore.objects.get(metadata__source_id="example.room.secret").body, "Updated prompt.")

    def test_import_pack_updates_content_hash_match_with_new_source_id(self):
        self.char1.permissions.add("Builder")
        report1 = llmstore_tools.import_pack(_pack(_entry("example.room.secret")), caller=self.char1)
        updated = _entry("example.room.alias")
        updated["title"] = "Imported alias"
        updated["tags"]["triggers"] = ["alias"]
        report2 = llmstore_tools.import_pack(_pack(updated), caller=self.char1)

        self.assertEqual(report1.created, 1)
        self.assertEqual(report2.updated, 1)
        self.assertEqual(LLMStore.objects.count(), 1)
        self.assertFalse(LLMStore.objects.filter(metadata__source_id="example.room.secret").exists())
        entry = LLMStore.objects.get(metadata__source_id="example.room.alias")
        self.assertEqual(entry.title, "Imported alias")
        self.assertEqual(entry.keys, ["alias"])

    def test_import_pack_requires_builder(self):
        class NonBuilder:
            account = None

            def check_permstring(self, _permission):
                return False

        with self.assertRaises(LLMStoreToolError):
            llmstore_tools.import_pack(_pack(_entry("example.room.secret")), caller=NonBuilder())


class LLMStoreToolTests(EvenniaTest):
    def test_tool_facade_builds_context_and_searches_lore(self):
        self.room1.db.desc = "A corner of Example Harbor."
        ensure_demo_world_lore()
        context = llmstore_tools.assemble_context(character=self.char1, account=self.account, location=self.room1)
        self.assertIn("Active character", context.text)
        self.assertTrue(llmstore_tools.search_lore("Harbor Beacon"))

    def test_tool_facade_enforces_builder_for_lore_edits(self):
        class NonBuilder:
            account = None

            def check_permstring(self, _permission):
                return False

        with self.assertRaises(LLMStoreToolError):
            llmstore_tools.create_lore(title="Hidden gate", body="The gate is closed.", caller=NonBuilder())

        self.char1.permissions.add("Builder")
        entry = llmstore_tools.create_lore(title="Hidden gate", body="The gate is closed.", caller=self.char1)
        result = llmstore_tools.set_keys(entry_id=entry.id, keys=["gate", "closed"], caller=self.char1)
        self.assertTrue(result.changed)
        self.assertEqual(result.entry.keys, ["gate", "closed"])


class LLMStoreCommandTests(EvenniaCommandTest):
    @override_settings(
        LLMSTORE_CONTEXT_BLUEPRINTS={
            "npc.direct": {
                "token_budget": 512,
                "providers": [{"key": "character", "order": 10}],
            }
        }
    )
    def test_llmcontext_bootstrap_show_and_provider_edit(self):
        self.char1.permissions.add("Builder")
        self.call(CmdLLMContext(), "/bootstrap/apply", "Applied:\n  npc.direct: create", caller=self.char1)
        shown = self.call(CmdLLMContext(), "/show npc.direct", None, caller=self.char1)
        self.assertIn('"source": "database"', shown)
        self.call(
            CmdLLMContext(),
            "/provider npc.direct = input:on; order=20; tokens=80",
            "Updated npc.direct provider input; revision=2",
            caller=self.char1,
        )

    def test_lore_create_and_search(self):
        self.char1.permissions.add("Builder")
        self.call(
            CmdLore(),
            "/create Example Harbor Beacon = Example Harbor has an old signal beacon.",
            "Created lore #",
            caller=self.char1,
        )
        self.call(CmdLore(), "/search Example Harbor", "ID", caller=self.char1)

    def test_remember_creates_manual_note(self):
        self.call(
            CmdRemember(),
            "I promised to find the Harbor Beacon",
            "Remembered #",
            caller=self.char1,
        )
        self.assertTrue(LLMStore.objects.filter(entry_type=LLMStore.EntryType.MANUAL_NOTE).exists())

    def test_context_command_outputs_character_basic_context(self):
        self.room1.db.desc = "A corner of Example Harbor."
        ensure_demo_world_lore()
        self.call(CmdContext(), "", "[character] Active character", caller=self.char1)

    def test_lore_import_requires_builder(self):
        self.char1.permissions.clear()
        self.account.permissions.clear()
        self.call(CmdLore(), f"/import {_fixture_pack_path()}", "Only Builders can edit lore.", caller=self.char1)

    def test_lore_import_command_imports_pack(self):
        self.char1.permissions.add("Builder")
        self.call(CmdLore(), f"/import {_fixture_pack_path()}", "Imported pack: created=1", caller=self.char1)


def _pack(*entries):
    return {
        "schema": "llmstore.pack.v1",
        "module": "example_world",
        "language": "zh-CN",
        "entries": list(entries),
    }


def _entry(source_id, entry_type=LLMStore.EntryType.LOCATION_LORE):
    return {
        "id": source_id,
        "type": entry_type,
        "title": "Imported title",
        "prompt": "Imported prompt.",
        "summary": "Imported summary.",
        "tags": {
            "triggers": ["secret"],
            "secondary": ["room"],
            "scope": LLMStore.Scope.GLOBAL,
        },
        "activation": {"mode": LLMStore.MatchMode.ANY, "always_on": False},
        "placement": {"slot": LLMStore.InsertionMode.LORE_BLOCK, "priority": 5, "importance": 6},
        "source": {"type": LLMStore.SourceType.IMPORTED, "confidence": 1.0},
    }


def _fixture_pack_path():
    return Path(__file__).with_name("tests_pack_v1.json")
