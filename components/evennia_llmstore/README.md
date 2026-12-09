# Evennia LLMstore

`evennia-llmstore` is a reusable Evennia component for LLM-facing context,
world lore, and character memory. It installs a Django app named `llmstore` and
provides a player command set for `context`, `remember`, and `lore/...`.

The component is independent from `evennia-player-agent`. The player agent can
optionally use the command surface through Telnet, but this package does not
import the agent and the agent does not write directly to the Evennia database.

## Install Into An Evennia Game

From this component directory:

```powershell
python -m pip install -e .
```

In the target game's `server/conf/settings.py`:

```python
INSTALLED_APPS += ["llmstore"]
```

In the target game's character cmdset:

```python
from llmstore.commands import LLMStoreCmdSet


class CharacterCmdSet(default_cmds.CharacterCmdSet):
    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(LLMStoreCmdSet)
```

Run migrations from the target game directory:

```powershell
evennia migrate
```

Validate in a compatible Evennia game:

```powershell
evennia test --settings settings.py llmstore
```

## In-Game Facade

Other game systems should call the facade instead of importing command classes:

```python
from llmstore.tools import tools as llmstore_tools

context = llmstore_tools.assemble_context(
    character=character,
    target=npc,
    purpose="npc.direct",
    mode="npc_reaction",
)
lore_entries = llmstore_tools.search_lore("Harbor Beacon")
memory = llmstore_tools.remember(caller=character, body="I promised to return.")
report = llmstore_tools.import_pack("world/llmstore_pack.json", caller=builder)
```

Builder-only lore editing also goes through `llmstore_tools`.

Relation context is host-owned and disabled by default. To expose it, set a
dotted formatter path such as
`LLMSTORE_RELATION_FORMATTER = "world.context.format_relations"`. The callable
receives keyword arguments `character`, `target`, and `request`, and returns a
string or JSON-serializable value. Missing or failing formatters emit no block;
the Stack never imports a host `world.*` module implicitly.

Version 0.3 adds the internal `apply_generated_memory()` facade used by
`llmagent.memory`. It accepts only evidence-backed `memory_event` writes,
enforces participant/target/location provenance, stores them as `LLM_ONLY`,
and deduplicates active content hashes transactionally. Generated summaries are
rebuilt from raw event memories; superseded summaries remain archived in place
but are excluded from context selection.

## Player Commands

- `context [target]`
- `context/why [target]`
- `remember <text>`
- `remember/about <target> = <text>`
- `lore/search <query>`
- `lore/show <id>`
- `lore/create <title> = <body>`
- `lore/keys <id> = key1, key2`
- `lore/scope <id> = global|room|character|faction`
- `lore/enable <id>`
- `lore/disable <id>`
- `lore/import <path>`

Builder-only Context Blueprint commands:

- `llmcontext/list`
- `llmcontext/show <purpose>`
- `llmcontext/bootstrap[/apply]`
- `llmcontext/provider <purpose> = <provider>:on|off; order=<n>; tokens=<n>; options=<json>`
- `llmcontext/budget <purpose> = <tokens>`
- `llmcontext/system <purpose> = <text>`
- `llmcontext/prefix <purpose> = <text>`
- `llmcontext/history [purpose]`
- `llmcontext/rollback <change-id>`

Games declare defaults in `LLMSTORE_CONTEXT_BLUEPRINTS`. Applied database rows
become the runtime authority and retain an append-only change history. A
Blueprint selects provider order, per-provider token limits, total context
budget, optional System Prompt, and optional Prompt Prefix. Server-side action
validation and state authority remain outside the Blueprint.

`CharacterStateProvider` is allowlist-only. It does not invent game-specific
state defaults. Declare scalar or nested fields in the provider options, for
example:

```text
llmcontext/provider npc.direct = character_state:on; order=30; tokens=400; options={"include_name":false,"fields":[{"name":"needs","path":"energy","label":"energy"}]}
```

The same field list may be supplied as the settings fallback
`LLMSTORE_CHARACTER_STATE_FIELDS`. A field object accepts `name`, optional
`path`, optional `label`, and optional `default`. Missing values without an
explicit default are omitted.

## LLMStore Pack v1

`lore/import` accepts a JSON file with `schema = "llmstore.pack.v1"`.
Entries use the same prompt-and-tags shape for lore and memory:

```json
{
  "schema": "llmstore.pack.v1",
  "module": "example_world",
  "language": "zh-CN",
  "entries": [
    {
      "id": "example.location.service_desk.hours",
      "type": "location_lore",
      "title": "Service desk hours",
      "prompt": "The service desk closes at 18:00.",
      "tags": {
        "triggers": ["service desk", "closed"],
        "secondary": ["night"],
        "scope": "area"
      }
    }
  ]
}
```

The importer stores the stable entry id in `metadata.source_id`, so importing the
same pack again updates existing entries instead of creating duplicates.

## One-Command Stack Install

For the full reusable LLM stack, use
`../evennia_llm_stack/install_llm_stack.py`. It installs `llmstore`,
`activity`, `crawlerbrain`, `llmagent`, and the aggregate `LLMStackCmdSet`.
