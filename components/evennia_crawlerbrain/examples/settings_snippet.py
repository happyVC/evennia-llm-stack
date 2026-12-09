INSTALLED_APPS += ["crawlerbrain"]

CRAWLERBRAIN_ACTION_MODULES = [
    "crawlerbrain.actions.builtin",
    "activity.crawler_actions",
    "world.llm_mmorpg_actions",
]

CRAWLERBRAIN_HEARTBEAT_ENABLED = False
CRAWLERBRAIN_HEARTBEAT_INTERVAL = 60
CRAWLERBRAIN_HEARTBEAT_LIMIT = 20

GLOBAL_SCRIPTS.update(
    {
        "crawlerbrain_heartbeat": {
            "typeclass": "crawlerbrain.scripts.CrawlerBrainHeartbeatScript",
            "interval": CRAWLERBRAIN_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Optional easyNPC crawlerbrain tick processor.",
        }
    }
)
