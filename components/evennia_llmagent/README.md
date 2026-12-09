# Evennia LLMAgent

`evennia-llmagent` is a reusable Evennia component for server-side LLM-backed
NPC reactions. It installs the Django app `llmagent` and provides:

- `sayto <npc> = <text>` for player-facing NPC interaction.
- `llmnpc/status`, `llmnpc/setup`, and `llmnpc/react` for builders.
- A stable facade at `llmagent.tools`.
- OpenAI-compatible chat completion support for LM Studio and similar servers.
- Non-blocking Twisted HTTP requests with bounded global dispatch and per-NPC single-flight.
- Robust extraction of final JSON from reasoning tags, fenced blocks, and mixed prose.
- A required `decision.repair` purpose for one bounded structured-output repair.
- A database-backed purpose registry at `llmagent.registry`, with redacted
  revision history, per-profile overrides, explicit bootstrap, and adapter hooks.

The component depends on:

- `evennia-llmstore` for context assembly and memory writes.
- `evennia-activity` for visible speech events and delayed activities.
- `evennia-crawlerbrain` for safe `pin_easy` directives.

## Install Into An Evennia Game

From this component directory, after installing the dependencies:

```powershell
python -m pip install -e .
```

In the target game's `server/conf/settings.py`:

```python
INSTALLED_APPS += ["llmagent"]

LLMAGENT_CREDENTIALS = {"lmstudio.local": "lm-studio"}  # keep in secret settings
LLMAGENT_PROVIDER_ADAPTERS = {}
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = "world.game_llm_registry.GameRegistryDefaults"
LLMAGENT_MAX_IN_FLIGHT = 4
LLMAGENT_MAX_QUEUE = 12
LLMAGENT_QUEUE_TIMEOUT = 8
LLMAGENT_NPC_ROLE_LABEL = "LLMNPC"
LLMAGENT_NPC_CONTROL_LABEL = "NPC"
```

Registry migrations do not activate routes. The host defaults provider must
declare an enabled `Route` and `PurposePolicy` for every used purpose. Run
`llmregistry/bootstrap` to inspect the plan and `llmregistry/bootstrap/apply`
only after checking the credential aliases and proposed payloads. Missing or
disabled routes/policies fail closed.

For hosted OpenAI-compatible APIs, declare another `EndpointDefinition` and
`PresetDefinition` in the host defaults provider, then switch a purpose with
`llmregistry/set`. Credentials remain local aliases in `LLMAGENT_CREDENTIALS`.

Each preset owns its `response_format`: `auto` tries strict `json_schema`, then
OpenAI's older `json_object`, then no forced response format if the provider
rejects both. Use `json_object` for providers that only support OpenAI JSON
mode, or `none` for providers without `response_format` support.

Thinking switches and provider request options belong to presets. Repair uses
the normal `decision.repair` route and policy; reasoning fields are never
treated as final executable content.

## Concurrent Local Requests

`sayto` and `llmnpc/react` now submit non-blocking requests. The command returns
immediately while the NPC is thinking; the completed action is applied only if
the NPC and caller are still in the room where the request began.

The dispatcher keeps at most `LLMAGENT_MAX_IN_FLIGHT` provider requests active
and at most `LLMAGENT_MAX_QUEUE` waiting requests. One NPC may own only one
unfinished request; a second request to that NPC is rejected immediately. Queue
wait, request execution, response-format fallbacks, and structured-output repair
share the configured deadlines. Timeouts do not retry against a saturated local
provider.

For an LM Studio model loaded with four parallel predictions, begin with the
defaults above. Lower `LLMAGENT_MAX_IN_FLIGHT` if the same local provider also
serves other applications. `llmnpc/status <npc>` reports current dispatcher
occupancy as well as the NPC's busy state.

## Opt-in v0.4.1 RP Orchestration

v0.4.1 adds a durable event-driven RP layer for games that cannot keep one
model-backed agent resident per NPC. Crawlerbrain continues routine game-time
actions; high-value player/activity events create persistent wake requests.
The LLM may update short-lived roleplay direction, ordinary plan entries,
bounded commitments, and evidence-backed experience candidates. It cannot
directly write relations, world facts, inventory, or hard plan anchors.

The aggregate installer wires the providers, activity subscriber, and RP
heartbeat but leaves behavior disabled by default. Enable it only after the
host game has configured its ActionSpec catalog and world hooks:

