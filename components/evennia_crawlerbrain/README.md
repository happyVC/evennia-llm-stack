# Evennia CrawlerBrain

`evennia-crawlerbrain` is a reusable Evennia component for low-cost easyNPC
automation. It installs a Django app named `crawlerbrain` and provides utility
scoring, needs, ActionSpec registration, pinned directives, safe command
execution, and builder-facing inspection commands.

The component was promoted from `tools/evennia_player_agent/crawlerbrain_backup`.
The backup remains a MiniMUD overlay restore artifact; this directory is the
standalone package shape for reuse and publishing.

CrawlerBrain does not require `evennia-player-agent`. The optional agent overlay
only teaches the external player agent how to issue the normal `crawler/...`
commands over Telnet.

## Install Into An Evennia Game

From this component directory:

```powershell
python -m pip install -e .
```

In the target game's `server/conf/settings.py`:

```python
INSTALLED_APPS += ["crawlerbrain"]

CRAWLERBRAIN_ACTION_MODULES = [
    "crawlerbrain.actions.builtin",
]

CRAWLERBRAIN_HEARTBEAT_ENABLED = False
CRAWLERBRAIN_HEARTBEAT_INTERVAL = 60
CRAWLERBRAIN_HEARTBEAT_LIMIT = 20
CRAWLERBRAIN_NPC_TYPECLASS = BASE_CHARACTER_TYPECLASS

# Optional host-specific capability and simulation controls.
CRAWLERBRAIN_DISABLED_NEEDS = ()
CRAWLERBRAIN_DISABLED_ACTION_IDS = ()
CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR = None
CRAWLERBRAIN_STATE_DRIFT_OVERRIDES = {}
CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS = ()

# Optional typed executors for host integrations.
CRAWLERBRAIN_EXECUTION_HANDLERS = {
    "conversation": "llmagent.conversation.crawler.ConversationExecutionHandler",
}
```

When `CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR` is `None`, the original
per-minute drift remains active for backward compatibility. A mapping switches
the component to game-hour rates. Status overrides can replace selected rates,
and event-only needs ignore positive action effects unless the host explicitly
calls `apply_effects(..., source="event")`.

Version `0.2.1` adds `crawlerbrain.execution.ExecutionHandler`. Action steps
whose `kind` is neither the built-in command/activity path nor empty are sent
only to an explicitly registered handler. Unknown kinds fail closed; they are
never converted into arbitrary Evennia commands.

In the target game's character cmdset:

```python
from crawlerbrain.commands import CrawlerBrainCmdSet


class CharacterCmdSet(default_cmds.CharacterCmdSet):
    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CrawlerBrainCmdSet)
```

Run migrations from the target game directory:

```powershell
evennia migrate
```

Validate in a compatible Evennia game:

```powershell
evennia test --settings settings.py crawlerbrain
```

## Action Modules

The built-in package action module is:

```python
"crawlerbrain.actions.builtin"
```

`examples/activity_crawler_actions.py` and
`examples/world_llm_mmorpg_actions.py` are MiniMUD integration examples copied
from the backup. They are useful templates, but they expect the target game to
provide the matching `activity` and world-demo modules.

## In-Game Facade

Other game systems should call the facade instead of importing command classes:

```python
from crawlerbrain.tools import tools as crawler_tools

crawler_tools.ensure_profile(npc, behavior="wanderer")
crawler_tools.tick(npc=None, limit=20)
crawler_tools.set_need(npc, "hunger", 95)
crawler_tools.set_action_weight(npc, "needs.sleep", 2.0)
crawler_tools.apply_patch(npc, {"action_weight_patch": {"needs.sleep": 2.5}})
crawler_tools.set_goal(npc, "train_skill", priority=50, metadata={"skill": "unarmed"})
crawler_tools.pin_directive(npc, {"kind": "command", "command": "north"}, source="llm")
crawler_tools.scores_text(npc)
crawler_tools.plan_text(npc)
crawler_tools.describe(npc)
```

LLM-facing edits should go through `crawler_tools.apply_patch`,
`crawler_tools.apply_patch_json`, or `crawlerbrain.llm_editor.apply_llm_patch`.
Those paths accept action ids, weights, and daily plans; they reject unknown
actions and do not accept raw Evennia commands.

## Builder Commands

- `crawler/setup`
- `crawler/status <npc>`
- `crawler/actions [tag]`
- `crawler/needs <npc>`
- `crawler/setneed <npc> <need> = <value>`
- `crawler/weight <npc> <action_id> = <value>`
- `crawler/patch <npc> = <json>`
- `crawler/plan <npc>`
- `crawler/scores <npc>`
- `crawler/tick [npc]`
- `crawler/pin <npc> = <command>`
- `crawler/clear <npc> = cooldowns|running|directive|plan`

See `examples/command_examples.md` for a compact operator walkthrough.

## One-Command Stack Install

For the full reusable LLM stack, use
`../evennia_llm_stack/install_llm_stack.py`. It installs `crawlerbrain` with
`llmstore`, `activity`, `llmagent`, and the aggregate `LLMStackCmdSet`.
