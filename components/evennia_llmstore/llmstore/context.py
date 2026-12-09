from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from importlib import import_module
import json
import re

from django.conf import settings
from django.utils import timezone

from .models import LLMStore
from .selection import ContextSelector
from .services import MEMORY_ENTRY_TYPES
from .token_budget import estimate_tokens as _estimate_tokens
from .token_budget import truncate_text


@dataclass(slots=True)
class ContextRequest:
    character: object
    account: object | None = None
    location: object | None = None
    target: object | None = None
    input_text: str = ""
    command_name: str = ""
    token_budget: int = 1600
    recent_events: tuple[object, ...] = ()
    defer_llmstore_budget: bool = False
    purpose: str = ""
    provider_key: str = ""
    provider_options: dict = field(default_factory=dict)


@dataclass(slots=True)
class ContextBlock:
    block_type: str
    title: str
    body: str
    entry_id: int | None = None
    provider: str = "core"
    slot: str = ""
    score: int = 0
    token_cost: int = 0
    token_limit: int = 0

    def render(self) -> str:
        return f"[{self.block_type}] {self.title}\n{self.body}".strip()


@dataclass(slots=True)
class ContextTrace:
    selected: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    budget: list[dict] = field(default_factory=list)
    blueprint: dict = field(default_factory=dict)

    def select(
        self,
        entry: LLMStore,
        reason: str,
        *,
        score: int = 0,
        token_cost: int = 0,
        provider: str = "llmstore",
        slot: str = "",
    ):
        self.selected.append(
            {
                "id": entry.id,
                "title": entry.title,
                "entry_type": entry.entry_type,
                "reason": reason,
                "score": score,
                "token_cost": token_cost,
                "provider": provider,
                "slot": slot,
            }
        )

    def reject(
        self,
        entry: LLMStore,
        reason: str,
        *,
        score: int = 0,
        token_cost: int = 0,
        provider: str = "llmstore",
        slot: str = "",
    ):
        self.rejected.append(
            {
                "id": entry.id,
                "title": entry.title,
                "entry_type": entry.entry_type,
                "reason": reason,
                "score": score,
                "token_cost": token_cost,
                "provider": provider,
                "slot": slot,
            }
        )

    def render(self) -> str:
        lines = ["Context Blueprint:"]
        if self.blueprint:
            lines.append(
                f"  purpose={self.blueprint.get('purpose') or 'none'} "
                f"source={self.blueprint.get('source') or 'default'} "
                f"revision={self.blueprint.get('revision', 0)} "
                f"budget={self.blueprint.get('token_budget', 0)}"
            )
            providers = self.blueprint.get("providers") or []
            lines.append("  providers=" + (", ".join(providers) if providers else "default chain"))
        else:
            lines.append("  default provider chain")
        lines.append("Selected entries:")
        if not self.selected:
            lines.append("  none")
        for item in self.selected:
            lines.append(
                f"  #{item['id']} {item['entry_type']} {item['title']}: "
                f"{item['reason']} "
                f"(provider={item['provider']} slot={item['slot'] or 'default'} "
                f"score={item['score']} tokens={item['token_cost']})"
            )
        lines.append("Rejected entries:")
        if not self.rejected:
            lines.append("  none")
        for item in self.rejected[:20]:
            lines.append(
                f"  #{item['id']} {item['entry_type']} {item['title']}: "
                f"{item['reason']} "
                f"(provider={item['provider']} slot={item['slot'] or 'default'} "
                f"score={item['score']} tokens={item['token_cost']})"
            )
        lines.append("Budget adjustments:")
        if not self.budget:
            lines.append("  none")
        for item in self.budget[:20]:
            lines.append(
                f"  {item['action']} {item['block_type']} ({item['title']}): "
                f"tokens={item['token_cost']} reason={item['reason']}"
            )
        return "\n".join(lines)


@dataclass(slots=True)
class ContextResult:
    blocks: list[ContextBlock]
    text: str
    trace: ContextTrace
    purpose: str = ""
    system_prompt: str = ""
    prompt_prefix: str = ""
    blueprint_revision: int = 0


class ContextAssembler:
    def assemble(self, request: ContextRequest, mode: str = "character_basic") -> ContextResult:
        if mode not in {"character_basic", "npc_reaction"}:
            raise ValueError(f"Unknown context assembly mode: {mode}")
        if mode == "npc_reaction" and not request.defer_llmstore_budget:
            request = replace(request, defer_llmstore_budget=True)
        return ContextEngineV2().assemble(request, enforce_global_budget=mode == "npc_reaction")


