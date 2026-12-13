import json
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings
from evennia.utils.create import create_object as _create_object
from evennia.utils.test_resources import EvenniaCommandTest, EvenniaTest
from twisted.internet import defer, task
from twisted.python.failure import Failure

from activity.models import ActivityEvent, ActiveActivity
from crawlerbrain.models import EasyNPCProfile
from crawlerbrain.tools import tools as crawler_tools
from llmagent.client import LLMProviderConfig, LLMAgentTransportError, OpenAICompatibleClient
from llmagent.commands import CmdLLMNPC, CmdSayTo
from llmagent.dispatcher import (
    LLMAgentBusyError,
    LLMAgentDispatcher,
    LLMAgentQueueFullError,
    LLMAgentQueueTimeoutError,
    reset_dispatcher_for_tests,
)
from llmagent.formatter import LLMDecisionFormatter
from llmagent.models import LLMAgentProfile
from llmagent.registry import (
    EndpointDefinition,
    LLMPurpose,
    PresetDefinition,
    PurposePolicyDefinition,
    RegistryDefaults,
    ResolvedLLMConfig,
    RouteDefinition,
    registry,
)
from llmagent.protocol import LLMAgentProtocolError, RP_DECISION_TEMPLATE, parse_decision
from llmagent.tools import LLMAgentTools, ReactionResult, tools as llmagent_tools
from llmstore.models import LLMStore
from llmstore.token_budget import estimate_tokens


def create_object(typeclass, *args, **kwargs):
    """Resolve the host game's configured ordinary NPC typeclass."""

    if typeclass == "typeclasses.characters.NPC":
        typeclass = getattr(
            settings,
            "CRAWLERBRAIN_NPC_TYPECLASS",
            getattr(settings, "BASE_CHARACTER_TYPECLASS", "typeclasses.characters.Character"),
        )
    return _create_object(typeclass, *args, **kwargs)


def resolved(deferred):
    """Return the result of an already-fired Deferred or re-raise its failure."""

    values = []
    failures = []
    deferred.addCallbacks(values.append, failures.append)
    if failures:
        failures[0].raiseException()
    if not values:
        raise AssertionError("Deferred has not fired.")
    return values[0]


class FakeClient:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.prompts = []
        self.configs = []

    def complete_resolved(self, config, prompt, *, system=None):
        self.prompts.append((system, prompt))
        self.configs.append(config)
        output = self.outputs.pop(0)
        return defer.fail(output) if isinstance(output, Exception) else defer.succeed(output)

    def complete_with_config(self, config, prompt, *, system=None):
        self.configs.append(config)
        self.prompts.append((system, prompt))
        output = self.outputs.pop(0)
        return defer.fail(output) if isinstance(output, Exception) else defer.succeed(output)

    def complete_structured_resolved(self, config, prompt, **kwargs):
        return self.complete_resolved(config, prompt, system=kwargs.get("system"))


class FakeAgent:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def request(self, method, url, headers, body_producer):
        self.requests.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "payload": json.loads(body_producer.body.decode("utf-8")),
            }
        )
        return defer.succeed(self.responses.pop(0))


def _fake_resolved(*, response_format="auto", provider_options=None):
    return ResolvedLLMConfig(
        purpose=LLMPurpose.NPC_DECISION,
        endpoint_key="test.local",
        preset_key="test.primary",
        adapter_key="openai_compatible",
        base_url="https://api.example.test/v1",
        model="gpt-test",
        api_key="secret",
        temperature=0.2,
        max_tokens=123,
        response_format=response_format,
        provider_options=provider_options or {},
    )


class _TestRegistryDefaults:
    def build(self):
        purposes = tuple(LLMPurpose.BUILT_INS)
        return RegistryDefaults(
            endpoints=(EndpointDefinition("test.local", "http://127.0.0.1:1234/v1"),),
            presets=(
                PresetDefinition(
                    "test.primary",
                    "test.local",
                    "test-model",
                    temperature=0.4,
                    max_tokens=5000,
                    response_format="json_schema",
                    capabilities=("json_schema",),
                ),
            ),
            routes=tuple(RouteDefinition(purpose, "test.primary") for purpose in purposes),
            policies=tuple(
                PurposePolicyDefinition(
                    purpose,
                    temperature=0.4,
                    max_tokens=5000,
                    work_class="player_interactive",
                    parallel_group="realtime",
                    priority=90,
                    total_deadline_seconds=60,
                )
                for purpose in purposes
            ),
        )


def _bootstrap_test_registry():
    registry.bootstrap(_TestRegistryDefaults(), apply=True)