```python
RP_ORCHESTRATION_ENABLED = True
RP_EVENT_ROUTER_ENABLED = True
RP_HEARTBEAT_INTERVAL = 2
RP_SCHEDULER_MAX_STARTS_PER_PUMP = 2
```

Builder diagnostics are `llmnpc/rpstate`, `/wakes`, `/decision`,
`/commitments`, `/experiences`, `/promote`, and `/queue`. Run `evennia migrate`
to apply `llmagent.0002` through `0006`.

## Historical Local Memory Generation (v0.4.2)

The optional `llmagent.memory` service persists requests immediately and lets
the low-priority heartbeat contact the shared provider only while the normal RP
dispatcher is empty. It is disabled by default in the aggregate installer.

```python
from llmagent.memory.tools import tools as memory_tools

memory_tools.request_generation(
    npc=npc,
    source="game.sleep",
    source_ref=f"activity:{activity.id}",
    evidence_until_event_id=event.id,
    commit_policy="confirmed",
)
memory_tools.confirm_generation(source="game.sleep", source_ref=f"activity:{activity.id}")
```

Enable it in a host game with `LLMAGENT_MEMORY_ENABLED = True`. Use
`LLMAGENT_MEMORY_WRITE_MODE = "review"` for shadow review or `"auto"` for
all-or-nothing high-confidence commits. Builder review commands are
`llmmemory/status`, `/list`, `/show`, `/commit`, `/reject`, and `/retry`.
Generated entries are `LLM_ONLY` memory events/summaries and require verified
ActivityEvent evidence. Generic transport events are excluded by default;
host-specific routine events must be declared explicitly with
`LLMAGENT_MEMORY_EXCLUDED_EVENT_TYPES`. Run `evennia migrate` to apply
`llmagent.0007`.

This implementation remains in the source tree for historical data inspection.
The v0.7.0 aggregate installer no longer wires its heartbeat or command, and it
is never used as an automatic fallback when Hindsight is unavailable.

## Persistent Conversations (v0.4.3)

`llmagent.conversation` provides opt-in, durable, bounded two-party
conversations. It persists sessions, reserved participants, applied turns, and
idempotent requests; row locks, revisions, unique active membership, and
unique turn indexes make retries and restart recovery safe.

Player commands are `talk`, `talk/accept`, `talk/reject`, `talk/status`, and
`talk/leave`. During an active session, `sayto` applies a formal player turn;
outside a session it preserves the original one-shot behavior. Host games
extend `DefaultConversationPolicy` for world-specific eligibility and
interrupt rules. The feature and autonomous CrawlerBrain entry are disabled by
default. Run `evennia migrate` to apply `llmagent.0008_conversation`.

The strict invitation, response, and turn protocols cannot run arbitrary
commands or directly mutate relations, world state, or long-term memory.

## RP Authority (v0.4.3)

`llmagent.rp_authority` provides durable Beat collection, strict actor
proposals, host-owned state adapters and action resolvers, deterministic D20
checks, atomic fact commits, and a read-only narrative renderer. Pending
provider requests block early Beat locking and remain auditable as completed,
fallback, timed out, or stale.

Host-owned activities may use
`start_accepted(..., authority_mode="full_beat",
lifecycle_policy="host_managed")`; the host must then close the session through
the conversation facade. Game-specific state and policy remain outside this
package.

## Scene Authority (v0.6.0)

`llmagent.scene` provides durable multi-participant scenes without a shared
omniscient text history. A host `ScenePolicy` resolves composite speech/action
inputs into canonical facts. A host `PerceptionPolicy` then projects one
`rp.observation.v1` view per observer; render requests are grouped only when
their view hashes match.

The model never decides visibility, identity, or authoritative outcomes.
Dynamic membership increments the Scene revision, stales requests frozen on
the old membership, and allows a new actor to submit only from the next Beat.
Failed or leaking render output falls back to deterministic text made from the
same restricted view.

Builder diagnostics are `rpscene/status`, `/members`, `/facts`, `/views`, and
`/receipt`. `rpscene/replay` returns only the caller's undelivered receipts.
Enable the heartbeat only after registering host Scene and Perception policies.
Run `evennia migrate` to apply `llmagent.0014_scene_authority`.

## Hindsight Edge Memory (v0.7.0)

`llmagent.edge_memory` keeps Hindsight outside the Evennia process behind the
`MemoryBackend` protocol. Local models persist only control state:

- `MemoryEpoch` and private `MemorySpace` addresses;
- durable `MemoryRetainOperation` outbox rows with stable operation UUIDs;
- Receipt/Activity evidence claims for hard deduplication;
- bounded `MemoryRecallTrace` rows with injected-hit provenance.