class ContextProvider:
    provider_name = "provider"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        raise NotImplementedError


class CharacterProvider(ContextProvider):
    provider_name = "character"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        character = request.character
        account = request.account or getattr(character, "account", None)
        body = "\n".join(
            [
                f"Name: {getattr(character, 'key', 'Unknown')}",
                f"Account: {getattr(account, 'key', 'None') if account else 'None'}",
            ]
        )
        return [ContextBlock("character", "Active character", body, provider=self.provider_name)]


class CharacterStateProvider(ContextProvider):
    provider_name = "character_state"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        character = request.character
        attrs = getattr(character, "db", None)
        options = dict(getattr(request, "provider_options", {}) or {})
        include_name = bool(options.get("include_name", True))
        configured = options.get(
            "fields",
            getattr(settings, "LLMSTORE_CHARACTER_STATE_FIELDS", ()),
        )
        if not isinstance(configured, (list, tuple)):
            raise ValueError("character_state fields must be a list.")
        lines = [f"Name: {getattr(character, 'key', 'Unknown')}"] if include_name else []
        for raw_field in configured[:32]:
            field = _normalize_state_field(raw_field)
            value = _read_state_value(character, attrs, field)
            if value is _STATE_MISSING:
                continue
            lines.append(f"{field['label']}: {_format_state_value(value)}")
        if not lines:
            return []
        body = "\n".join(lines)
        return [ContextBlock("character_state", "Current character state", body, provider=self.provider_name)]


_STATE_MISSING = object()
_STATE_PATH_PART = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,63}$")


def _normalize_state_field(raw) -> dict:
    if isinstance(raw, str):
        value = {"name": raw, "label": raw}
    elif isinstance(raw, dict):
        unknown = set(raw).difference({"name", "label", "path", "default"})
        if unknown:
            raise ValueError(f"Unknown character_state field options: {', '.join(sorted(unknown))}")
        value = dict(raw)
    else:
        raise ValueError("character_state fields must be strings or objects.")
    name = str(value.get("name") or "").strip()
    label = str(value.get("label") or name).strip()
    path = str(value.get("path") or "").strip()
    if not _STATE_PATH_PART.fullmatch(name):
        raise ValueError(f"Invalid character_state field name: {name!r}")
    if not label or len(label) > 64 or "\n" in label or "\r" in label:
        raise ValueError(f"Invalid character_state field label: {label!r}")
    if path and any(not _STATE_PATH_PART.fullmatch(part) for part in path.split(".")):
        raise ValueError(f"Invalid character_state field path: {path!r}")
    return {
        "name": name,
        "label": label,
        "path": path,
        "default": value.get("default", _STATE_MISSING),
    }


def _read_state_value(character, attrs, field: dict):
    value = getattr(attrs, field["name"], _STATE_MISSING) if attrs is not None else _STATE_MISSING
    if value is _STATE_MISSING or value is None:
        value = getattr(character, field["name"], _STATE_MISSING)
    if value is _STATE_MISSING or value is None:
        return field["default"]
    for part in field["path"].split(".") if field["path"] else ():
        if not isinstance(value, Mapping) or part not in value:
            return field["default"]
        value = value[part]
    return value


def _format_state_value(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Mapping):
        value = dict(value)
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    return str(value)


class RelationProvider(ContextProvider):
    provider_name = "relations"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        if not request.target or request.target == request.character:
            return []
        dotted = str(getattr(settings, "LLMSTORE_RELATION_FORMATTER", "") or "").strip()
        if not dotted:
            return []
        try:
            module_name, attribute = dotted.rsplit(".", 1)
            formatter = getattr(import_module(module_name), attribute)
            rendered = formatter(
                character=request.character,
                target=request.target,
                request=request,
            )
        except Exception:
            return []
        if rendered in (None, "", [], {}):
            return []
        body = rendered if isinstance(rendered, str) else _format_state_value(rendered)
        return [
            ContextBlock(
                "relations",
                "Relevant relations",
                body,
                provider=self.provider_name,
            )
        ]


