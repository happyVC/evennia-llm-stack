# Evennia LLM Stack Installer

This package provides a one-command installer and one aggregate cmdset for a
reusable Evennia LLM stack extracted from a multi-NPC field-test project.

中文完整说明书见 `README.zh.md`，其中包含模块项目说明和以上下文引擎为重点的操作方法。

The stack installs these local editable components:

- `evennia-activity`
- `evennia-llmstore`
- `evennia-crawlerbrain`
- `evennia-llmagent`
- `evennia-agency`
- `evennia-cognition`
- `evennia-limbic`
- `evennia-llm-stack`

Version `0.7.0` adds Hindsight Edge Memory without embedding Hindsight in the
Evennia environment. Receipt/Activity evidence enters a durable Retain outbox;
bounded Recall is prefetched asynchronously and may enter Agency only from the
current private MemorySpace. MemoryEpoch, a database-external rollback guard,
and explicit `fresh`, `core_only`, or `selected` inheritance isolate resets and
branches. Generic installs keep `LLMAGENT_EDGE_MEMORY_ENABLED=False`.

Version `0.6.0` adds Scene Authority: composite speech/action inputs are
resolved into canonical facts, projected by host-owned perception policy, and
rendered once per distinct observation view. Durable per-observer receipts,
dynamic membership revision gates, caller-only replay, and deterministic
leak-safe fallback support asymmetric scenes without giving one model a shared
omniscient history. Generic installs keep
`LLMAGENT_SCENE_AUTHORITY_ENABLED=False`.

Version `0.5.0` added persistent LLM-centered NPC Agency. A host game registers
Motive-compatible GoalCandidates, read-only tri-state GoalCheckers, Agency-tagged
ActionSpecs, and typed execution handlers. The model chooses one bounded attempt
per asynchronous review and may keep, complete, replace, or abandon the current
Goal; only a deterministic host Checker can prove completion. Generic installs
keep `AGENCY_ENABLED=False`.

Version `0.4.4` adds a database-backed, purpose-oriented LLM model registry.
Routes are activated only by an explicit bootstrap plan/apply cycle, and
credentials remain local aliases rather than database values.

Version `0.4.3` added persistent, bounded two-party conversations, a
server-authoritative RP Beat pipeline, and a typed CrawlerBrain execution
extension on top of the durable memory generation from v0.4.2. The installer
wires all heartbeats but keeps RP orchestration, memory generation, player
conversations, and autonomous conversations disabled for backward
compatibility. See the LLMAgent component README and
`docs/CONVERSATION_ARCHITECTURE.zh-CN.md` before enabling them.

The target Evennia game receives:

- `INSTALLED_APPS` entries for `llmstore`, `activity`, `crawlerbrain`,
  `llmagent`, and `agency`.
- `GLOBAL_SCRIPTS` entries for activity, crawlerbrain, durable RP wake,
  Edge Memory, persistent conversation, Agency, and Scene Authority heartbeats.
- Registry credentials, provider adapters, and a required host-owned
  `RegistryDefaultsProvider` hook.
- Database-backed Endpoint, Preset, Route, and PurposePolicy configuration;
  malformed output is repaired through the ordinary `decision.repair` route.
- `LLMStackCmdSet` added to `CharacterCmdSet`.

## V0.4.1 Optional RP Orchestration

Set both `RP_ORCHESTRATION_ENABLED=True` and `RP_EVENT_ROUTER_ENABLED=True` in
the target game to enable durable event wakes. The LLM remains a high-value RP
layer: ordinary NPC life stays in crawlerbrain, direct player requests have
priority, and a restart requeues unfinished wake rows. The RP envelope may
edit bounded ordinary ActionSpec plan entries, but never relations, world
facts, or hard anchors.

## V0.4.2 Durable Memory Generation

`llmagent.memory` persists a request without waiting for the model, then uses
the shared provider only when the normal RP dispatcher is empty. Results cite
real `ActivityEvent` rows; high-confidence safe facts can commit atomically,
while uncertain batches remain available for Builder review. Generic installs
default to `LLMAGENT_MEMORY_ENABLED=False` and write mode `review`.

## V0.4.3 Persistent Conversations

The installer registers the conversation context provider, deterministic event
bridge, typed CrawlerBrain handler, and persistent scheduler. Generic installs
default both `LLMAGENT_CONVERSATION_ENABLED` and
`LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED` to `False`. A host game supplies a
`ConversationPolicy` before enabling the feature.

## V0.5.0 Persistent NPC Agency

