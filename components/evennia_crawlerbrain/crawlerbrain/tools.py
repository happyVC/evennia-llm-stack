from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from django.conf import settings
from django.db.models import F
from evennia.utils.create import create_object

from .brain import CrawlerBrain, CrawlerBrainError, Executor
from .llm_editor import LLMEditError, apply_llm_patch
from .models import EasyNPCProfile
from .needs import apply_effects, decay_needs, ensure_defaults, is_need_enabled


class CrawlerBrainToolError(ValueError):
    """Raised when a crawlerbrain facade call is invalid."""


@dataclass(frozen=True, slots=True)
class TickResult:
    profile: EasyNPCProfile
    ok: bool
    message: str
    command: str = ""
    goal: str = ""


class CrawlerBrainTools:
    """Stable facade for easyNPC crawlerbrain behavior."""

    brain_cls = CrawlerBrain
    executor_cls = Executor

    def ensure_profile(self, npc, behavior: str | None = None) -> EasyNPCProfile:
        defaults = {"active": True}
        if behavior:
            defaults["behavior"] = behavior
        profile, created = EasyNPCProfile.objects.get_or_create(npc=npc, defaults={**defaults, "behavior": behavior or "wanderer"})
        if not created and defaults:
            changed = []
            for key, value in defaults.items():
                if getattr(profile, key) != value:
                    setattr(profile, key, value)
                    changed.append(key)
            if changed:
                profile.save(update_fields=[*changed, "updated_at"])
        ensure_defaults(profile)
        return profile

    def tick(self, npc=None, limit: int = 20) -> list[TickResult]:
        profiles = self._profiles(npc=npc, limit=limit)
        return [self._tick_profile(profile) for profile in profiles]

    def set_goal(self, npc, goal_key: str, priority: int = 50, metadata: dict[str, Any] | None = None) -> EasyNPCProfile:
        profile = self.ensure_profile(npc)
        stack = [goal for goal in (profile.goal_stack or []) if isinstance(goal, dict)]
        stack.append({"goal": goal_key, "priority": int(priority), "metadata": dict(metadata or {})})
        profile.goal_stack = sorted(stack, key=lambda goal: -int(goal.get("priority", 0)))
        profile.current_goal = goal_key
        profile.save(update_fields=["goal_stack", "current_goal", "updated_at"])
        return profile

    def pin_directive(self, npc, directive: dict[str, Any] | str, source: str = "llm") -> EasyNPCProfile:
        profile = self.ensure_profile(npc)
        normalized = self._normalize_directive(directive, source=source)
        profile.pinned_directives = [normalized] + list(profile.pinned_directives or [])
        profile.save(update_fields=["pinned_directives", "updated_at"])
        return profile

    def describe(self, npc) -> str:
        profile = self._get_profile(npc)
        self._sync_activity_state(profile)
        lines = [
            f"NPC: {profile.npc.key}",
            f"Active: {profile.active}",
            f"Behavior: {profile.behavior}",
            f"Current goal: {profile.current_goal or 'none'}",
            f"Goals: {len(profile.goal_stack or [])}",
            f"Pinned directives: {len(profile.pinned_directives or [])}",
            f"Needs: {self.needs_text(npc, compact=True)}",
            f"Known action weights: {len(profile.action_weights or {})}",
            f"Running activity: {profile.current_activity_id or 'none'}",
            f"Last action: {profile.last_action or 'none'}",
            f"Last error: {profile.last_error or 'none'}",
        ]
        return "\n".join(lines)

    def plan_text(self, npc) -> str:
        profile = self._get_profile(npc)
        lines = [f"Daily plan for {profile.npc.key}:"]
        plan = [item for item in (profile.daily_plan or []) if isinstance(item, dict)]
        if plan:
            for index, item in enumerate(plan, start=1):
                action_id = item.get("action_id") or "unknown"
                note = item.get("note") or item.get("reason") or ""
                lines.append(f"{index}. {action_id}{f' - {note}' if note else ''}")
        else:
            lines.append("No daily plan.")
        patches = [item for item in (profile.llm_patches or []) if isinstance(item, dict)]
        if patches:
            latest = patches[0]
            lines.append("Latest patch:")
            lines.append(json.dumps(latest, ensure_ascii=False, sort_keys=True))
        return "\n".join(lines)

    def apply_patch(self, npc, patch: dict[str, Any]) -> EasyNPCProfile:
        profile = self._get_profile(npc)
        try:
            apply_llm_patch(profile, patch)
        except (LLMEditError, TypeError, ValueError) as err:
            raise CrawlerBrainToolError(str(err)) from None
        profile.refresh_from_db()
        return profile

    def apply_patch_json(self, npc, raw_patch: str) -> EasyNPCProfile:
        try:
            patch = json.loads(raw_patch)
        except json.JSONDecodeError as err:
            raise CrawlerBrainToolError(f"Invalid JSON patch: {err.msg}") from None
        return self.apply_patch(npc, patch)

    def needs_text(self, npc, *, compact: bool = False) -> str:
        profile = self._get_profile(npc)
        ensure_defaults(profile)
        items = sorted((profile.needs or {}).items())
        if compact:
            return ", ".join(f"{key}={float(value):.0f}" for key, value in items)
        return "\n".join(f"{key}: {float(value):.0f}" for key, value in items)

    def set_need(self, npc, key: str, value: float) -> EasyNPCProfile:
        profile = self._get_profile(npc)
        ensure_defaults(profile)
        normalized = key.strip().lower()
        if not is_need_enabled(normalized):
            raise CrawlerBrainToolError(f"Need is disabled for this game: {normalized}")
        profile.needs = {**(profile.needs or {}), normalized: max(0.0, min(100.0, float(value)))}
        profile.save(update_fields=["needs", "updated_at"])
        return profile

    def set_action_weight(self, npc, action_id: str, value: float) -> EasyNPCProfile:
        profile = self._get_profile(npc)
        ensure_defaults(profile)
        normalized_value = max(0.0, min(5.0, float(value)))
        profile.action_weights = {**(profile.action_weights or {}), action_id.strip(): normalized_value}
        profile.save(update_fields=["action_weights", "updated_at"])
        return profile

    def actions_text(self, tag: str = "") -> str:
        from .actions.registry import get_registry

        registry = get_registry()
        actions = registry.filter(tag)
        lines = [f"{action.id}: {action.label} [{', '.join(action.tags)}]" for action in actions]
        if registry.errors:
            lines.append("Registry warnings:")
            lines.extend(f"- {error}" for error in registry.errors)
        return "\n".join(lines) if lines else "No crawlerbrain actions found."

    def scores_text(self, npc) -> str:
        profile = self._get_profile(npc)
        scores = profile.last_scores or []
        if not scores:
            try:
                decision = self.brain_cls().decide(profile)
                profile.refresh_from_db()
                scores = profile.last_scores or []
            except Exception as err:
                return f"Could not score actions: {err}"
        if not scores:
            return "No crawlerbrain scores recorded."
        lines = []
        for score in scores[:8]:
            state = "OK" if score.get("ok") else "NO"
            lines.append(
                f"{state} {score.get('action_id')}: {float(score.get('score') or 0):.2f} - {score.get('reason') or ''}"
            )
        return "\n".join(lines)

    def clear(self, npc, what: str) -> EasyNPCProfile:
        profile = self._get_profile(npc)
        what = what.strip().lower()
        fields = []
        if what in {"goals", "goal"}:
            profile.goal_stack = []
            profile.current_goal = ""
            fields.extend(["goal_stack", "current_goal"])
        elif what in {"pins", "pin"}:
            profile.pinned_directives = []
            fields.append("pinned_directives")
        elif what in {"cooldowns", "cooldown"}:
            profile.cooldowns = {}
            fields.append("cooldowns")
        elif what in {"scores", "score"}:
            profile.last_scores = []
            fields.append("last_scores")
        elif what in {"error", "errors"}:
            profile.last_error = ""
            fields.append("last_error")
        else:
            raise CrawlerBrainToolError("Clear target must be goals, pins, cooldowns, scores, or error.")
        profile.save(update_fields=[*fields, "updated_at"])
        return profile

    def ensure_demo(self, caller) -> EasyNPCProfile:
        if not getattr(caller, "location", None):
            raise CrawlerBrainToolError("You need to be in a location to create a crawlerbrain demo NPC.")
        npc = next((obj for obj in caller.location.contents if obj.key.lower() == "crawler demo npc"), None)
        if not npc:
            npc = create_object(
                getattr(
                    settings,
                    "CRAWLERBRAIN_NPC_TYPECLASS",
                    getattr(settings, "BASE_CHARACTER_TYPECLASS", "typeclasses.characters.Character"),
                ),
                key="Crawler Demo NPC",
                location=caller.location,
                home=caller.location,
            )
            npc.db.desc = "A simple easyNPC controlled by crawlerbrain."
            npc.db.exp = 10
        profile = self.ensure_profile(npc, behavior="wanderer")
        profile.metadata = {**(profile.metadata or {}), "created_by_command": "crawler/setup"}
        profile.save(update_fields=["metadata", "updated_at"])
        return profile

    def _tick_profile(self, profile: EasyNPCProfile) -> TickResult:
        now_second = None
        try:
            now_second = self._game_second()
            self._sync_activity_state(profile)
            ensure_defaults(profile)
            previous_second = profile.last_evaluated_second
            elapsed_seconds = 0 if previous_second is None else max(0, now_second - int(previous_second))
            decay_needs(profile, elapsed_seconds=elapsed_seconds)
            source_room_id = getattr(getattr(profile.npc, "location", None), "id", None)
            decision = self.brain_cls().decide(profile)
            result = self.executor_cls().execute(profile.npc, decision.step)
            # A command may start/cancel an activity or update routing metadata
            # through a game-specific command handler. Preserve those writes
            # before this tick stores its generic audit fields.
            profile.refresh_from_db(fields=["current_activity_id", "metadata"])
            if result.ok:
                apply_effects(profile, decision.step.effects, source="action")
                self._record_cooldown(profile, decision.step)
                self._settle_commitments(profile.npc, decision.step.action_id, now_second)
            profile.current_goal = decision.goal
            profile.last_action = result.command or decision.step.command
            profile.last_error = "" if result.ok else result.message
            if result.activity_id:
                profile.current_activity_id = result.activity_id
            metadata = {**(profile.metadata or {}), "last_command": result.command, "last_action_id": decision.step.action_id}
            destination_room_id = getattr(getattr(profile.npc, "location", None), "id", None)
            if source_room_id is not None and destination_room_id != source_room_id:
                metadata["last_room_id"] = source_room_id
            profile.metadata = metadata
            profile.last_evaluated_second = now_second
            profile.save(
                update_fields=[
                    "current_goal",
                    "last_action",
                    "last_error",
                    "metadata",
                    "needs",
                    "cooldowns",
                    "current_activity_id",
                    "last_evaluated_second",
                    "updated_at",
                ]
            )
            return TickResult(profile, result.ok, result.message, command=result.command, goal=decision.goal)
        except Exception as err:
            profile.last_error = str(err)
            update_fields = ["last_error", "updated_at"]
            if now_second is not None:
                profile.last_evaluated_second = now_second
                update_fields.extend(["needs", "last_evaluated_second"])
            profile.save(update_fields=update_fields)
            return TickResult(profile, False, str(err))

    @staticmethod
    def _game_second() -> int:
        try:
            from activity.tools import tools as activity_tools

            return int(activity_tools.now_second())
        except Exception:
            return 0

    @staticmethod
    def _settle_commitments(npc, action_id: str, now_second: int) -> None:
        if not action_id:
            return
        try:
            from llmagent.rp.commitments import fulfill_for_action

            fulfill_for_action(npc=npc, action_id=action_id, now_second=now_second)
        except Exception:
            return

    def _sync_activity_state(self, profile: EasyNPCProfile) -> None:
        if not profile.current_activity_id:
            return
        try:
            from activity.tools import tools as activity_tools

            running_ids = {str(activity.id) for activity in activity_tools.running_for(profile.npc)}
        except Exception:
            return
        if str(profile.current_activity_id) in running_ids:
            return
        profile.current_activity_id = ""
        profile.save(update_fields=["current_activity_id", "updated_at"])

    def _record_cooldown(self, profile: EasyNPCProfile, step) -> None:
        if not step.action_id or not step.cooldown_seconds:
            return
        ticks = max(1, int(step.cooldown_seconds) // 60)
        cooldowns = dict(profile.cooldowns or {})
        cooldowns[step.action_id] = {"remaining_ticks": ticks}
        for action_id, data in list(cooldowns.items()):
            if action_id == step.action_id or not isinstance(data, dict):
                continue
            remaining = max(0, int(data.get("remaining_ticks", 0)) - 1)
            if remaining:
                cooldowns[action_id] = {**data, "remaining_ticks": remaining}
            else:
                cooldowns.pop(action_id, None)
        profile.cooldowns = cooldowns

    def _profiles(self, *, npc=None, limit: int) -> list[EasyNPCProfile]:
        if npc is not None:
            return [self._get_profile(npc)]
        return list(
            EasyNPCProfile.objects.filter(active=True)
            .select_related("npc")
            .order_by(F("last_evaluated_second").asc(nulls_first=True), "npc_id")[: max(1, int(limit))]
        )

    def _get_profile(self, npc) -> EasyNPCProfile:
        try:
            return EasyNPCProfile.objects.select_related("npc").get(npc=npc)
        except EasyNPCProfile.DoesNotExist:
            raise CrawlerBrainToolError(f"{npc.key} does not have a crawlerbrain profile.") from None

    def _normalize_directive(self, directive: dict[str, Any] | str, *, source: str) -> dict[str, Any]:
        if isinstance(directive, str):
            directive = {"kind": "command", "command": directive}
        if not isinstance(directive, dict):
            raise CrawlerBrainToolError("Directive must be a command string or dictionary.")
        command = str(directive.get("command") or "").strip()
        if not command:
            raise CrawlerBrainToolError("Directive command is required.")
        return {
            "kind": str(directive.get("kind") or "command"),
            "command": command,
            "priority": int(directive.get("priority", 100)),
            "expires_after_ticks": int(directive.get("expires_after_ticks", 3)),
            "source": str(directive.get("source") or source),
        }


tools = CrawlerBrainTools()