class LLMAgentProtocolTests(EvenniaTest):
    def test_rp_decision_template_is_valid_json(self):
        payload = json.loads(RP_DECISION_TEMPLATE)
        self.assertEqual(
            payload,
            {
                "version": "rp.decision.v1",
                "visible_action": {"kind": "sayto", "text": "<in-character reply>"},
            },
        )

    def test_rp_decision_template_has_no_game_specific_content(self):
        forbidden = ("VIP", "云端套房", "艾琳·卡特", "磁性", "sexual", "libido")
        self.assertFalse(any(marker in RP_DECISION_TEMPLATE for marker in forbidden))

    def test_parse_sayto_decision(self):
        decision = parse_decision('{"intent":"sayto","target":"Char","text":"Hello.","reason":"greet"}')
        self.assertEqual(decision.intent, "sayto")
        self.assertEqual(decision.target, "Char")

    def test_accepts_content_and_message_text_aliases(self):
        content = parse_decision('{"intent":"say","content":"Hello.","reason":"ok"}')
        message = parse_decision('{"intent":"say","message":"Hi.","reason":"ok"}')
        self.assertEqual(content.text, "Hello.")
        self.assertEqual(message.text, "Hi.")

    def test_strips_thinking_and_prefers_final_json(self):
        decision = parse_decision(
            '<think>Draft {"intent":"none"}</think>\n'
            '<final_json>{"intent":"say","text":"Ready.","reason":"final"}</final_json>'
        )
        self.assertEqual(decision.intent, "say")
        self.assertEqual(decision.text, "Ready.")

    def test_rejects_unknown_intent(self):
        with self.assertRaises(LLMAgentProtocolError):
            parse_decision('{"intent":"teleport","target":"Char"}')

    def test_rejects_unicode_replacement_character_for_formatter_repair(self):
        with self.assertRaisesRegex(LLMAgentProtocolError, "Unicode replacement"):
            parse_decision('{"intent":"say","text":"broken \ufffd text","reason":"invalid bytes"}')

    def test_rp_mode_rejects_legacy_flat_decision(self):
        with self.assertRaisesRegex(LLMAgentProtocolError, "rp.decision.v1"):
            parse_decision(
                '{"intent":"sayto","target":"Char","text":"Legacy.","reason":"old schema"}',
                require_rp=True,
            )


