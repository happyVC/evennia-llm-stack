# Evennia Activity

`evennia-activity` is a reusable Evennia component for live world time,
long-running activities, completion events, and player-facing activity commands.
It installs the Django app `activity`.

This package is the support layer used by the LLM stack. `llmagent` uses it to
record visible NPC speech events and to start delayed NPC activities.

## Install Into An Evennia Game

From this component directory:

```powershell
python -m pip install -e .
```

In the target game's `server/conf/settings.py`:

```python
INSTALLED_APPS += ["activity"]

ACTIVITY_HEARTBEAT_INTERVAL = 30
ACTIVITY_DEFAULT_SPEED = 1.0
ACTIVITY_RESOLVER_CLASS = "activity.tools.ActivityResolver"

GLOBAL_SCRIPTS.update(
    {
        "activity_heartbeat": {
            "typeclass": "activity.scripts.ActivityHeartbeatScript",
            "interval": ACTIVITY_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Activity world clock and due-activity processor.",
        },
    }
)
```

Host games may point `ACTIVITY_RESOLVER_CLASS` at a subclass such as
`world.activities.GameActivityResolver`. Completion locks each running row and
records an `activity_failed` event with a failure code if the host resolver
cannot settle it.

In the target game's character cmdset:

```python
from activity.commands import ActivityCmdSet

self.add(ActivityCmdSet)
```

Run migrations from the target game directory:

```powershell
evennia migrate
```

## One-Command Stack Install

For the full LLM stack, prefer the installer in
`../evennia_llm_stack/install_llm_stack.py`; it installs this component and
wires the settings and cmdset block automatically.