class LocationProvider(ContextProvider):
    provider_name = "location"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        location = request.location
        if not location:
            body = "Location: None"
        else:
            desc = getattr(getattr(location, "db", None), "desc", "") or ""
            body = f"Name: {location.key}\nDescription: {desc}"
        return [ContextBlock("location", "Current location", body, provider=self.provider_name)]


class TargetProvider(ContextProvider):
    provider_name = "target"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        if not request.target or request.target == request.character:
            return []
        target = request.target
        desc = getattr(getattr(target, "db", None), "desc", "") or ""
        body = f"Name: {target.key}\nDescription: {desc}"
        return [ContextBlock("target", "Context target", body, provider=self.provider_name)]


class ActivityProvider(ContextProvider):
    provider_name = "activity"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        try:
            from activity.models import ActivityEvent
            from activity.tools import tools as activity_tools

            running = activity_tools.running_for(request.character)
            if request.recent_events:
                events = _prepare_recent_events(
                    request.recent_events,
                    limit=len(request.recent_events),
                )
            else:
                limit = _bounded_setting_int("LLMSTORE_RECENT_EVENT_LIMIT", 5, minimum=0, maximum=50)
                if limit:
                    query = ActivityEvent.objects.filter(location=request.location)
                    excluded = _recent_event_excluded_types()
                    if excluded:
                        query = query.exclude(event_type__in=excluded)
                    events = _prepare_recent_events(
                        query.order_by("-game_second", "-created_at")[: max(limit * 3, limit)],
                        limit=limit,
                    )
                else:
                    events = []
        except Exception:
            return [ContextBlock("scene", "Activity scene", "Activity state unavailable.", provider=self.provider_name)]

        lines = [f"Time: {activity_tools.format_time()}"]
        if running:
            lines.append("Running activities:")
            lines.extend(
                f"- {activity.activity_key} until {activity_tools.format_time(activity.due_second)}"
                for activity in running
            )
        else:
            lines.append("Running activities: none")
        lines.append("Recent activity events:")
        event_token_limit = _bounded_setting_int(
            "LLMSTORE_RECENT_EVENT_TOKEN_LIMIT",
            160,
            minimum=16,
            maximum=2000,
        )
        lines.extend(
            [
                f"- {activity_tools.format_time(event.game_second)} "
                f"{truncate_text(event.body, event_token_limit)}"
                for event in events
            ]
            or ["- none"]
        )
        return [ContextBlock("scene", "Activity scene", "\n".join(lines), provider=self.provider_name)]


class LLMStoreProvider(ContextProvider):
    provider_name = "llmstore"

    def __init__(self, selector: ContextSelector | None = None):
        self.selector = selector or ContextSelector()

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        blocks: list[ContextBlock] = []
        for selected in self.selector.select(request, trace):
            entry = selected.entry
            block_type = _block_type_for_entry(entry)
            blocks.append(
                ContextBlock(
                    block_type,
                    entry.title or entry.entry_type,
                    entry.summary or entry.body,
                    entry_id=entry.id,
                    provider=self.provider_name,
                    slot=entry.insertion_mode,
                    score=selected.score,
                    token_cost=selected.token_cost,
                )
            )
            entry.last_used_at = timezone.now()
            entry.save(update_fields=["last_used_at"])
        return blocks


class InputProvider(ContextProvider):
    provider_name = "input"

    def collect(self, request: ContextRequest, trace: ContextTrace) -> list[ContextBlock]:
        if not request.input_text:
            return []
        return [ContextBlock("input", "Current input", request.input_text, provider=self.provider_name)]