class LLMAgentClientTests(EvenniaTest):
    @override_settings(LLMAGENT_HTTP_CLOSE_BASE_URLS=["https://api.example.test/v1/"])
    def test_connection_policy_is_per_base_url_and_does_not_change_payload(self):
        pooled = FakeAgent([SimpleNamespace(code=200)] * 2)
        closing = FakeAgent([SimpleNamespace(code=200)] * 2)
        body = b'{"choices":[{"message":{"content":"ok"}}]}'
        with patch("llmagent.client.Agent", side_effect=[pooled, closing]) as factory:
            client = OpenAICompatibleClient(clock=task.Clock())
        self.assertTrue(factory.call_args_list[0].kwargs["pool"].persistent)
        self.assertFalse(factory.call_args_list[1].kwargs["pool"].persistent)
        with patch("llmagent.client.readBody", side_effect=lambda _: defer.succeed(body)):
            for url in ("https://api.example.test/v1", "https://api.example.test/v10",
                        "https://api.example.test/v1/", "https://other.example.test/v1"):
                config = LLMProviderConfig(base_url=url, model="fixture", response_format="json_object")
                self.assertEqual(resolved(client.complete_with_config(config, "hello", system="test")), "ok")
        self.assertEqual([r["url"] for r in closing.requests],
                         [b"https://api.example.test/v1/chat/completions"] * 2)
        self.assertEqual([r["url"] for r in pooled.requests],
                         [b"https://api.example.test/v10/chat/completions",
                          b"https://other.example.test/v1/chat/completions"])
        self.assertEqual(closing.requests[0]["payload"], pooled.requests[0]["payload"])

    @override_settings(LLMAGENT_HTTP_CLOSE_BASE_URLS=["https://api.example.test/v1"])
    def test_injected_agent_keeps_ownership_and_transport_failure_is_not_replayed(self):
        agent = FakeAgent([])
        with patch("llmagent.client.Agent") as factory, patch.object(
            agent, "request", return_value=defer.fail(ConnectionError("connection closed"))
        ) as request:
            client = OpenAICompatibleClient(agent=agent, clock=task.Clock())
            with self.assertRaises(LLMAgentTransportError):
                resolved(client.complete_resolved(_fake_resolved(), "prompt"))
        factory.assert_not_called()
        request.assert_called_once()

    @override_settings(LLMAGENT_HTTP_CLOSE_BASE_URLS=())
    def test_default_uses_only_the_persistent_pool(self):
        with patch("llmagent.client.Agent") as factory:
            client = OpenAICompatibleClient(clock=task.Clock())
        factory.assert_called_once_with(client.reactor, pool=client._conn_pool)
        self.assertTrue(client._conn_pool.persistent)

    def test_invalid_close_url_collections_fail_at_client_creation(self):
        for invalid in ("https://api.example.test/v1", [""], [None], ["/"]):
            with self.subTest(urls=invalid), override_settings(LLMAGENT_HTTP_CLOSE_BASE_URLS=invalid):
                with self.assertRaises(ImproperlyConfigured):
                    OpenAICompatibleClient(clock=task.Clock())

    def test_client_posts_non_blocking_json_object_request(self):
        clock = task.Clock()
        agent = FakeAgent([SimpleNamespace(code=200)])
        client = OpenAICompatibleClient(agent=agent, clock=clock)
        response = {"choices": [{"message": {"content": '{"intent":"say","text":"Hi","reason":"ok"}'}}]}
        with patch("llmagent.client.readBody", return_value=defer.succeed(json.dumps(response).encode("utf-8"))):
            content = resolved(
                client.complete_resolved(
                    _fake_resolved(
                        response_format="json_object",
                        provider_options={"chat_template_kwargs": {"enable_thinking": False}},
                    ),
                    "prompt",
                )
            )
        self.assertIn('"intent":"say"', content)
        self.assertEqual(agent.requests[0]["payload"]["response_format"], {"type": "json_object"})
        self.assertEqual(
            agent.requests[0]["payload"]["chat_template_kwargs"],
            {"enable_thinking": False},
        )

    def test_auto_format_retries_only_on_format_rejection(self):
        clock = task.Clock()
        agent = FakeAgent([SimpleNamespace(code=400), SimpleNamespace(code=200)])
        client = OpenAICompatibleClient(agent=agent, clock=clock)
        success = {"choices": [{"message": {"content": '{"intent":"say","text":"Hi","reason":"ok"}'}}]}
        with patch(
            "llmagent.client.readBody",
            side_effect=[defer.succeed(b"unsupported"), defer.succeed(json.dumps(success).encode("utf-8"))],
        ):
            resolved(client.complete_resolved(_fake_resolved(), "prompt"))
        self.assertEqual(agent.requests[0]["payload"]["response_format"]["type"], "json_schema")
        self.assertEqual(agent.requests[1]["payload"]["response_format"], {"type": "json_object"})

    @override_settings(RP_ORCHESTRATION_ENABLED=True)
    def test_rp_mode_auto_format_uses_rp_envelope_schema(self):
        clock = task.Clock()
        agent = FakeAgent([SimpleNamespace(code=200)])
        client = OpenAICompatibleClient(agent=agent, clock=clock)
        response = {
            "choices": [
                {
                    "message": {
                        "content": '{"version":"rp.decision.v1","visible_action":{"kind":"none"}}'
                    }
                }
            ]
        }
        with patch("llmagent.client.readBody", return_value=defer.succeed(json.dumps(response).encode("utf-8"))):
            resolved(client.complete_resolved(_fake_resolved(), "prompt"))
        response_format = agent.requests[0]["payload"]["response_format"]
        schema = response_format["json_schema"]["schema"]
        self.assertEqual(response_format["json_schema"]["name"], "llmagent_rp_decision")
        self.assertEqual(schema["properties"]["version"]["enum"], ["rp.decision.v1"])
        self.assertEqual(
            schema["properties"]["visible_action"]["properties"]["text"]["maxLength"],
            1200,
        )
        self.assertIn("base_revision", schema["properties"]["rp_patch"]["properties"])
        self.assertNotIn("intent", schema["properties"])

    def test_formatter_config_keeps_request_body_and_suffix(self):
        clock = task.Clock()
        agent = FakeAgent([SimpleNamespace(code=200)])
        client = OpenAICompatibleClient(agent=agent, clock=clock)
        config = LLMProviderConfig(
            base_url="https://api.example.test/v1",
            model="formatter-test",
            response_format="json_schema",
            request_body={"top_p": 0.8},
            prompt_suffix="/no_think",
        )
        response = {"choices": [{"message": {"content": '{"intent":"say","text":"Hi","reason":"ok"}'}}]}
        with patch("llmagent.client.readBody", return_value=defer.succeed(json.dumps(response).encode("utf-8"))):
            resolved(client.complete_with_config(config, "format this"))
        payload = agent.requests[0]["payload"]
        self.assertEqual(payload["top_p"], 0.8)
        self.assertTrue(payload["messages"][-1]["content"].endswith("/no_think"))

    def test_empty_api_key_omits_authorization_header(self):
        clock = task.Clock()
        agent = FakeAgent([SimpleNamespace(code=200)])
        client = OpenAICompatibleClient(agent=agent, clock=clock)
        config = LLMProviderConfig(
            base_url="https://api.example.test/v1",
            model="fixture-model",
            api_key="",
            response_format="none",
        )
        response = {"choices": [{"message": {"content": "ok"}}]}
        with patch(
            "llmagent.client.readBody",
            return_value=defer.succeed(json.dumps(response).encode("utf-8")),
        ):
            resolved(client.complete_with_config(config, "prompt"))

        self.assertIsNone(agent.requests[0]["headers"].getRawHeaders(b"Authorization"))


