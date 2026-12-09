# Release Notes

## 0.1.0 - 2026-07-02

Initial standalone component package promoted from
`tools/evennia_player_agent/crawlerbrain_backup`.

Included:

- `crawlerbrain` Django app source and migrations.
- Built-in ActionSpec registry and easyNPC utility scoring.
- Builder command set and facade API through `crawlerbrain.tools`.
- MiniMUD-derived action examples for `activity` and world-demo integration.
- Optional `evennia-player-agent` overlay for Telnet command prompting.
- Packaging metadata, install docs, manifest, and publishing instructions.

Compatibility notes:

- The base package installs only `crawlerbrain`.
- Extra action modules that import `activity` or MiniMUD world demos require
  the target game to provide those modules.
- The package keeps the existing backup payload behavior; this release only
  changes the reusable packaging shape.
