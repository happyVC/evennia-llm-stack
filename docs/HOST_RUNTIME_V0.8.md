# Host-driven runtime integration

V0.8 adds opt-in primitives. The host owns observation, legal commands, time,
world transactions and publication of lore. No game project is an install dependency.

## Whole-entry context

```python
from llmstore.runtime import Entry, Binding, ContextEngine, assemble

sources = {
    "persona": [Entry("persona:npc-1", "persona", "npc-1", "A quiet traveller.",
                      "host.profile", revision="3", access=("npc-1",))],
    "scene": [Entry("scene:gate", "scene", "gate", "The gate is closed.", "host.view")],
}
engines = {
    "persona": ContextEngine("persona", (Binding(key="persona:npc-1", revision="3"),)),
    "scene": ContextEngine("scene"),
}
options = dict(engines=engines, states={"Chat": ("persona", "scene")},
               budgets={"persona": 400, "scene": 800}, capacity=8192,
               safety=1024, wrapper=1024)
result = assemble(state="Chat", actor="npc-1", sources=sources.__getitem__,
                  output_reserve=1024, **options)
```

`Entry.access=()` explicitly means public. Never represent denied or unknown
authorization as an empty tuple. Read-only `runtime_store.entries` returns actor ID
strings in access; use `actor=str(character.pk)` for those entries.
Unknown scopes and unimplemented knowledge conditions fail closed. A host's
`authorize(row)` callback may restrict, not expand, the base store permissions.

No domain borrows another domain's unused budget. Conditional engines must be
named in `extra_engines`; they are included in the total budget check. History
entries should be complete exchanges supplied newest-first to a continuous engine.
`compact_planning_choices(body)` is an optional lossless presentation codec; the
host must preserve its canonical original candidate objects for actual execution.

Freeze inputs with `freeze`; restore with `restore(snapshot, revalidate=callback)`.
The callback must check current source/body revision and the observer's permission.
Dynamic world state is projected into entries by the host, not copied into LLMStore.

## Model proposals

```python
from llmagent.host_runtime import request

# config is the host's resolved Stack model configuration.
proposal = yield request(config, state="Chat", actor="npc-1",
                         sources=sources.__getitem__, context_options=options,
                         output="text")
```

For `output="choice"`, pass `choices` and explicitly budget `operations`.
The runtime inserts the complete indexed candidate list as a mandatory operations
entry. `proposal.intent` is a detached proposal, never an executed command. Recheck
the actor, revision, resource costs and current legality through the host's ordinary
command/domain path before committing. Names such as Life/Chat/Combat are host
state identifiers, not additional game loops installed by this package.

`StrictHostClient` performs one HTTP request per attempt and no format fallback.
The host decides whether to retry, pause, or explicitly use rules. Existing Stack
clients retain their existing provider compatibility behavior.

Public narration may use the same text contract with public-only host sources.
The host must exclude private character data and mark generated prose as
non-authoritative. No game-specific DM book or scene content ships here.

## Optional cognition

Subclass `cognition.host.CognitionHost`; every abstract method is required.
`cognition.tests.FixtureHost` is a minimal neutral regression fixture demonstrating
the contract, not a production adapter or default configuration.

The adapter supplies:

- Existing authorized AgencyProfile and Plan; goal candidate keys and checks remain Agency-owned.
- Host revision and a monotonically increasing integer tick with a documented unit.
- Authorized persona/self/scene/background entries and current template intentions.
- At most eight ordered, committed, observer-visible evidence records with stable IDs,
  a unique source namespace, full `ref`, `text`, and `required=True`.
- Store permissions, memory evidence permissions and frozen background revision checks.
- A resolved model configuration and model client supporting structured JSON schema.

Use `enqueue(npc, kind="plan", source_ref="stable-host-request", cutoff_tick=10)`.
`plan` may propose up to three milestones and two registered template intentions;
it cannot make reservations. `consolidate` creates evidence-backed private memories;
`reflect` may revise an owned inferred belief or propose a new evidence-backed plan.
Only the host GoalChecker can confirm goal completion. Free-text promises remain
memory references until the host supplies a real fulfillment rule.

`COGNITION_POLICIES` optionally replaces the per-domain budget map for all three
task kinds; defaults live in `cognition.context.POLICIES`. The final message check
also counts system text, prompt suffix, output reserve and safety against
`COGNITION_CONTEXT_CAPACITY`. Output schema and provider framing need safety room.
Counter values are estimates, not exact tokenizer measurements.

Use one host-owned serial scheduler. Do not run overlapping cognition workers or
race them with direct writes to the same NPC. Saved READY results replay without
another model call; `recover()` returns interrupted tasks to retry. World event
transactions and memory queue failures must be isolated by the host.

`ActivityEvidenceSource` is available for the existing seconds-based ActivityEvent
stream. Its cutoff is explicitly `cutoff_game_second`; a host using a different
clock must convert deliberately, never substitute its own tick for game seconds.

The cognition namespace does not automatically migrate a game's existing private
memory metadata. Applications already shipping an app named `cognition` must resolve
that namespace before adding this package; never install two apps with the same label.

## Limbic and diagnostics

`limbic` accepts explicit rules and inputs, performs no I/O and has no default lore.
Persist the random draw, rule revision and resolution together before rendering;
retries reuse them. Convert the result into a qualitative expression frame for the
model. Keep numeric psychological internals in authorized diagnostics only.
The host appraises actual events into episodes and commits any item or relationship
effects through its existing rules. See the [component README](../components/evennia_limbic/README.md).

`llmagent.diagnostics.recent()` returns detached process-local snapshots. Both host
request helpers and cognition record exact submission messages including suffixes.
The host must protect access to this API because prompts may contain private memories.
A synthetic `assemble` preview is not a historical submission or a successful reply.
