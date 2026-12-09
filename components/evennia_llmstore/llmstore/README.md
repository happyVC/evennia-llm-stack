# LLMstore Tools

`llmstore.tools` is the stable in-game facade for context, lore, and memory
features. Other Evennia game modules should import this layer instead of importing
command classes.

```python
from llmstore.tools import tools as llmstore_tools

context = llmstore_tools.assemble_context(character=character, target=npc)
lore_entries = llmstore_tools.search_lore("Archive Room")
memory = llmstore_tools.remember(caller=character, body="I promised to return the notes.")
```

Builder-only lore edits go through the same facade:

```python
entry = llmstore_tools.create_lore(
    title="Example Archive Room",
    body="The Archive Room holds public records and closes after the evening bell.",
    keys=["Archive", "Reading Room"],
    caller=builder_character,
)
```

The external `evennia_player_agent` package has its own `llmstore_tools` module
for Telnet command builders. That layer intentionally sends normal player
commands instead of importing Evennia ORM state directly.
