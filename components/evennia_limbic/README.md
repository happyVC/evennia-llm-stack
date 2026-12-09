# evennia-limbic

`evennia-limbic` is a small, pure Python decision and affect component for
Evennia hosts. It supplies immutable decision contracts, explainable scoring,
explicit-random resolution, and tick-based affect storage without loading any
game data or depending on Django, Evennia, or a particular world.

The host supplies and validates its own feature, trait, policy, and affect
rules. The host is also responsible for persisting the random input and the
result of each resolution. Only an authoritative host command or domain
service should execute a resolved outcome; model text or this package never
writes the psychological state of the game automatically.