class ContextEngineV2:
    def __init__(self, providers: list[ContextProvider] | None = None):
        self.providers = providers or self._default_providers()

    def _default_providers(self) -> list[ContextProvider]:
        providers: list[ContextProvider] = [
            CharacterProvider(),
            CharacterStateProvider(),
            LocationProvider(),
            ActivityProvider(),
            TargetProvider(),
            RelationProvider(),
        ]
        providers.extend(_load_extra_providers())
        providers.extend([LLMStoreProvider(), InputProvider()])
        return providers

    def assemble(self, request: ContextRequest, *, enforce_global_budget: bool = False) -> ContextResult:
        trace = ContextTrace()
        blocks: list[ContextBlock] = []
        providers = self.providers
        blueprint = None
        if request.purpose:
            from .blueprints import blueprint_service

            blueprint = blueprint_service.resolve(request.purpose)
        if blueprint is not None:
            if not blueprint.enabled:
                raise ValueError(f"Context Blueprint is disabled: {blueprint.purpose}")
            available = {}
            for provider in providers:
                if provider.provider_name in available:
                    raise ValueError(f"Duplicate ContextProvider name: {provider.provider_name}")
                available[provider.provider_name] = provider
            selected = []
            for plan in sorted(blueprint.providers, key=lambda row: (row.order, row.key)):
                if not plan.enabled:
                    continue
                provider = available.get(plan.key)
                if provider is None:
                    raise ValueError(
                        f"Context Blueprint {blueprint.purpose} references unknown provider: {plan.key}"
                    )
                selected.append((provider, plan))
            providers = [provider for provider, _ in selected]
            if blueprint.token_budget:
                requested = int(request.token_budget or 0)
                effective = blueprint.token_budget if requested <= 0 else min(requested, blueprint.token_budget)
                request = replace(request, token_budget=effective)
            trace.blueprint = {
                "purpose": blueprint.purpose,
                "source": blueprint.source,
                "revision": blueprint.revision,
                "token_budget": request.token_budget,
                "providers": [plan.key for _, plan in selected],
            }
            for provider, plan in selected:
                provider_request = replace(
                    request,
                    provider_key=plan.key,
                    provider_options=dict(plan.options or {}),
                )
                collected = provider.collect(provider_request, trace)
                for block in collected:
                    if plan.token_limit:
                        block.token_limit = plan.token_limit
                blocks.extend(collected)
        else:
            trace.blueprint = {
                "purpose": request.purpose,
                "source": "default",
                "revision": 0,
                "token_budget": request.token_budget,
                "providers": [provider.provider_name for provider in providers],
            }
            for provider in providers:
                blocks.extend(provider.collect(request, trace))
        blocks = _apply_context_postprocessors(blocks, request=request, trace=trace)
        if enforce_global_budget:
            blocks = self._fit_global_budget(blocks, request, trace)
        text = "\n\n".join(block.render() for block in blocks)
        return ContextResult(
            blocks=blocks,
            text=text,
            trace=trace,
            purpose=request.purpose,
            system_prompt=blueprint.system_prompt if blueprint else "",
            prompt_prefix=blueprint.prompt_prefix if blueprint else "",
            blueprint_revision=blueprint.revision if blueprint else 0,
        )

    def _fit_global_budget(
        self, blocks: list[ContextBlock], request: ContextRequest, trace: ContextTrace
    ) -> list[ContextBlock]:
        budget = max(64, int(request.token_budget or 0))
        indexed = list(enumerate(blocks))
        for _, block in indexed:
            block.token_cost = _estimate_tokens(block.render())
            block_limit = _context_block_token_limit(block)
            if block_limit and block.token_cost > block_limit:
                truncated = _truncate_block_body(block, block_limit)
                if truncated:
                    block.body = truncated
                    block.token_cost = _estimate_tokens(block.render())
                    trace.budget.append(
                        {
                            "action": "truncated",
                            "block_type": block.block_type,
                            "title": block.title,
                            "token_cost": block.token_cost,
                            "reason": "per-block context budget",
                        }
                    )

        selected_indexes: set[int] = set()
        remaining = budget
        for index, block in sorted(indexed, key=lambda item: (-_budget_priority(item[1]), item[0])):
            separator_cost = _estimate_tokens("\n\n") if selected_indexes else 0
            available = max(0, remaining - separator_cost)
            cost = block.token_cost
            if cost <= available:
                selected_indexes.add(index)
                remaining -= cost + separator_cost
                continue
            minimum = 24 if _budget_priority(block) >= 800 else 0
            if available >= minimum:
                truncated = _truncate_block_body(block, available)
                if truncated:
                    block.body = truncated
                    block.token_cost = _estimate_tokens(block.render())
                    if block.token_cost <= available:
                        selected_indexes.add(index)
                        remaining = max(0, remaining - block.token_cost - separator_cost)
                        trace.budget.append(
                            {
                                "action": "truncated",
                                "block_type": block.block_type,
                                "title": block.title,
                                "token_cost": block.token_cost,
                                "reason": "global context budget",
                            }
                        )
                        continue
            trace.budget.append(
                {
                    "action": "dropped",
                    "block_type": block.block_type,
                    "title": block.title,
                    "token_cost": cost,
                    "reason": "global context budget",
                }
            )
        return [block for index, block in indexed if index in selected_indexes]


