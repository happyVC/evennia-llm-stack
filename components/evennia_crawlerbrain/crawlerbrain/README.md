# CrawlerBrain

CrawlerBrain is a small, portable easyNPC component. It handles simple NPC goals
without calling an LLM: pinned directives, utility goal selection, tiny action
planning, and safe command execution.

Host games may wire it to their own action modules; the package is intentionally standalone.
Other Evennia games can copy `crawlerbrain/`, add it to `INSTALLED_APPS`, and
mount `CrawlerBrainCmdSet` or call `crawlerbrain.tools.tools` from their own
commands.

## Builder demo

```text
crawler/setup
crawler/status Crawler Demo NPC
crawler/pin Crawler Demo NPC = look
crawler/tick Crawler Demo NPC
```

The v1 safe action set is intentionally tiny: movement by local exit command,
`look`, `say <fixed text>`, `train 1`, and `wait` as a no-op.
