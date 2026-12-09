# evennia-agency

`evennia-agency` is the long-horizon Agency component of Evennia LLM Stack.
It persists NPC motives, one current goal, bounded model decisions, and
authoritative action outcomes across scheduler ticks and server restarts.

The host game supplies goal candidates, deterministic goal checkers, and
registered CrawlerBrain `ActionSpec` capabilities. The model chooses one
candidate action at a time; it never executes arbitrary commands or declares
world-state success.