def _block_type_for_entry(entry: LLMStore) -> str:
    if entry.insertion_mode == LLMStore.InsertionMode.SYSTEM_BLOCK:
        return "system"
    if entry.entry_type in MEMORY_ENTRY_TYPES or entry.insertion_mode == LLMStore.InsertionMode.MEMORY_BLOCK:
        return "memory"
    return "lore"


def _as_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _load_extra_providers() -> list[ContextProvider]:
    providers: list[ContextProvider] = []
    configured = getattr(settings, "LLMSTORE_EXTRA_CONTEXT_PROVIDERS", ()) or ()
    for path in configured:
        if not isinstance(path, str) or "." not in path:
            raise ValueError(f"Invalid LLMSTORE extra context provider path: {path!r}")
        module_name, class_name = path.rsplit(".", 1)
        provider_class = getattr(import_module(module_name), class_name)
        provider = provider_class()
        if not isinstance(provider, ContextProvider):
            raise TypeError(f"LLMSTORE extra provider is not a ContextProvider: {path}")
        providers.append(provider)
    return providers


def _truncate_block_body(block: ContextBlock, token_budget: int) -> str:
    header = f"[{block.block_type}] {block.title}\n"
    normalized = (block.body or "").strip()
    budget = max(0, int(token_budget or 0))
    if not normalized or _estimate_tokens(header) >= budget:
        return ""
    if _estimate_tokens(header + normalized) <= budget:
        return normalized
    low, high = 0, len(normalized)
    best = ""
    while low <= high:
        middle = (low + high) // 2
        candidate = normalized[:middle].rstrip() + "…"
        if _estimate_tokens(header + candidate) <= budget:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    return best


def _prepare_recent_events(events, *, limit: int) -> list[object]:
    limit = max(0, int(limit or 0))
    if not limit:
        return []
    excluded = set(_recent_event_excluded_types())
    selected = []
    seen_bodies: set[str] = set()
    for event in events:
        if getattr(event, "event_type", "") in excluded:
            continue
        body = " ".join(str(getattr(event, "body", "") or "").split())
        if not body:
            continue
        fingerprint = body.casefold()
        if fingerprint in seen_bodies:
            continue
        seen_bodies.add(fingerprint)
        selected.append(event)
        if len(selected) >= limit:
            break
    return selected


def _apply_context_postprocessors(blocks, *, request, trace) -> list[ContextBlock]:
    """Run host-owned context reducers after providers and before token fitting."""

    configured = getattr(settings, "LLMSTORE_CONTEXT_POSTPROCESSORS", ()) or ()
    if isinstance(configured, str):
        configured = (configured,)
    current = list(blocks)
    for dotted_path in configured:
        module_name, attribute = str(dotted_path).strip().rsplit(".", 1)
        callback = getattr(import_module(module_name), attribute)
        result = callback(blocks=current, request=request, trace=trace)
        if not isinstance(result, (list, tuple)) or any(
            not isinstance(block, ContextBlock) for block in result
        ):
            raise ValueError(
                f"Context postprocessor {dotted_path} must return ContextBlock objects."
            )
        current = list(result)
    return current


def _recent_event_excluded_types() -> tuple[str, ...]:
    configured = getattr(settings, "LLMSTORE_RECENT_EVENT_EXCLUDED_TYPES", ()) or ()
    if isinstance(configured, str):
        configured = (configured,)
    return tuple(str(value).strip() for value in configured if str(value).strip())


def _bounded_setting_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    try:
        value = int(getattr(settings, name, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def _context_block_token_limit(block: ContextBlock) -> int:
    if block.token_limit:
        return max(0, int(block.token_limit))
    configured = getattr(settings, "LLMSTORE_CONTEXT_BLOCK_TOKEN_LIMITS", {}) or {}
    if not isinstance(configured, dict):
        return 0
    value = configured.get(block.block_type)
    if value is None:
        value = configured.get(block.provider)
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _budget_priority(block: ContextBlock) -> int:
    priorities = {
        "input": 1000,
        "system": 950,
        "roleplay_state": 900,
        "commitments": 890,
        "mind": 880,
        "character": 860,
        "character_state": 850,
        "relations": 840,
        "scene": 800,
        "target": 760,
        "location": 740,
        "memory": 500,
        "lore": 450,
    }
    return priorities.get(block.block_type, 600)