class LLMAgentDispatcherTests(EvenniaTest):
    def test_global_limit_queue_limit_and_release(self):
        clock = task.Clock()
        dispatcher = LLMAgentDispatcher(max_in_flight=2, max_queue=2, queue_timeout=8, clock=clock)
        gates = []

        def factory():
            gate = defer.Deferred()
            gates.append(gate)
            return gate

        requests = [dispatcher.submit(npc_id=index, factory=factory) for index in range(1, 5)]
        self.assertEqual(dispatcher.snapshot()["in_flight"], 2)
        self.assertEqual(dispatcher.snapshot()["queued"], 2)
        with self.assertRaises(LLMAgentQueueFullError):
            dispatcher.submit(npc_id=5, factory=factory)
        gates[0].callback("one")
        self.assertEqual(resolved(requests[0]), "one")
        self.assertEqual(dispatcher.snapshot()["in_flight"], 2)
        self.assertEqual(len(gates), 3)

    def test_same_npc_is_rejected_until_request_finishes(self):
        clock = task.Clock()
        dispatcher = LLMAgentDispatcher(max_in_flight=1, max_queue=1, clock=clock)
        gate = defer.Deferred()
        request = dispatcher.submit(npc_id=9, factory=lambda: gate)
        with self.assertRaises(LLMAgentBusyError):
            dispatcher.submit(npc_id=9, factory=lambda: defer.succeed(None))
        gate.callback("done")
        self.assertEqual(resolved(request), "done")
        self.assertFalse(dispatcher.is_npc_busy(9))

    def test_queued_request_expires_and_releases_npc(self):
        clock = task.Clock()
        dispatcher = LLMAgentDispatcher(max_in_flight=1, max_queue=1, queue_timeout=2, clock=clock)
        gate = defer.Deferred()
        dispatcher.submit(npc_id=1, factory=lambda: gate)
        timed_out = dispatcher.submit(npc_id=2, factory=lambda: defer.succeed("late"))
        failures = []
        timed_out.addErrback(failures.append)
        clock.advance(2)
        self.assertTrue(failures[0].check(LLMAgentQueueTimeoutError))
        self.assertFalse(dispatcher.is_npc_busy(2))

    def test_actor_lease_is_shared_across_parallel_groups(self):
        clock = task.Clock()
        dispatcher = LLMAgentDispatcher(
            max_in_flight=2,
            max_queue=4,
            clock=clock,
            work_class_routes={"player_interactive": "realtime", "reflection": "background"},
        )
        gate = defer.Deferred()
        first = dispatcher.submit(
            npc_id=9,
            factory=lambda: gate,
            work_class="player_interactive",
        )
        with self.assertRaises(LLMAgentBusyError):
            dispatcher.submit(
                npc_id=9,
                factory=lambda: defer.succeed(None),
                work_class="reflection",
            )
        gate.callback("done")
        self.assertEqual(resolved(first), "done")

    def test_provider_capacity_is_shared_across_pools(self):
        clock = task.Clock()
        dispatcher = LLMAgentDispatcher(
            max_in_flight=4,
            max_queue=4,
            clock=clock,
            provider_capacities={"lmstudio-main": 1, "default": 4},
            work_class_routes={"player_interactive": "realtime", "scene_commit": "scene"},
        )
        gates = []

        def factory():
            gate = defer.Deferred()
            gates.append(gate)
            return gate

        first = dispatcher.submit(
            npc_id=1,
            factory=factory,
            work_class="player_interactive",
            provider_key="lmstudio-main",
        )
        second = dispatcher.submit(
            npc_id=2,
            factory=factory,
            work_class="scene_commit",
            provider_key="lmstudio-main",
        )
        self.assertEqual(len(gates), 1)
        self.assertEqual(dispatcher.snapshot()["providers"]["lmstudio-main"]["running"], 1)
        gates[0].callback("first")
        self.assertEqual(resolved(first), "first")
        self.assertEqual(len(gates), 2)
        gates[1].callback("second")
        self.assertEqual(resolved(second), "second")

    def test_aging_allows_older_background_work_to_run_first(self):
        clock = task.Clock()
        dispatcher = LLMAgentDispatcher(
            max_in_flight=1,
            max_queue=4,
            queue_timeout=0,
            clock=clock,
            reserved_interactive=0,
            aging_step_seconds=10,
            aging_cap=25,
            work_class_routes={"npc_background": "background", "memory": "maintenance"},
            parallel_groups={
                "background": {"max_in_flight": 1, "max_queue": 4, "queue_timeout": 0},
                "maintenance": {"max_in_flight": 1, "max_queue": 4, "queue_timeout": 0},
            },
        )
        blocker = defer.Deferred()
        dispatcher.submit(npc_id=1, factory=lambda: blocker)
        order = []
        old = dispatcher.submit(
            npc_id=2,
            priority=10,
            work_class="npc_background",
            factory=lambda: order.append("old") or defer.succeed("old"),
        )
        clock.advance(150)
        newer = dispatcher.submit(
            npc_id=3,
            priority=20,
            work_class="memory",
            factory=lambda: order.append("new") or defer.succeed("new"),
        )
        blocker.callback("released")
        self.assertEqual(order, ["old", "new"])
        self.assertEqual(resolved(old), "old")
        self.assertEqual(resolved(newer), "new")


