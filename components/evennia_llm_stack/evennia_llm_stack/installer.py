from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path


SETTINGS_BEGIN = "# BEGIN EVENNIA LLM STACK"
SETTINGS_END = "# END EVENNIA LLM STACK"
IMPORT_BEGIN = "# BEGIN EVENNIA LLM STACK IMPORTS"
IMPORT_END = "# END EVENNIA LLM STACK IMPORTS"
CMDSET_BEGIN = "        # BEGIN EVENNIA LLM STACK CMDSETS"
CMDSET_END = "        # END EVENNIA LLM STACK CMDSETS"

LOCAL_COMPONENTS = (
    "evennia_activity",
    "evennia_llmstore",
    "evennia_crawlerbrain",
    "evennia_llmagent",
    "evennia_agency",
    "evennia_cognition",
    "evennia_limbic",
    "evennia_llm_stack",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install the reusable Evennia LLM stack into a game dir.")
    parser.add_argument("--game-dir", default=".", help="Target Evennia game directory. Defaults to cwd.")
    parser.add_argument(
        "--components-dir",
        default=None,
        help=(
            "Directory containing evennia_activity/evennia_llmstore/"
            "evennia_crawlerbrain/evennia_llmagent/evennia_agency."
        ),
    )
    parser.add_argument(
        "--crawler-action-module",
        action="append",
        default=[],
        help="Extra host-owned CRAWLERBRAIN_ACTION_MODULES entry, for example world.game_actions.",
    )
    parser.add_argument("--no-pip", action="store_true", help="Do not pip install local editable components.")
    parser.add_argument("--with-cognition", action="store_true", help="Register the opt-in cognition app; it stays disabled until a host adapter is configured.")
    parser.add_argument("--no-settings", action="store_true", help="Do not patch server/conf/settings.py.")
    parser.add_argument("--no-cmdset", action="store_true", help="Do not patch commands/default_cmdsets.py.")
    parser.add_argument("--migrate", action="store_true", help="Run evennia migrate after patching.")
    parser.add_argument("--check", action="store_true", help="Run evennia check after patching.")
    parser.add_argument("--dry-run", action="store_true", help="Show actions without writing files or running commands.")
    args = parser.parse_args(argv)

    game_dir = Path(args.game_dir).resolve()
    components_dir = Path(args.components_dir).resolve() if args.components_dir else Path(__file__).resolve().parents[2]

    _require_game_dir(game_dir)
    _require_components(components_dir)

    if not args.no_pip:
        _pip_install_components(components_dir, dry_run=args.dry_run)
    if not args.no_settings:
        _patch_settings(game_dir, args.crawler_action_module, dry_run=args.dry_run, cognition=args.with_cognition)
    if not args.no_cmdset:
        _patch_cmdset(game_dir, dry_run=args.dry_run)
    if args.migrate:
        _run_evennia(game_dir, "migrate", dry_run=args.dry_run)
    if args.check:
        _run_evennia(game_dir, "check", dry_run=args.dry_run)

    print("Evennia LLM stack install step complete.")
    return 0


def _require_game_dir(game_dir: Path) -> None:
    settings_path = game_dir / "server" / "conf" / "settings.py"
    cmdset_path = game_dir / "commands" / "default_cmdsets.py"
    missing = [str(path) for path in (settings_path, cmdset_path) if not path.exists()]
    if missing:
        raise SystemExit("Target does not look like an Evennia game dir. Missing: " + ", ".join(missing))


def _require_components(components_dir: Path) -> None:
    missing = [name for name in LOCAL_COMPONENTS if not (components_dir / name / "pyproject.toml").exists()]
    if missing:
        raise SystemExit(f"Missing component directories under {components_dir}: {', '.join(missing)}")


def _pip_install_components(components_dir: Path, *, dry_run: bool) -> None:
    for name in LOCAL_COMPONENTS:
        component = components_dir / name
        command = [sys.executable, "-m", "pip", "install", "-e", str(component)]
        _run(command, cwd=component, dry_run=dry_run)


def _patch_settings(game_dir: Path, extra_action_modules: list[str], *, dry_run: bool, cognition=False) -> None:
    path = game_dir / "server" / "conf" / "settings.py"
    text = path.read_text(encoding="utf-8")
    block = _settings_block(extra_action_modules, cognition=cognition)
    patched = _replace_or_append_block(text, SETTINGS_BEGIN, SETTINGS_END, block)
    _write_if_changed(path, text, patched, dry_run=dry_run)


def _settings_block(extra_action_modules: list[str], *, cognition=False) -> str:
    modules = ["crawlerbrain.actions.builtin"]
    for module in extra_action_modules:
        module = module.strip()
        if module and module not in modules:
            modules.append(module)
    module_lines = "\n".join(f'    "{module}",' for module in modules)
    cognition_apps = '\nif "cognition" not in INSTALLED_APPS:\n    INSTALLED_APPS += ["cognition"]\n' if cognition else ''
    return f"""{SETTINGS_BEGIN}
# Installed by evennia-llm-stack. Safe to replace by re-running the installer.
for _llm_stack_app in ("llmstore", "activity", "crawlerbrain", "llmagent", "agency"):
    if _llm_stack_app not in INSTALLED_APPS:
        INSTALLED_APPS += [_llm_stack_app]
{cognition_apps}
# Optional host-driven cognition never installs its own heartbeat or world clock.
COGNITION_ENABLED = globals().get("COGNITION_ENABLED", False)
COGNITION_HOST_ADAPTER = globals().get("COGNITION_HOST_ADAPTER", "")
COGNITION_CONTEXT_CAPACITY = globals().get("COGNITION_CONTEXT_CAPACITY", 32768)
COGNITION_CONTEXT_SAFETY = globals().get("COGNITION_CONTEXT_SAFETY", 1024)

ACTIVITY_HEARTBEAT_INTERVAL = globals().get("ACTIVITY_HEARTBEAT_INTERVAL", 30)
ACTIVITY_DEFAULT_SPEED = globals().get("ACTIVITY_DEFAULT_SPEED", 1.0)
ACTIVITY_RESOLVER_CLASS = globals().get("ACTIVITY_RESOLVER_CLASS", "activity.tools.ActivityResolver")
ACTIVITY_RELATION_HOOK = globals().get("ACTIVITY_RELATION_HOOK", "")

LLMSTORE_RELATION_FORMATTER = globals().get("LLMSTORE_RELATION_FORMATTER", "")

CRAWLERBRAIN_HEARTBEAT_ENABLED = globals().get("CRAWLERBRAIN_HEARTBEAT_ENABLED", False)
CRAWLERBRAIN_HEARTBEAT_INTERVAL = globals().get("CRAWLERBRAIN_HEARTBEAT_INTERVAL", 60)
CRAWLERBRAIN_HEARTBEAT_LIMIT = globals().get("CRAWLERBRAIN_HEARTBEAT_LIMIT", 20)
CRAWLERBRAIN_NPC_TYPECLASS = globals().get(
    "CRAWLERBRAIN_NPC_TYPECLASS",
    globals().get("BASE_CHARACTER_TYPECLASS", "typeclasses.characters.Character"),
)
CRAWLERBRAIN_DISABLED_NEEDS = tuple(globals().get("CRAWLERBRAIN_DISABLED_NEEDS", ()))
CRAWLERBRAIN_DISABLED_ACTION_IDS = tuple(globals().get("CRAWLERBRAIN_DISABLED_ACTION_IDS", ()))
CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR = globals().get("CRAWLERBRAIN_NEED_DRIFT_PER_GAME_HOUR", None)
CRAWLERBRAIN_STATE_DRIFT_OVERRIDES = dict(globals().get("CRAWLERBRAIN_STATE_DRIFT_OVERRIDES", {{}}))
CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS = tuple(
    globals().get("CRAWLERBRAIN_EVENT_ONLY_INCREASE_NEEDS", ())
)
_LLM_STACK_CRAWLER_MODULES = list(globals().get("CRAWLERBRAIN_ACTION_MODULES", []))
for _module in (
{module_lines}
):
    if _module not in _LLM_STACK_CRAWLER_MODULES:
        _LLM_STACK_CRAWLER_MODULES.append(_module)
CRAWLERBRAIN_ACTION_MODULES = _LLM_STACK_CRAWLER_MODULES
_LLM_STACK_EXECUTION_HANDLERS = dict(globals().get("CRAWLERBRAIN_EXECUTION_HANDLERS", {{}}))
_LLM_STACK_EXECUTION_HANDLERS.setdefault(
    "conversation",
    "llmagent.conversation.crawler.ConversationExecutionHandler",
)
CRAWLERBRAIN_EXECUTION_HANDLERS = _LLM_STACK_EXECUTION_HANDLERS

LLMAGENT_CREDENTIALS = dict(globals().get("LLMAGENT_CREDENTIALS", {{}}))
LLMAGENT_PROVIDER_ADAPTERS = dict(globals().get("LLMAGENT_PROVIDER_ADAPTERS", {{}}))
LLMAGENT_REGISTRY_DEFAULTS_PROVIDER = globals().get(
    "LLMAGENT_REGISTRY_DEFAULTS_PROVIDER",
    "",
)
LLMAGENT_MAX_IN_FLIGHT = globals().get("LLMAGENT_MAX_IN_FLIGHT", 4)
LLMAGENT_MAX_QUEUE = globals().get("LLMAGENT_MAX_QUEUE", 12)
LLMAGENT_QUEUE_TIMEOUT = globals().get("LLMAGENT_QUEUE_TIMEOUT", 8)
LLMAGENT_PARALLEL_GROUPS = dict(globals().get("LLMAGENT_PARALLEL_GROUPS", {{}}))
LLMAGENT_WORK_CLASS_ROUTES = dict(globals().get("LLMAGENT_WORK_CLASS_ROUTES", {{}}))
LLMAGENT_PROVIDER_CAPACITY = dict(globals().get("LLMAGENT_PROVIDER_CAPACITY", {{}}))
LLMAGENT_RESERVED_INTERACTIVE = globals().get("LLMAGENT_RESERVED_INTERACTIVE", 1)
LLMAGENT_AGING_STEP_SECONDS = globals().get("LLMAGENT_AGING_STEP_SECONDS", 10)
LLMAGENT_AGING_CAP = globals().get("LLMAGENT_AGING_CAP", 25)
LLMAGENT_TOTAL_DEADLINE = globals().get("LLMAGENT_TOTAL_DEADLINE", 60)
LLMAGENT_COMMITMENT_OUTCOME_HOOK = globals().get("LLMAGENT_COMMITMENT_OUTCOME_HOOK", "")
LLMAGENT_EDGE_MEMORY_ENABLED = globals().get("LLMAGENT_EDGE_MEMORY_ENABLED", False)
LLMAGENT_EDGE_MEMORY_HEARTBEAT_INTERVAL = globals().get(
    "LLMAGENT_EDGE_MEMORY_HEARTBEAT_INTERVAL",
    2,
)
LLMAGENT_EDGE_MEMORY_MAX_RECALL_IN_FLIGHT = globals().get(
    "LLMAGENT_EDGE_MEMORY_MAX_RECALL_IN_FLIGHT",
    2,
)
LLMAGENT_EDGE_MEMORY_MAX_RETAIN_IN_FLIGHT = globals().get(
    "LLMAGENT_EDGE_MEMORY_MAX_RETAIN_IN_FLIGHT",
    1,
)
LLMAGENT_EDGE_MEMORY_MAX_RETAIN_ATTEMPTS = globals().get(
    "LLMAGENT_EDGE_MEMORY_MAX_RETAIN_ATTEMPTS",
    5,
)
LLMAGENT_EDGE_MEMORY_RECALL_CACHE_SECONDS = globals().get(
    "LLMAGENT_EDGE_MEMORY_RECALL_CACHE_SECONDS",
    300,
)
LLMAGENT_EDGE_MEMORY_FAILURE_CACHE_SECONDS = globals().get(
    "LLMAGENT_EDGE_MEMORY_FAILURE_CACHE_SECONDS",
    15,
)
LLMAGENT_EDGE_MEMORY_TRIGGER_ACTIVITY_KEYS = tuple(
    globals().get(
        "LLMAGENT_EDGE_MEMORY_TRIGGER_ACTIVITY_KEYS",
        ("sleep",),
    )
)
LLMAGENT_MEMORY_GAME_UID = globals().get("LLMAGENT_MEMORY_GAME_UID", "")
LLMAGENT_MEMORY_BACKEND = globals().get("LLMAGENT_MEMORY_BACKEND", "hindsight")
LLMAGENT_MEMORY_BACKENDS = dict(globals().get("LLMAGENT_MEMORY_BACKENDS", {{}}))
LLMAGENT_MEMORY_EPOCH_REQUIRED = globals().get("LLMAGENT_MEMORY_EPOCH_REQUIRED", True)
LLMAGENT_MEMORY_EPOCH_GUARD_PATH = globals().get(
    "LLMAGENT_MEMORY_EPOCH_GUARD_PATH",
    f"{{GAME_DIR}}/server/.llm_memory_epoch_guard.json",
)
LLMAGENT_MEMORY_CROSS_EPOCH_RECALL = globals().get(
    "LLMAGENT_MEMORY_CROSS_EPOCH_RECALL",
    False,
)
LLMAGENT_HINDSIGHT_BASE_URL = globals().get(
    "LLMAGENT_HINDSIGHT_BASE_URL",
    "http://127.0.0.1:8888",
)
LLMAGENT_HINDSIGHT_API_KEY = globals().get("LLMAGENT_HINDSIGHT_API_KEY", "")
LLMAGENT_HINDSIGHT_RETAIN_ASYNC = globals().get(
    "LLMAGENT_HINDSIGHT_RETAIN_ASYNC",
    True,
)
LLMAGENT_HINDSIGHT_RETAIN_TIMEOUT = globals().get(
    "LLMAGENT_HINDSIGHT_RETAIN_TIMEOUT",
    10,
)
LLMAGENT_HINDSIGHT_OPERATION_POLL_SECONDS = globals().get(
    "LLMAGENT_HINDSIGHT_OPERATION_POLL_SECONDS",
    2,
)
LLMAGENT_HINDSIGHT_RECALL_TIMEOUT = globals().get(
    "LLMAGENT_HINDSIGHT_RECALL_TIMEOUT",
    2,
)
LLMAGENT_HINDSIGHT_RECALL_BUDGET = globals().get(
    "LLMAGENT_HINDSIGHT_RECALL_BUDGET",
    "low",
)
LLMAGENT_HINDSIGHT_RECALL_MAX_TOKENS = globals().get(
    "LLMAGENT_HINDSIGHT_RECALL_MAX_TOKENS",
    800,
)
LLMAGENT_HINDSIGHT_RECALL_TOP_K = globals().get(
    "LLMAGENT_HINDSIGHT_RECALL_TOP_K",
    6,
)
LLMAGENT_HINDSIGHT_RECALL_TYPES = tuple(
    globals().get(
        "LLMAGENT_HINDSIGHT_RECALL_TYPES",
        ("world", "experience", "observation"),
    )
)
LLMAGENT_HINDSIGHT_REFLECT_ENABLED = globals().get(
    "LLMAGENT_HINDSIGHT_REFLECT_ENABLED",
    False,
)
LLMAGENT_CONVERSATION_ENABLED = globals().get("LLMAGENT_CONVERSATION_ENABLED", False)
LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED = globals().get(
    "LLMAGENT_CONVERSATION_AUTONOMOUS_ENABLED",
    False,
)
LLMAGENT_CONVERSATION_POLICY_CLASS = globals().get(
    "LLMAGENT_CONVERSATION_POLICY_CLASS",
    "llmagent.conversation.policy.DefaultConversationPolicy",
)
LLMAGENT_CONVERSATION_MAX_TURNS = globals().get("LLMAGENT_CONVERSATION_MAX_TURNS", 8)
LLMAGENT_CONVERSATION_CLOSING_TURNS = globals().get("LLMAGENT_CONVERSATION_CLOSING_TURNS", 1)
LLMAGENT_CONVERSATION_MAX_GAME_SECONDS = globals().get(
    "LLMAGENT_CONVERSATION_MAX_GAME_SECONDS",
    900,
)
LLMAGENT_CONVERSATION_INVITE_EXPIRES_REAL_SECONDS = globals().get(
    "LLMAGENT_CONVERSATION_INVITE_EXPIRES_REAL_SECONDS",
    30,
)
LLMAGENT_CONVERSATION_IDLE_EXPIRES_REAL_SECONDS = globals().get(
    "LLMAGENT_CONVERSATION_IDLE_EXPIRES_REAL_SECONDS",
    90,
)
LLMAGENT_CONVERSATION_CANDIDATE_LIMIT = globals().get(
    "LLMAGENT_CONVERSATION_CANDIDATE_LIMIT",
    5,
)
LLMAGENT_CONVERSATION_CONTEXT_TURNS = globals().get(
    "LLMAGENT_CONVERSATION_CONTEXT_TURNS",
    8,
)
LLMAGENT_CONVERSATION_CONTEXT_TOKEN_BUDGET = globals().get(
    "LLMAGENT_CONVERSATION_CONTEXT_TOKEN_BUDGET",
    2400,
)
LLMAGENT_CONVERSATION_COOLDOWN_GAME_SECONDS = globals().get(
    "LLMAGENT_CONVERSATION_COOLDOWN_GAME_SECONDS",
    600,
)
LLMAGENT_CONVERSATION_HEARTBEAT_INTERVAL = globals().get(
    "LLMAGENT_CONVERSATION_HEARTBEAT_INTERVAL",
    2,
)
LLMAGENT_CONVERSATION_MAX_STARTS_PER_PUMP = globals().get(
    "LLMAGENT_CONVERSATION_MAX_STARTS_PER_PUMP",
    2,
)
LLMAGENT_CONVERSATION_MAX_TOKENS = globals().get("LLMAGENT_CONVERSATION_MAX_TOKENS", 1200)
LLMAGENT_CONVERSATION_MODEL = globals().get("LLMAGENT_CONVERSATION_MODEL", "")
LLMAGENT_CONVERSATION_REQUEST_BODY = dict(
    globals().get("LLMAGENT_CONVERSATION_REQUEST_BODY", {{}})
)
LLMAGENT_CONVERSATION_TOTAL_DEADLINE = globals().get(
    "LLMAGENT_CONVERSATION_TOTAL_DEADLINE",
    90,
)
LLMAGENT_CONVERSATION_MAX_FAILURES = globals().get(
    "LLMAGENT_CONVERSATION_MAX_FAILURES",
    2,
)
LLMAGENT_CONVERSATION_VISIBLE_CHAR_LIMIT = globals().get(
    "LLMAGENT_CONVERSATION_VISIBLE_CHAR_LIMIT",
    480,
)
LLMAGENT_CONVERSATION_TURN_CHAR_LIMIT = globals().get(
    "LLMAGENT_CONVERSATION_TURN_CHAR_LIMIT",
    1200,
)
LLMSTORE_MEMORY_TOP_K = globals().get("LLMSTORE_MEMORY_TOP_K", 6)
LLMSTORE_MEMORY_TOKEN_LIMIT = globals().get("LLMSTORE_MEMORY_TOKEN_LIMIT", 3000)
LLMSTORE_MEMORY_SUMMARY_TOKEN_LIMIT = globals().get("LLMSTORE_MEMORY_SUMMARY_TOKEN_LIMIT", 800)
LLMAGENT_NPC_ROLE_LABEL = globals().get("LLMAGENT_NPC_ROLE_LABEL", "LLMNPC")
LLMAGENT_NPC_CONTROL_LABEL = globals().get("LLMAGENT_NPC_CONTROL_LABEL", "NPC")
LLMAGENT_SYSTEM_PROMPT = globals().get(
    "LLMAGENT_SYSTEM_PROMPT",
    "Choose one legal LLM NPC intent. Return compact JSON only.",
)

AGENCY_ENABLED = globals().get("AGENCY_ENABLED", False)
AGENCY_HEARTBEAT_INTERVAL = globals().get("AGENCY_HEARTBEAT_INTERVAL", 5)
AGENCY_MIN_REVIEW_GAME_SECONDS = globals().get("AGENCY_MIN_REVIEW_GAME_SECONDS", 1)
AGENCY_MAX_STARTS_PER_PUMP = globals().get("AGENCY_MAX_STARTS_PER_PUMP", 2)
AGENCY_DUE_PROFILE_SCAN_LIMIT = globals().get("AGENCY_DUE_PROFILE_SCAN_LIMIT", 50)
AGENCY_BUSY_BACKOFF_REAL_SECONDS = globals().get("AGENCY_BUSY_BACKOFF_REAL_SECONDS", 5)
AGENCY_FAILURE_BACKOFF_GAME_SECONDS = globals().get("AGENCY_FAILURE_BACKOFF_GAME_SECONDS", 60)
AGENCY_FAILURE_BACKOFF_MAX_GAME_SECONDS = globals().get(
    "AGENCY_FAILURE_BACKOFF_MAX_GAME_SECONDS", 1800
)
AGENCY_INTERRUPT_BACKOFF_GAME_SECONDS = globals().get(
    "AGENCY_INTERRUPT_BACKOFF_GAME_SECONDS", 30
)
AGENCY_CONTEXT_TOKEN_BUDGET = globals().get("AGENCY_CONTEXT_TOKEN_BUDGET", 6000)
AGENCY_MAX_TOKENS = globals().get("AGENCY_MAX_TOKENS", 4096)
AGENCY_TOTAL_DEADLINE = globals().get("AGENCY_TOTAL_DEADLINE", 180)
AGENCY_TARGET_LIMIT = globals().get("AGENCY_TARGET_LIMIT", 12)
AGENCY_MODEL = globals().get("AGENCY_MODEL", "")
AGENCY_REQUEST_BODY = dict(globals().get("AGENCY_REQUEST_BODY", {{}}))
AGENCY_GOAL_MODULES = tuple(globals().get("AGENCY_GOAL_MODULES", ()))
AGENCY_GOAL_CHECKER_MODULES = tuple(
    globals().get("AGENCY_GOAL_CHECKER_MODULES", ())
)

LLMAGENT_SCENE_AUTHORITY_ENABLED = globals().get(
    "LLMAGENT_SCENE_AUTHORITY_ENABLED",
    False,
)
LLMAGENT_SCENE_HEARTBEAT_INTERVAL = globals().get(
    "LLMAGENT_SCENE_HEARTBEAT_INTERVAL",
    5,
)
LLMAGENT_SCENE_MAX_STARTS_PER_PUMP = globals().get(
    "LLMAGENT_SCENE_MAX_STARTS_PER_PUMP",
    2,
)
LLMAGENT_SCENE_MAX_VIEW_GROUPS = globals().get(
    "LLMAGENT_SCENE_MAX_VIEW_GROUPS",
    8,
)
LLMAGENT_SCENE_MAX_SPEECH_CHARS = globals().get(
    "LLMAGENT_SCENE_MAX_SPEECH_CHARS",
    1200,
)
LLMAGENT_SCENE_MAX_EMISSION_CHARS = globals().get(
    "LLMAGENT_SCENE_MAX_EMISSION_CHARS",
    4000,
)
LLMAGENT_SCENE_MODEL = globals().get("LLMAGENT_SCENE_MODEL", "")
LLMAGENT_SCENE_PROPOSAL_MAX_TOKENS = globals().get(
    "LLMAGENT_SCENE_PROPOSAL_MAX_TOKENS",
    8192,
)
LLMAGENT_SCENE_RENDER_MAX_TOKENS = globals().get(
    "LLMAGENT_SCENE_RENDER_MAX_TOKENS",
    8192,
)
LLMAGENT_SCENE_PROPOSAL_DEADLINE = globals().get(
    "LLMAGENT_SCENE_PROPOSAL_DEADLINE",
    300,
)
LLMAGENT_SCENE_RENDER_DEADLINE = globals().get(
    "LLMAGENT_SCENE_RENDER_DEADLINE",
    300,
)
LLMAGENT_SCENE_REQUEST_BODY = dict(
    globals().get("LLMAGENT_SCENE_REQUEST_BODY", {{}})
)
LLMAGENT_SCENE_POLICIES = dict(globals().get("LLMAGENT_SCENE_POLICIES", {{}}))
LLMAGENT_PERCEPTION_POLICIES = dict(
    globals().get("LLMAGENT_PERCEPTION_POLICIES", {{}})
)
LLMAGENT_SCENE_OUTCOME_SUBSCRIBERS = list(
    globals().get("LLMAGENT_SCENE_OUTCOME_SUBSCRIBERS", [])
)
if "agency.scene.handle_scene_outcomes" not in LLMAGENT_SCENE_OUTCOME_SUBSCRIBERS:
    LLMAGENT_SCENE_OUTCOME_SUBSCRIBERS.append(
        "agency.scene.handle_scene_outcomes"
    )

# V0.4.1 RP orchestration stays opt-in so a V0.4.0 game preserves its behavior.
RP_ORCHESTRATION_ENABLED = globals().get("RP_ORCHESTRATION_ENABLED", False)
RP_EVENT_ROUTER_ENABLED = globals().get("RP_EVENT_ROUTER_ENABLED", False)
RP_HEARTBEAT_INTERVAL = globals().get("RP_HEARTBEAT_INTERVAL", 2)
RP_SCHEDULER_MAX_STARTS_PER_PUMP = globals().get("RP_SCHEDULER_MAX_STARTS_PER_PUMP", 2)
RP_MAX_PENDING = globals().get("RP_MAX_PENDING", 64)
RP_DIRECT_EXPIRES_REAL_SECONDS = globals().get("RP_DIRECT_EXPIRES_REAL_SECONDS", 30)
RP_EVENT_EXPIRES_REAL_SECONDS = globals().get("RP_EVENT_EXPIRES_REAL_SECONDS", 300)
_LLM_STACK_CONTEXT_PROVIDERS = list(globals().get("LLMSTORE_EXTRA_CONTEXT_PROVIDERS", []))
for _provider in (
    "llmagent.rp.context.RoleplayStateProvider",
    "llmagent.rp.context.CrawlerCapabilityProvider",
    "llmagent.conversation.context.ConversationContextProvider",
):
    if _provider not in _LLM_STACK_CONTEXT_PROVIDERS:
        _LLM_STACK_CONTEXT_PROVIDERS.append(_provider)
LLMSTORE_EXTRA_CONTEXT_PROVIDERS = _LLM_STACK_CONTEXT_PROVIDERS
_LLM_STACK_POLICY_PROVIDERS = list(globals().get("CRAWLERBRAIN_POLICY_PROVIDERS", []))
if "llmagent.rp.policy.RoleplayPolicyProvider" not in _LLM_STACK_POLICY_PROVIDERS:
    _LLM_STACK_POLICY_PROVIDERS.append("llmagent.rp.policy.RoleplayPolicyProvider")
CRAWLERBRAIN_POLICY_PROVIDERS = _LLM_STACK_POLICY_PROVIDERS
ACTIVITY_EVENT_SUBSCRIBERS = list(globals().get("ACTIVITY_EVENT_SUBSCRIBERS", []))
if "llmagent.rp.events.handle_activity_event" not in ACTIVITY_EVENT_SUBSCRIBERS:
    ACTIVITY_EVENT_SUBSCRIBERS.append("llmagent.rp.events.handle_activity_event")
if "llmagent.conversation.events.handle_activity_event" not in ACTIVITY_EVENT_SUBSCRIBERS:
    ACTIVITY_EVENT_SUBSCRIBERS.append("llmagent.conversation.events.handle_activity_event")
if "agency.events.handle_activity_event" not in ACTIVITY_EVENT_SUBSCRIBERS:
    ACTIVITY_EVENT_SUBSCRIBERS.append("agency.events.handle_activity_event")
if "llmagent.edge_memory.events.handle_activity_event" not in ACTIVITY_EVENT_SUBSCRIBERS:
    ACTIVITY_EVENT_SUBSCRIBERS.append(
        "llmagent.edge_memory.events.handle_activity_event"
    )

GLOBAL_SCRIPTS.update(
    {{
        "activity_heartbeat": {{
            "typeclass": "activity.scripts.ActivityHeartbeatScript",
            "interval": ACTIVITY_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Activity world clock and due-activity processor.",
        }},
        "crawlerbrain_heartbeat": {{
            "typeclass": "crawlerbrain.scripts.CrawlerBrainHeartbeatScript",
            "interval": CRAWLERBRAIN_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Optional easyNPC crawlerbrain tick processor.",
        }},
        "rp_wake_heartbeat": {{
            "typeclass": "llmagent.scripts.RPHeartbeatScript",
            "interval": RP_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Persistent event-driven LLMNPC wake scheduler.",
        }},
        "llm_edge_memory_heartbeat": {{
            "typeclass": "llmagent.edge_memory.scripts.EdgeMemoryHeartbeatScript",
            "interval": LLMAGENT_EDGE_MEMORY_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Bounded Hindsight Edge Memory retain/recall scheduler.",
        }},
        "llm_conversation_heartbeat": {{
            "typeclass": "llmagent.conversation.scripts.ConversationHeartbeatScript",
            "interval": LLMAGENT_CONVERSATION_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Persistent bounded LLM conversation scheduler.",
        }},
        "agency_heartbeat": {{
            "typeclass": "agency.scripts.AgencyHeartbeatScript",
            "interval": AGENCY_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Persistent long-horizon Agency review scheduler.",
        }},
        "llm_scene_authority_heartbeat": {{
            "typeclass": "llmagent.scene.scripts.SceneAuthorityHeartbeatScript",
            "interval": LLMAGENT_SCENE_HEARTBEAT_INTERVAL,
            "persistent": True,
            "desc": "Persistent Scene proposal and audience-render scheduler.",
        }},
    }}
)
{SETTINGS_END}
"""


def _patch_cmdset(game_dir: Path, *, dry_run: bool) -> None:
    path = game_dir / "commands" / "default_cmdsets.py"
    text = path.read_text(encoding="utf-8")
    patched = _patch_imports(text)
    patched = _patch_character_cmdset(patched)
    _write_if_changed(path, text, patched, dry_run=dry_run)


def _patch_imports(text: str) -> str:
    block = f"{IMPORT_BEGIN}\nfrom evennia_llm_stack.cmdsets import LLMStackCmdSet\n{IMPORT_END}\n"
    if IMPORT_BEGIN in text and IMPORT_END in text:
        return _replace_block(text, IMPORT_BEGIN, IMPORT_END, block)
    marker = "from evennia import default_cmds\n"
    if marker in text:
        return text.replace(marker, marker + "\n" + block, 1)
    return block + "\n" + text


def _patch_character_cmdset(text: str) -> str:
    block = f"{CMDSET_BEGIN}\n        self.add(LLMStackCmdSet)\n{CMDSET_END}\n"
    if CMDSET_BEGIN in text and CMDSET_END in text:
        return _replace_block(text, CMDSET_BEGIN, CMDSET_END, block)
    pattern = r"(class CharacterCmdSet\(.*?\):.*?def at_cmdset_creation\(self\):.*?super\(\)\.at_cmdset_creation\(\)\n)"
    patched, count = re.subn(pattern, r"\1" + block, text, count=1, flags=re.S)
    if count != 1:
        raise SystemExit("Could not find CharacterCmdSet.at_cmdset_creation with super().at_cmdset_creation().")
    return patched


def _replace_or_append_block(text: str, begin: str, end: str, block: str) -> str:
    if begin in text and end in text:
        return _replace_block(text, begin, end, block)
    return text.rstrip() + "\n\n" + block


def _replace_block(text: str, begin: str, end: str, block: str) -> str:
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end) + r"\n?", re.S)
    return pattern.sub(block, text, count=1)


def _write_if_changed(path: Path, before: str, after: str, *, dry_run: bool) -> None:
    if before == after:
        print(f"unchanged {path}")
        return
    if dry_run:
        print(f"would update {path}")
        return
    path.write_text(after, encoding="utf-8")
    print(f"updated {path}")


def _run_evennia(game_dir: Path, command_name: str, *, dry_run: bool) -> None:
    # Use the exact Python environment running the installer. On Windows a
    # globally installed `evennia.exe` may otherwise win PATH resolution and
    # report an import error for a game whose real virtualenv is healthy.
    _run(
        [
            sys.executable,
            "-m",
            "evennia",
            command_name,
            "--settings",
            "settings.py",
        ],
        cwd=game_dir,
        dry_run=dry_run,
    )


def _run(command: list[str], *, cwd: Path, dry_run: bool) -> None:
    printable = " ".join(f'"{part}"' if " " in part else part for part in command)
    if dry_run:
        print(f"would run ({cwd}): {printable}")
        return
    print(f"running ({cwd}): {printable}")
    subprocess.run(command, cwd=cwd, check=True)


if __name__ == "__main__":
    raise SystemExit(main())