The installer wires the Agency app, heartbeat, Activity interruption bridge,
model purpose, and aggregate command. A game opts in only after registering its
own goal and action modules:

```python
AGENCY_ENABLED = True
AGENCY_GOAL_MODULES = ("world.agency_goals",)
AGENCY_GOAL_CHECKER_MODULES = ("world.agency_goals",)
AGENCY_MODEL = "your-model-id"
AGENCY_MAX_TOKENS = 8192
```

See `../../docs/UPDATE_V0.5.0.zh-CN.md` for the Goal/Checker/Action interfaces,
fresh-database procedure, real LM Studio evidence, and known boundaries.

## V0.6.0 Scene Authority

The installer wires the Scene models, heartbeat, aggregate commands, Agency
outcome subscriber, and neutral policy registries. A host game opts in only
after registering its own rules:

```python
LLMAGENT_SCENE_AUTHORITY_ENABLED = True
LLMAGENT_SCENE_POLICIES = {
    "example": "world.scene_policy.ExampleScenePolicy",
}
LLMAGENT_PERCEPTION_POLICIES = {
    "example": "world.scene_policy.ExamplePerceptionPolicy",
}
LLMAGENT_SCENE_MODEL = "your-model-id"
LLMAGENT_SCENE_PROPOSAL_MAX_TOKENS = 8192
LLMAGENT_SCENE_RENDER_MAX_TOKENS = 8192
```

See `../../docs/UPDATE_V0.6.0.zh-CN.md` for policy interfaces, fact/view/receipt
boundaries, dynamic join semantics, and real LM Studio/Telnet evidence.

## V0.7.0 Hindsight Edge Memory

The installer wires the Edge Memory heartbeat and Builder command but keeps the
feature disabled until the host provides a stable game identity and Sidecar:

```python
LLMAGENT_EDGE_MEMORY_ENABLED = True
LLMAGENT_MEMORY_GAME_UID = "my-stable-game-id"
LLMAGENT_MEMORY_BACKEND = "hindsight"
LLMAGENT_MEMORY_EPOCH_GUARD_PATH = (
    f"{GAME_DIR}/server/.llm_memory_epoch_guard.json"
)
LLMAGENT_HINDSIGHT_BASE_URL = "http://127.0.0.1:8888"
LLMAGENT_MEMORY_CROSS_EPOCH_RECALL = False
LLMAGENT_HINDSIGHT_RECALL_TYPES = (
    "world",
    "experience",
    "observation",
)
LLMAGENT_HINDSIGHT_REFLECT_ENABLED = False
```

The repository pins Hindsight `0.8.6` in
`../../deploy/hindsight/compose.yml`. See
`../../docs/UPDATE_V0.7.0.zh-CN.md` for implementation and acceptance evidence,
and `../../docs/HINDSIGHT_V0.7_OPERATIONS.zh-CN.md` for deployment, backup,
reset, rollback, and no-memory degradation procedures.

## One-Command Use

From any PowerShell prompt with the target game's Python environment active:

```powershell
python install_llm_stack.py --game-dir "D:\games\mygame" --crawler-action-module world.my_crawler_actions --migrate --check
```

For a fresh generic game, omit the project-specific action module:

```powershell
python install_llm_stack.py --game-dir "D:\games\mygame" --migrate --check
```

The installer is idempotent for its own marked blocks. Re-running it replaces
the marked settings block and cmdset import/add block.

## OpenAI-Compatible Providers

The installed `llmagent` component talks to `/chat/completions`. Hosts declare
endpoints, presets, purpose routes, and purpose policies in a
`RegistryDefaultsProvider`; credentials remain local settings aliases.

```python
LLMAGENT_CREDENTIALS = {"cloud.openai": "sk-..."}
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = "world.game_llm_registry.GameRegistryDefaults"
```

Builders tune routes and execution policy at runtime:

```text
llmregistry/set npc.direct = cloud.dialogue
llmregistry/profile Guide = npc.direct:cloud.dialogue
llmpolicy/set npc.direct = temperature=0.35; max_tokens=30000; parallel_group=realtime; priority=90; total_deadline_seconds=300
```

Malformed final content uses the required `decision.repair` route. Missing
routes or policies fail closed.

## Manual CmdSet

If you install packages another way, the only cmdset import you need in a game
is:

```python
from evennia_llm_stack.cmdsets import LLMStackCmdSet
```

Then inside `CharacterCmdSet.at_cmdset_creation`:

```python
self.add(LLMStackCmdSet)
```