@override_settings(RP_ORCHESTRATION_ENABLED=False)
class LLMAgentToolTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        reset_dispatcher_for_tests()
        _bootstrap_test_registry()

    def test_react_is_deferred_and_speech_creates_event(self):
        npc = create_object("typeclasses.characters.NPC", key="Guide", location=self.room1, home=self.room1)
        llmagent_tools.ensure_profile(npc, persona="A cautious scout.")
        client = FakeClient(['{"intent":"sayto","target":"Char","text":"Keep quiet.","reason":"cautious"}'])
        result = resolved(llmagent_tools.react(npc=npc, actor=self.char1, text="What happened?", client=client))
        self.assertTrue(result.ok)
        self.assertTrue(ActivityEvent.objects.filter(event_type="llmnpc_say", actor=npc).exists())

    def test_busy_npc_rejects_second_request(self):
        npc = create_object("typeclasses.characters.NPC", key="Lina", location=self.room1, home=self.room1)
        llmagent_tools.ensure_profile(npc, persona="A bartender.")
        gate = defer.Deferred()
        client = FakeClient([])
        client.complete_resolved = lambda *args, **kwargs: gate
        first = llmagent_tools.react(npc=npc, actor=self.char1, text="hello", client=client)
        with self.assertRaises(LLMAgentBusyError):
            llmagent_tools.react(npc=npc, actor=self.char1, text="again", client=client)
        gate.callback('{"intent":"none","reason":"ok"}')
        self.assertTrue(resolved(first).ok)

    def test_scene_move_discards_late_result(self):
        npc = create_object("typeclasses.characters.NPC", key="Lina", location=self.room1, home=self.room1)
        llmagent_tools.ensure_profile(npc, persona="A bartender.")
        gate = defer.Deferred()
        client = FakeClient([])
        client.complete_resolved = lambda *args, **kwargs: gate
        request = llmagent_tools.react(npc=npc, actor=self.char1, text="hello", client=client)
        self.char1.move_to(self.room2, quiet=True)
        gate.callback('{"intent":"sayto","target":"Char","text":"Late reply.","reason":"ok"}')
        result = resolved(request)
        self.assertFalse(result.ok)
        self.assertFalse(ActivityEvent.objects.filter(actor=npc, body__contains="Late reply").exists())

    def test_invalid_json_uses_registry_repair(self):
        npc = create_object("typeclasses.characters.NPC", key="Lina", location=self.room1, home=self.room1)
        profile = llmagent_tools.ensure_profile(npc, persona="A bartender.")
        client = FakeClient(["not json"])
        formatter = LLMDecisionFormatter(
            client=FakeClient(['{"intent":"say","text":"Welcome.","reason":"repair"}'])
        )
        decision = resolved(
            llmagent_tools.decide(
                profile=profile,
                prompt="prompt",
                client=client,
                formatter=formatter,
            )
        )
        self.assertEqual(decision.intent, "say")
        self.assertEqual(decision.resolution_stage, "formatter")
        self.assertEqual(len(client.prompts), 1)

    def test_formatter_obeys_allowlist(self):
        npc = create_object("typeclasses.characters.NPC", key="Lina", location=self.room1, home=self.room1)
        profile = llmagent_tools.ensure_profile(npc, persona="A bartender.")
        formatter = LLMDecisionFormatter(client=FakeClient(['{"intent":"say","text":"Welcome.","reason":"ok"}']))
        decision = resolved(
            llmagent_tools.decide(profile=profile, prompt="prompt", client=FakeClient(["not json"]), formatter=formatter)
        )
        self.assertEqual(decision.intent, "say")
        self.assertEqual(decision.resolution_stage, "formatter")

    def test_opted_in_remember_and_activity_actions_still_work(self):
        npc = create_object("typeclasses.characters.NPC", key="Guide", location=self.room1, home=self.room1)
        profile = llmagent_tools.ensure_profile(npc, persona="A scout.")
        profile.allowed_intents = ["say", "sayto", "remember", "start_activity", "none"]
        profile.save(update_fields=["allowed_intents", "updated_at"])
        remembered = resolved(
            llmagent_tools.react(
                npc=npc,
                actor=self.char1,
                text="caravan?",
                client=FakeClient(['{"intent":"remember","memory":"Char asked about caravan.","reason":"useful"}']),
            )
        )
        self.assertTrue(remembered.ok)
        self.assertTrue(LLMStore.objects.filter(actor=npc, target=self.char1).exists())
        active = resolved(
            llmagent_tools.react(
                npc=npc,
                actor=self.char1,
                text="watch",
                client=FakeClient(['{"intent":"start_activity","activity_key":"watch_door","reason":"guard"}']),
            )
        )
        self.assertTrue(active.ok)
        self.assertTrue(ActiveActivity.objects.filter(actor=npc, activity_key="watch_door").exists())