Retain accepts only the NPC's own Observation Receipts or explicitly authorized
ActivityEvents and never traverses canonical Scene facts. Recall is prefetched
by the Edge heartbeat, not by synchronous context assembly. A current-Epoch
successful result may enter Agency as untrusted evidence, but cannot override a
GoalChecker, visible world state, target availability, or the ActionSpec
whitelist.

```python
LLMAGENT_EDGE_MEMORY_ENABLED = True
LLMAGENT_MEMORY_GAME_UID = "my-stable-game-id"
LLMAGENT_MEMORY_BACKEND = "hindsight"
LLMAGENT_MEMORY_EPOCH_GUARD_PATH = (
    f"{GAME_DIR}/server/.llm_memory_epoch_guard.json"
)
LLMAGENT_HINDSIGHT_BASE_URL = "http://127.0.0.1:8888"
LLMAGENT_HINDSIGHT_RECALL_TIMEOUT = 2
LLMAGENT_HINDSIGHT_RECALL_MAX_TOKENS = 800
LLMAGENT_HINDSIGHT_RECALL_TOP_K = 6
LLMAGENT_HINDSIGHT_RECALL_TYPES = (
    "world",
    "experience",
    "observation",
)
LLMAGENT_HINDSIGHT_REFLECT_ENABLED = False
```

The database-external Epoch Guard detects database-only rollback. A mismatch
fails Recall and Retain closed until the host performs a controlled rotate or
branch. Explicit `core_only` and `selected` transfers create new documents with
`derived_from_epoch`, `derived_from_memory_id`, and `transfer_reason`; ordinary
experience is never inherited automatically.

Builder diagnostics are `llmmemory/status`, `/health`, `/epoch`, `/guard`,
`/spaces`, `/operations`, `/recalls`, `/trace`, `/retain`, `/inherit`,
`/rotate`, and `/branch`. Run `evennia migrate` to apply
`llmagent.0015_edge_memory`, `llmagent.0016_llmpurposepolicy`, and
`llmagent.0017_remove_legacy_profile_provider_fields`. Deployment and recovery details are in
`../../docs/HINDSIGHT_V0.7_OPERATIONS.zh-CN.md`.

Commitment outcome side effects are host-owned. Set
`LLMAGENT_COMMITMENT_OUTCOME_HOOK` to a dotted callback accepting
`commitment` and `fulfilled` keyword arguments. With no hook configured,
LLMAgent records the factual outcome but never imports a fixed `world.*`
relation or reward module.

### v0.4 API change

`OpenAICompatibleClient.complete`, `LLMDecisionFormatter.format`,
`LLMAgentTools.decide`, and `LLMAgentTools.react` now return Twisted
`Deferred` values. Command handlers already consume them asynchronously. Custom
server code must attach callbacks or `yield` the returned Deferred instead of
using the old synchronous return value.

In the target game's character cmdset:

```python
from llmagent.commands import LLMAgentCmdSet

self.add(LLMAgentCmdSet)
```

Run migrations from the target game directory:

```powershell
evennia migrate
```

## Builder Model and Purpose Configuration

```text
llmregistry/list
llmregistry/set npc.direct = game.dialogue.long
llmregistry/preset game.dialogue.long = model=<model>; max_tokens=30000; temperature=0.35
llmregistry/profile Guide = npc.direct:game.dialogue.long
llmpolicy/show npc.direct
llmpolicy/set npc.direct = temperature=0.35; max_tokens=30000; parallel_group=realtime; priority=90; total_deadline_seconds=300
```

PurposePolicy is the final temperature/max-token layer. A non-null policy value
overrides preset, route, and profile-route parameters exactly. Setting one of
those two fields to `none` makes the selected preset authoritative. No caller
adds a hidden temperature or token cap.

## One-Command Stack Install

For the full stack, prefer the installer in
`../evennia_llm_stack/install_llm_stack.py`; it installs this package with its
local dependencies and wires settings plus `LLMStackCmdSet`.

### Shared generation capacity

Share one llmagent.generation_queue.GenerationQueue(limit=1) per reactor and capacity pool. Submit a callable returning the transport Deferred via queue.submit(start, owner=key). resize(limit) applies FIFO admission immediately. active returns owners and start times. Cancelling queued work removes it. Cancelling a waiter for an active request keeps capacity occupied until transport completion. The host owns validation, retries and persistence.
