# Activity

`activity` is a reusable Evennia component for live world time,
long-running activities, completion events, and a small player command surface.

The world clock advances only while the Evennia server is running. On server
start, the heartbeat resets its real-time marker and continues from the saved
game time instead of catching up for downtime.

## Facade

Other modules should use `activity.tools` instead of importing commands or
writing models directly.

```python
from activity.tools import tools as activity_tools

activity_tools.start_activity(actor=character, activity_key="study")
activity_tools.complete_due()
events = activity_tools.unread_events_for(character)
```

Game-specific completion behavior belongs in an `ActivityResolver` subclass
selected with `ACTIVITY_RESOLVER_CLASS`. `ACTIVITY_RELATION_HOOK` may name an
optional callback for completed chats; it receives `actor`, `target`, and
`activity` keyword arguments. Core Activity never imports a fixed `world.*`
relation module.

## Commands

- `clock`: show current activity clock time.
- `activity`: show running activities and unread events.
- `activity/list`: list available activities.
- `activity/start <key> [target] [= note]`: start a long-running activity.
- `activity/stop [id]`: cancel a running activity.
- `activity/events`: show and mark unread activity events as seen.

## Install

1. Copy the `activity` package into the game directory.
2. Add `INSTALLED_APPS += ["activity"]`.
3. Add `ActivityCmdSet` to the Character cmdset.
4. Add the `activity_heartbeat` entry to `GLOBAL_SCRIPTS`.