class LLMAgentCommandTests(EvenniaCommandTest):
    def setUp(self):
        super().setUp()
        reset_dispatcher_for_tests()
        _bootstrap_test_registry()

    def test_setup_and_status_show_registry_purposes(self):
        self.char1.permissions.add("Builder")
        npc = create_object("typeclasses.characters.NPC", key="Guide", location=self.room1, home=self.room1)
        self.call(CmdLLMNPC(), "/setup Guide = A cautious scout.", "LLMNPC profile ready for Guide.", caller=self.char1)
        self.call(CmdLLMNPC(), "/status Guide", "NPC: Guide", caller=self.char1)
        profile = LLMAgentProfile.objects.get(npc=npc)
        self.assertEqual(profile.persona, "A cautious scout.")
        status = llmagent_tools.describe(npc)
        self.assertIn("npc.direct: model=test-model", status)
        self.assertIn("npc.event: model=test-model", status)
        self.assertNotIn("Base URL", status)
        self.assertNotIn("API key", status)

    def test_sayto_non_llmnpc_does_not_error(self):
        create_object("typeclasses.characters.NPC", key="Bystander", location=self.room1, home=self.room1)
        self.call(CmdSayTo(), "Bystander = hello", "Char says to Bystander", caller=self.char1)


class LLMAgentRPReleaseTests(EvenniaTest):
    def setUp(self):
        super().setUp()
        reset_dispatcher_for_tests()
        _bootstrap_test_registry()

    @override_settings(
        RP_ORCHESTRATION_ENABLED=False,
        LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
        LLMSTORE_CONTEXT_BLUEPRINTS={},
        LLMSTORE_RECENT_EVENT_LIMIT=0,
    )
    def test_default_profile_prompt_omits_disabled_host_intents(self):
        npc = create_object(
            "typeclasses.characters.NPC",
            key="Neutral Prompt NPC",
            location=self.room1,
            home=self.room1,
        )
        profile = llmagent_tools.ensure_profile(npc, persona="A neutral fixture.")

        prompt = llmagent_tools.build_prompt(
            profile=profile,
            npc=npc,
            actor=self.char1,
            text="hello",
        )

        self.assertEqual(profile.allowed_intents, ["say", "sayto", "none"])
        self.assertNotIn("start_activity may", prompt)
        self.assertNotIn("pin_easy may", prompt)
        self.assertNotIn("remember may", prompt)

    @override_settings(RP_ORCHESTRATION_ENABLED=True)
    def test_rp_mode_repairs_legacy_output_back_to_rp_envelope(self):
        npc = create_object("typeclasses.characters.NPC", key="Repair Mira", location=self.room1, home=self.room1)
        profile = llmagent_tools.ensure_profile(npc, persona="A careful student.")
        client = FakeClient(
            ['{"intent":"sayto","target":"Char","text":"Legacy reply.","reason":"old"}']
        )
        repair_client = FakeClient(
            ['{"version":"rp.decision.v1","visible_action":{"kind":"sayto","text":"Repaired reply."}}']
        )
        formatter = LLMDecisionFormatter(client=repair_client)
        decision = resolved(
            llmagent_tools.decide(
                profile=profile,
                prompt="prompt",
                client=client,
                formatter=formatter,
            )
        )
        self.assertEqual(decision.text, "Repaired reply.")
        self.assertEqual(decision.resolution_stage, "formatter")
        self.assertIn("rp.decision.v1", repair_client.prompts[0][1])
        self.assertNotIn("School Life", repair_client.prompts[0][1])

    @override_settings(
        RP_ORCHESTRATION_ENABLED=True,
        RP_CONTEXT_BUDGETS={"direct_reply": {"input": 1024}},
        LLMSTORE_EXTRA_CONTEXT_PROVIDERS=[],
        LLMSTORE_CONTEXT_BLUEPRINTS={},
        LLMSTORE_RECENT_EVENT_LIMIT=0,
        LLMAGENT_SYSTEM_PROMPT="系统规则" * 10,
    )
    def test_prompt_budget_reserves_system_persona_and_protocol_overhead(self):
        npc = create_object("typeclasses.characters.NPC", key="Budget Mira", location=self.room1, home=self.room1)
        profile = llmagent_tools.ensure_profile(npc, persona="谨慎克制" * 20)
        prompt = llmagent_tools.build_prompt(
            profile=profile,
            npc=npc,
            actor=self.char1,
            text="通用长上下文" * 300,
        )
        total_prompt = f"{settings.LLMAGENT_SYSTEM_PROMPT}\n\n{prompt}"
        self.assertLessEqual(estimate_tokens(total_prompt), 1024)
        self.assertIn("…", prompt)

    def test_rp_protocol_rejects_world_state_and_hard_anchor_writes(self):
        with self.assertRaises(LLMAgentProtocolError):
            parse_decision(
                '{"version":"rp.decision.v1","visible_action":{"kind":"none"},'
                '"rp_patch":{"affection":100}}'
            )
        with self.assertRaises(LLMAgentProtocolError):
            parse_decision(
                '{"version":"rp.decision.v1","visible_action":{"kind":"none"},'
                '"rp_patch":{"plan_patch":{"daily_plan":['
                '{"action_id":"idle.look","hard_anchor":true}]}}}'
            )

    @override_settings(RP_ORCHESTRATION_ENABLED=True)
    def test_cold_roleplay_state_is_not_injected_into_context(self):
        from llmagent.models import RoleplayState
        from llmagent.rp.context import RoleplayStateProvider
        from llmstore.context import ContextRequest, ContextTrace

        npc = create_object("typeclasses.characters.NPC", key="Cold Mira", location=self.room1, home=self.room1)
        state = RoleplayState.objects.create(
            npc=npc,
            activation=RoleplayState.Activation.COLD,
            scene_goal="obsolete scene goal",
            stance="obsolete stance",
        )
        blocks = RoleplayStateProvider().collect(ContextRequest(character=npc), ContextTrace())
        self.assertEqual(blocks, [])

    def test_expired_roleplay_intent_clears_all_short_lived_direction(self):
        from llmagent.models import RoleplayState
        from llmagent.rp.state import refresh_activation

        npc = create_object("typeclasses.characters.NPC", key="Expired Mira", location=self.room1, home=self.room1)
        state = RoleplayState.objects.create(
            npc=npc,
            activation=RoleplayState.Activation.HOT,
            scene_goal="obsolete scene goal",
            stance="obsolete stance",
            attention_target=self.char1,
            preferred_tags=["observe"],
            avoid_tags=["leave"],
            open_threads=["obsolete thread"],
            interrupt_triggers=["obsolete trigger"],
            scene_summary="obsolete summary",
            intent_expires_second=10,
            revision=4,
        )
        with patch("llmagent.rp.state.current_game_second", return_value=11):
            changed = refresh_activation()
        state.refresh_from_db()
        self.assertEqual(changed, 1)
        self.assertEqual(state.activation, RoleplayState.Activation.WARM)
        self.assertEqual(state.scene_goal, "")
        self.assertEqual(state.stance, "")
        self.assertIsNone(state.attention_target)
        self.assertEqual(state.preferred_tags, [])
        self.assertEqual(state.avoid_tags, [])
        self.assertEqual(state.open_threads, [])
        self.assertEqual(state.interrupt_triggers, [])
        self.assertEqual(state.scene_summary, "")
        self.assertIsNone(state.intent_expires_second)
        self.assertEqual(state.revision, 5)

    @override_settings(RP_ORCHESTRATION_ENABLED=True, RP_EVENT_ROUTER_ENABLED=False)
    def test_stale_revision_is_rejected_before_visible_speech(self):
        from llmagent.models import RoleplayState

        npc = create_object("typeclasses.characters.NPC", key="Stale Mira", location=self.room1, home=self.room1)
        llmagent_tools.ensure_profile(npc, persona="A careful student.")
        state = RoleplayState.objects.get(npc=npc)
        state.revision = 1
        state.save(update_fields=["revision", "updated_at"])
        decision = parse_decision(
            '{"version":"rp.decision.v1","visible_action":{"kind":"sayto","text":"This reply is stale."},'
            '"rp_patch":{"scene_goal":"old goal","base_revision":0}}'
        )

        result = llmagent_tools.apply_decision(
            npc=npc,
            actor=self.char1,
            decision=decision,
            expected_roleplay_revision=0,
        )

        self.assertFalse(result.ok)
        self.assertFalse(ActivityEvent.objects.filter(actor=npc, body__contains="This reply is stale").exists())

    @override_settings(RP_ORCHESTRATION_ENABLED=True, RP_EVENT_ROUTER_ENABLED=False)
    def test_followup_patch_uses_server_snapshot_when_model_omits_revision(self):
        from llmagent.models import RoleplayState

        npc = create_object("typeclasses.characters.NPC", key="Followup Mira", location=self.room1, home=self.room1)
        llmagent_tools.ensure_profile(npc, persona="A careful student.")
        state = RoleplayState.objects.get(npc=npc)
        state.revision = 1
        state.save(update_fields=["revision", "updated_at"])

        result = resolved(
            llmagent_tools.react(
                npc=npc,
                actor=self.char1,
                text="Continue our conversation.",
                client=FakeClient(
                    [
                        '{"version":"rp.decision.v1","visible_action":{"kind":"sayto","text":"Let us continue."},'
                        '"rp_patch":{"scene_goal":"continue carefully"}}'
                    ]
                ),
            )
        )

        state.refresh_from_db()
        self.assertTrue(result.ok)
        self.assertEqual(state.revision, 2)
        self.assertEqual(state.scene_goal, "continue carefully")
        self.assertTrue(ActivityEvent.objects.filter(actor=npc, body__contains="Let us continue").exists())

    @override_settings(RP_ORCHESTRATION_ENABLED=True, RP_EVENT_ROUTER_ENABLED=False)
    def test_invalid_plan_rolls_back_state_and_visible_speech(self):
        from llmagent.models import RoleplayState

        npc = create_object("typeclasses.characters.NPC", key="Atomic Mira", location=self.room1, home=self.room1)
        llmagent_tools.ensure_profile(npc, persona="A careful student.")
        decision = parse_decision(
            '{"version":"rp.decision.v1","visible_action":{"kind":"sayto","text":"I will do it."},'
            '"rp_patch":{"scene_goal":"invalid plan",'
            '"plan_patch":{"daily_plan":[{"action_id":"unknown.action"}]},"base_revision":0}}'
        )

        result = llmagent_tools.apply_decision(
            npc=npc,
            actor=self.char1,
            decision=decision,
            expected_roleplay_revision=0,
        )

        state = RoleplayState.objects.get(npc=npc)
        self.assertFalse(result.ok)
        self.assertEqual(state.revision, 0)
        self.assertEqual(state.scene_goal, "")
        self.assertFalse(ActivityEvent.objects.filter(actor=npc, body__contains="I will do it").exists())

    def test_experience_requires_scene_participant_and_promotes_once(self):
        from llmagent.rp.memory import ExperienceError, create_candidates, promote

        npc = create_object("typeclasses.characters.NPC", key="Evidence Mira", location=self.room1, home=self.room1)
        unrelated = create_object("typeclasses.characters.NPC", key="Unrelated", location=self.room1, home=self.room1)
        unrelated_event = ActivityEvent.objects.create(
            event_type="ambient",
            actor=None,
            target=unrelated,
            receiver=None,
            location=self.room1,
            game_second=8 * 60 * 60,
            body="An unrelated event.",
        )
        with self.assertRaises(ExperienceError):
            create_candidates(
                npc=npc,
                target=None,
                candidates=[{"summary": "Unrelated", "event_ids": [unrelated_event.id]}],
                source_revision=0,
            )

        relevant_event = ActivityEvent.objects.create(
            event_type="player_sayto",
            actor=self.char1,
            target=npc,
            location=self.room1,
            game_second=8 * 60 * 60,
            body="Please wait by the door.",
        )
        candidate = create_candidates(
            npc=npc,
            target=self.char1,
            candidates=[{"summary": "Char asked Mira to wait", "event_ids": [relevant_event.id]}],
            source_revision=0,
        )[0]
        promote(candidate)
        with self.assertRaises(ExperienceError):
            promote(candidate)

    @override_settings(RP_ORCHESTRATION_ENABLED=True, RP_EVENT_ROUTER_ENABLED=True)
    def test_expired_direct_wake_settles_process_waiter(self):
        from datetime import timedelta

        from django.utils import timezone
        from llmagent.models import RPWakeRequest
        from llmagent.rp.scheduler import scheduler
        from llmagent.rp.wake import tools as wake_tools

        npc = create_object("typeclasses.characters.NPC", key="Expiring NPC", location=self.room1, home=self.room1)
        request = wake_tools.enqueue(
            npc=npc,
            actor=self.char1,
            location=self.room1,
            kind=RPWakeRequest.Kind.DIRECT,
            priority=100,
            text="urgent",
        )
        waiter = defer.Deferred()
        wake_tools._waiters[request.id].append(waiter)
        RPWakeRequest.objects.filter(id=request.id).update(expires_real_at=timezone.now() - timedelta(seconds=1))

        expired = scheduler.expire_due()
        result = resolved(waiter)

        request.refresh_from_db()
        self.assertEqual(expired, 1)
        self.assertFalse(result.ok)
        self.assertEqual(request.status, RPWakeRequest.Status.EXPIRED)

    @override_settings(
        RP_ORCHESTRATION_ENABLED=True,
        RP_EVENT_ROUTER_ENABLED=True,
    )
    def test_direct_wake_logs_model_budget_formatter_and_resolution_stage(self):
        from llmagent.models import RPDecisionLog, RPWakeRequest

        npc = create_object("typeclasses.characters.NPC", key="Wake Mira", location=self.room1, home=self.room1)
        profile = llmagent_tools.ensure_profile(npc, persona="A cautious student.")
        result = resolved(
            llmagent_tools.react(
                npc=npc,
                actor=self.char1,
                text="Are you all right?",
                client=FakeClient(
                    ['{"version":"rp.decision.v1","visible_action":{"kind":"sayto","text":"I am fine."}}']
                ),
            )
        )

        self.assertTrue(result.ok)
        request = RPWakeRequest.objects.get(npc=npc)
        log = RPDecisionLog.objects.get(request=request, status="succeeded")
        self.assertEqual(log.parsed["resolution_stage"], "primary")
        self.assertEqual(log.parsed["provider_model"], "test-model")
        self.assertEqual(
            log.parsed["max_tokens"],
            log.model_metadata["max_tokens"],
        )
        self.assertEqual(log.model_metadata["version"], "llmagent.model_resolution.v1")
        self.assertEqual(log.parsed["formatter_model"], "test-model")
