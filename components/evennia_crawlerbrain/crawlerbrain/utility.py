from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .actions.registry import ActionRegistry, get_registry
from .actions.schema import ActionScore, ActionSpec, ResolvedAction
from .brain import ActionStep
from .needs import ensure_defaults, urgency
from .policy import EMPTY_POLICY_OVERLAY, PolicyOverlay


@dataclass(frozen=True, slots=True)
class UtilityChoice:
    action: ResolvedAction
    score: ActionScore
    scores: tuple[ActionScore, ...]


class UtilitySelector:
    def __init__(self, registry: ActionRegistry | None = None):
        self.registry = registry or get_registry()

    def choose(self, profile, blackboard, overlay: PolicyOverlay | None = None) -> UtilityChoice:
        ensure_defaults(profile)
        overlay = overlay or EMPTY_POLICY_OVERLAY
        scores = [self._score_action(profile, blackboard, action, overlay=overlay) for action in self.registry.all()]
        scores.sort(key=lambda item: (item.ok, item.score), reverse=True)
        viable = [score for score in scores if score.ok and score.score > 0]
        forced = [score for score in viable if score.action_id in set(overlay.forced_action_ids)]
        if forced:
            viable = forced
        if not viable:
            fallback = self.registry.get("idle.look")
            score = ActionScore(fallback.id, fallback.label, 0.01, True, "fallback", "look")
            return UtilityChoice(ResolvedAction(fallback), score, tuple(scores))
        score = viable[0]
        action = self.registry.get(score.action_id)
        return UtilityChoice(ResolvedAction(action, args=self._resolve_args(profile, blackboard, action)), score, tuple(scores))

    def to_step(self, choice: UtilityChoice, blackboard, profile=None) -> ActionStep:
        action = choice.action.spec
        execution = action.execution
        if execution.kind == "command":
            command = self._command_for(action, blackboard, profile=profile)
            return ActionStep(
                kind="command",
                command=command,
                reason=f"utility {choice.score.score:.2f}: {action.id}",
                action_id=action.id,
                effects=action.effects,
                cooldown_seconds=action.cooldown_seconds,
            )
        if execution.kind == "activity":
            return ActionStep(
                kind="activity",
                command=execution.activity_key,
                reason=f"utility {choice.score.score:.2f}: {action.id}",
                action_id=action.id,
                params=choice.action.args,
                effects=action.effects,
                cooldown_seconds=action.cooldown_seconds,
            )
        return ActionStep(
            kind=execution.kind,
            command=execution.command or execution.activity_key,
            reason=f"utility {choice.score.score:.2f}: {action.id}",
            action_id=action.id,
            params=choice.action.args,
            effects=action.effects,
            cooldown_seconds=action.cooldown_seconds,
        )

    def _score_action(self, profile, blackboard, action: ActionSpec, *, overlay: PolicyOverlay) -> ActionScore:
        if not blackboard.can_act:
            return ActionScore(action.id, action.label, 0.0, False, "actor cannot act")
        if action.id in set(overlay.blocked_action_ids):
            return ActionScore(action.id, action.label, 0.0, False, "blocked by policy overlay")
        if action.execution.kind == "activity" and self._has_running_activity(profile.npc):
            return ActionScore(action.id, action.label, 0.0, False, "actor already has a running activity")
        if action.execution.command == "$exit" and not blackboard.exits:
            return ActionScore(action.id, action.label, 0.0, False, "no exits")
        missing_affordances = self._missing_affordances(blackboard, action)
        if missing_affordances and action.scoring.require_affordance:
            return ActionScore(action.id, action.label, 0.0, False, f"missing affordance: {', '.join(missing_affordances)}")
        if not self._resolve_args(profile, blackboard, action, validate_only=True):
            return ActionScore(action.id, action.label, 0.0, False, "required params unresolved")

        weight = float((profile.action_weights or {}).get(action.id, 1.0))
        score = max(0.0, float(action.scoring.base)) * max(0.0, weight)
        need_factor = 1.0
        for need, factor in action.scoring.need_weights.items():
            need_factor += urgency(profile.needs or {}, need) * float(factor)
        trait_factor = 1.0
        for trait, factor in action.scoring.trait_weights.items():
            value = float((profile.traits or {}).get(trait, 0.5))
            trait_factor += (value - 0.5) * float(factor)
        affordance_factor = 1.0 + (0.2 * len(action.scoring.affordances) if not missing_affordances else 0.0)
        cooldown_factor = self._cooldown_factor(profile, action.id)
        action_tags = {tag.lower() for tag in action.tags}
        preferred_hits = sorted(action_tags.intersection(set(overlay.preferred_tags)))
        avoid_hits = sorted(action_tags.intersection(set(overlay.avoid_tags)))
        preference_factor = 1.0 + min(0.35, 0.15 * len(preferred_hits))
        avoidance_factor = max(0.35, 1.0 - min(0.55, 0.2 * len(avoid_hits)))
        policy_factor = max(0.0, min(5.0, float((overlay.action_multipliers or {}).get(action.id, 1.0))))
        score *= (
            max(0.0, need_factor)
            * max(0.05, trait_factor)
            * affordance_factor
            * cooldown_factor
            * preference_factor
            * avoidance_factor
            * policy_factor
        )
        score += overlay.priority_bias
        if action.execution.kind == "command":
            command = self._command_for(action, blackboard, profile=profile)
        else:
            command = action.execution.command or action.execution.activity_key
        reason = (
            f"base={action.scoring.base} weight={weight:.2f} need={need_factor:.2f} trait={trait_factor:.2f} "
            f"cooldown={cooldown_factor:.2f} preferred={','.join(preferred_hits) or 'none'} "
            f"avoid={','.join(avoid_hits) or 'none'} policy={policy_factor:.2f}"
        )
        return ActionScore(action.id, action.label, score, True, reason, command)

    def _resolve_args(self, profile, blackboard, action: ActionSpec, validate_only: bool = False) -> dict[str, Any]:
        args: dict[str, Any] = {}
        for param in action.params:
            if param.resolver in {"same_room", "same_room_or_known"}:
                value = self._find_same_room(blackboard, param.default)
            else:
                value = param.default
            if param.required and value is None:
                return {}
            if not validate_only:
                args[param.name] = value
        return {"ok": True} if validate_only else args

    def _find_same_room(self, blackboard, key: Any = None):
        location = blackboard.location
        if not location:
            return None
        contents = [
            obj
            for obj in location.contents
            if obj != blackboard.npc and getattr(obj, "destination", None) is None
        ]
        if key:
            lowered = str(key).lower()
            for obj in contents:
                if obj.key.lower() == lowered:
                    return obj
        return contents[0] if contents else None

    def _command_for(self, action: ActionSpec, blackboard, profile=None) -> str:
        command = action.execution.command
        if command == "$exit":
            metadata = getattr(profile, "metadata", None) or {}
            last_command = str(metadata.get("last_command", ""))
            last_room_id = metadata.get("last_room_id")
            preferred = [
                exit_info
                for exit_info in blackboard.exits
                if exit_info.key != last_command
                and getattr(exit_info.destination, "id", None) != last_room_id
            ]
            if preferred:
                return preferred[0].key
            for exit_info in blackboard.exits:
                if exit_info.key != last_command:
                    return exit_info.key
            return blackboard.exits[0].key if blackboard.exits else "look"
        return command or "look"

    def _missing_affordances(self, blackboard, action: ActionSpec) -> list[str]:
        if not action.scoring.affordances:
            return []
        room_affordances = set(getattr(getattr(blackboard.location, "db", None), "crawler_affordances", []) or [])
        return [affordance for affordance in action.scoring.affordances if affordance not in room_affordances]

    def _cooldown_factor(self, profile, action_id: str) -> float:
        cooldown = (profile.cooldowns or {}).get(action_id)
        if not cooldown:
            return 1.0
        try:
            remaining = max(0, int(cooldown.get("remaining_ticks", 0)))
        except (AttributeError, TypeError, ValueError):
            return 1.0
        return 0.25 if remaining > 0 else 1.0

    def _has_running_activity(self, npc) -> bool:
        try:
            from activity.tools import tools as activity_tools

            return bool(activity_tools.running_for(npc))
        except Exception:
            return False
