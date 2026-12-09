from __future__ import annotations

from dataclasses import dataclass
from typing import Any


SAFE_DIRECTIVE_COMMANDS = {"look", "say", "train", "wait"}
IMMOBILE_STATUSES = {"sitting", "lying down", "eating", "working", "unconscious"}


class CrawlerBrainError(ValueError):
    """Raised when crawlerbrain cannot safely perform requested work."""


@dataclass(frozen=True, slots=True)
class ExitInfo:
    key: str
    destination: object | None


@dataclass(frozen=True, slots=True)
class Blackboard:
    npc: object
    location: object | None
    exits: tuple[ExitInfo, ...]
    status_tags: tuple[str, ...]
    in_combat: bool
    skill_training: str

    @property
    def can_act(self) -> bool:
        return bool(self.location) and not self.in_combat and not set(self.status_tags).intersection(IMMOBILE_STATUSES)


@dataclass(frozen=True, slots=True)
class ActionStep:
    kind: str
    command: str
    reason: str
    action_id: str = ""
    params: dict[str, Any] | None = None
    effects: dict[str, float] | None = None
    cooldown_seconds: int = 0


@dataclass(frozen=True, slots=True)
class CrawlerDecision:
    goal: str
    step: ActionStep
    source: str = "crawler"


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    ok: bool
    message: str
    command: str = ""
    activity_id: str = ""


class BlackboardBuilder:
    def build(self, npc) -> Blackboard:
        location = getattr(npc, "location", None)
        exits = []
        if location:
            try:
                exit_objs = location.contents_get(content_type="exit")
            except Exception:
                exit_objs = [obj for obj in location.contents if getattr(obj, "destination", None)]
            exits = []
            for exit_obj in exit_objs:
                destination = getattr(exit_obj, "destination", None)
                if destination is None:
                    continue
                try:
                    if bool(exit_obj.attributes.get("crawler_exclude", default=False)):
                        continue
                except Exception:
                    pass
                try:
                    if not exit_obj.access(npc, "traverse"):
                        continue
                except Exception:
                    continue
                exits.append(ExitInfo(key=exit_obj.key, destination=destination))
        try:
            status_tags = tuple(npc.tags.get(category="status", return_list=True) or [])
        except Exception:
            status_tags = ()
        return Blackboard(
            npc=npc,
            location=location,
            exits=tuple(sorted(exits, key=lambda item: item.key.lower())),
            status_tags=status_tags,
            in_combat=bool(getattr(npc, "in_combat", False)),
            skill_training=str(getattr(getattr(location, "db", None), "skill_training", "") or "") if location else "",
        )


class CrawlerBrain:
    """Utility + tiny planner brain for easyNPCs."""

    def decide(self, profile) -> CrawlerDecision:
        blackboard = BlackboardBuilder().build(profile.npc)
        if not profile.active:
            raise CrawlerBrainError("Crawlerbrain profile is inactive.")
        if not blackboard.can_act:
            raise CrawlerBrainError("NPC cannot act while missing a location, in combat, or immobile.")

        directive = self._pop_pinned_directive(profile)
        if directive:
            return CrawlerDecision(goal="pinned", step=self._directive_to_step(directive), source=directive.get("source") or "llm")

        planned = PlanResolver().current(profile, blackboard)
        if planned:
            return planned

        explicit_goal = self._explicit_goal(profile)
        if explicit_goal:
            step = Planner().plan(goal=explicit_goal, profile=profile, blackboard=blackboard)
            return CrawlerDecision(goal=explicit_goal["goal"], step=step)

        try:
            from .policy import overlay_for
            from .utility import UtilitySelector

            overlay = overlay_for(profile.npc, profile, blackboard)
            choice = UtilitySelector().choose(profile, blackboard, overlay=overlay)
            profile.last_scores = [score.as_dict() for score in choice.scores[:8]]
            profile.save(update_fields=["last_scores", "updated_at"])
            return CrawlerDecision(goal=choice.score.action_id, step=UtilitySelector().to_step(choice, blackboard, profile=profile))
        except Exception:
            pass

        goal = self._select_goal(profile, blackboard)
        step = Planner().plan(goal=goal, profile=profile, blackboard=blackboard)
        return CrawlerDecision(goal=goal["goal"], step=step)

    def _explicit_goal(self, profile) -> dict[str, Any] | None:
        goals = [goal for goal in (profile.goal_stack or []) if isinstance(goal, dict)]
        if not goals:
            return None
        goals.sort(key=lambda goal: -int(goal.get("priority", 0)))
        return goals[0]

    def _pop_pinned_directive(self, profile) -> dict[str, Any] | None:
        directives = [item for item in (profile.pinned_directives or []) if isinstance(item, dict)]
        if not directives:
            return None
        directives.sort(key=lambda item: -int(item.get("priority", 0)))
        directive = directives[0]
        remaining = []
        removed = False
        for item in profile.pinned_directives:
            if item is directive and not removed:
                removed = True
                continue
            if isinstance(item, dict) and item.get("expires_after_ticks") is not None:
                item = dict(item)
                item["expires_after_ticks"] = int(item.get("expires_after_ticks") or 0) - 1
                if item["expires_after_ticks"] <= 0:
                    continue
            remaining.append(item)
        profile.pinned_directives = remaining
        profile.save(update_fields=["pinned_directives", "updated_at"])
        return directive

    def _directive_to_step(self, directive: dict[str, Any]) -> ActionStep:
        kind = str(directive.get("kind") or "command").strip().lower()
        command = str(directive.get("command") or "").strip()
        if kind != "command" or not command:
            raise CrawlerBrainError("Pinned directive must be a command directive.")
        if not is_safe_command(command):
            raise CrawlerBrainError(f"Unsafe crawlerbrain command: {command}")
        return ActionStep(kind="command", command=command, reason="pinned directive")

    def _select_goal(self, profile, blackboard: Blackboard) -> dict[str, Any]:
        candidates = []
        for goal in profile.goal_stack or []:
            if isinstance(goal, dict):
                candidates.append(goal)
        if profile.behavior == "wanderer":
            candidates.append({"goal": "wander", "priority": 20})
        if profile.behavior == "trainee":
            candidates.append({"goal": "train_skill", "priority": 30, "metadata": {"skill": blackboard.skill_training or "unarmed"}})
        candidates.append({"goal": "idle", "priority": 1})
        candidates.sort(key=lambda goal: -int(goal.get("priority", 0)))
        return candidates[0]


class Planner:
    def plan(self, *, goal: dict[str, Any], profile, blackboard: Blackboard) -> ActionStep:
        goal_key = str(goal.get("goal") or goal.get("key") or "").strip().lower()
        metadata = goal.get("metadata") if isinstance(goal.get("metadata"), dict) else {}
        if goal_key == "train_skill":
            return self._plan_train(metadata, blackboard)
        if goal_key == "wander":
            return self._plan_wander(profile, blackboard)
        return ActionStep(kind="command", command="look", reason="idle")

    def _plan_wander(self, profile, blackboard: Blackboard) -> ActionStep:
        if not blackboard.exits:
            return ActionStep(kind="command", command="look", reason="wander fallback: no exits")
        last_command = (profile.metadata or {}).get("last_command", "")
        for exit_info in blackboard.exits:
            if exit_info.key != last_command:
                return ActionStep(kind="command", command=exit_info.key, reason="wander")
        return ActionStep(kind="command", command=blackboard.exits[0].key, reason="wander")

    def _plan_train(self, metadata: dict[str, Any], blackboard: Blackboard) -> ActionStep:
        skill = str(metadata.get("skill") or "unarmed").strip().lower()
        if blackboard.skill_training.lower() == skill:
            return ActionStep(kind="command", command="train 1", reason=f"train {skill}")
        for exit_info in blackboard.exits:
            destination = exit_info.destination
            dest_skill = str(getattr(getattr(destination, "db", None), "skill_training", "") or "").lower()
            if dest_skill == skill:
                return ActionStep(kind="command", command=exit_info.key, reason=f"go train {skill}")
        return ActionStep(kind="command", command="look", reason=f"train fallback: no adjacent {skill} trainer")


class PlanResolver:
    """Resolve bounded plan entries against the same ActionSpec registry as utility AI."""

    def current(self, profile, blackboard: Blackboard) -> CrawlerDecision | None:
        now = self._now_second()
        commitment = self._commitment(profile, blackboard, now)
        if commitment:
            return commitment
        entries = [entry for entry in (profile.daily_plan or []) if isinstance(entry, dict)]
        eligible = []
        for entry in entries:
            earliest = int(entry.get("earliest_second", 0) or 0)
            due = entry.get("due_second")
            if now < earliest or (due is not None and now > int(due)):
                continue
            eligible.append(entry)
        if not eligible:
            return None
        eligible.sort(
            key=lambda item: (
                bool(item.get("hard_anchor", False)),
                int(item.get("priority", 0)),
                -(int(item.get("due_second", 2_147_483_647) or 2_147_483_647)),
            ),
            reverse=True,
        )
        return self._entry_to_decision(profile, blackboard, eligible[0], source="plan")

    def _commitment(self, profile, blackboard: Blackboard, now: int) -> CrawlerDecision | None:
        try:
            from llmagent.rp.commitments import active_for

            commitments = active_for(profile.npc, now_second=now)
        except Exception:
            return None
        for commitment in commitments:
            entry = {
                "action_id": commitment.action_id,
                "priority": commitment.priority,
                "hard_anchor": commitment.hard_anchor,
                "note": commitment.summary,
            }
            decision = self._entry_to_decision(profile, blackboard, entry, source="commitment")
            if decision:
                return decision
        return None

    def _entry_to_decision(self, profile, blackboard: Blackboard, entry: dict[str, Any], *, source: str) -> CrawlerDecision | None:
        action_id = str(entry.get("action_id") or "").strip()
        if not action_id:
            return None
        try:
            from .actions.registry import get_registry
            from .actions.schema import ResolvedAction
            from .policy import EMPTY_POLICY_OVERLAY
            from .utility import UtilityChoice, UtilitySelector

            action = get_registry().get(action_id)
            selector = UtilitySelector()
            # The plan decides *which* capability to attempt; availability and safe command
            # rendering still come from the central action registry.
            score = selector._score_action(profile, blackboard, action, overlay=EMPTY_POLICY_OVERLAY)
            if not score.ok:
                return None
            step = selector.to_step(
                UtilityChoice(action=ResolvedAction(action), score=score, scores=(score,)), blackboard, profile=profile
            )
            note = str(entry.get("note") or entry.get("reason") or action_id)
            return CrawlerDecision(
                goal=action_id,
                step=ActionStep(
                    kind=step.kind,
                    command=step.command,
                    reason=f"{source}: {note}",
                    action_id=step.action_id,
                    params=step.params,
                    effects=step.effects,
                    cooldown_seconds=step.cooldown_seconds,
                ),
                source=source,
            )
        except Exception:
            return None

    @staticmethod
    def _now_second() -> int:
        try:
            from activity.tools import tools as activity_tools

            return int(activity_tools.now_second())
        except Exception:
            return 0


class Executor:
    def execute(self, npc, step: ActionStep) -> ExecutionResult:
        if step.kind == "activity":
            return self._execute_activity(npc, step)
        if step.kind != "command":
            return self._execute_custom(npc, step)
        if step.command == "wait":
            return ExecutionResult(True, "wait", command="wait")
        if not is_safe_command(step.command):
            return ExecutionResult(False, f"Unsafe command rejected: {step.command}", command=step.command)
        before = getattr(getattr(npc, "location", None), "id", None)
        npc.execute_cmd(step.command)
        after = getattr(getattr(npc, "location", None), "id", None)
        if before != after:
            return ExecutionResult(True, f"moved via {step.command}", command=step.command)
        return ExecutionResult(True, f"executed {step.command}", command=step.command)

    def _execute_activity(self, npc, step: ActionStep) -> ExecutionResult:
        try:
            from activity.tools import tools as activity_tools

            params = step.params or {}
            metadata = dict(params.get("metadata") or {})
            note = params.get("note")
            if note:
                metadata["note"] = str(note)
            result = activity_tools.start_activity(
                actor=npc,
                activity_key=step.command,
                target=params.get("target"),
                metadata=metadata,
            )
        except Exception as err:
            return ExecutionResult(False, str(err), command=f"activity:{step.command}")
        return ExecutionResult(
            result.ok,
            result.message,
            command=f"activity:{step.command}",
            activity_id=str(result.activity.id) if result.activity else "",
        )

    def _execute_custom(self, npc, step: ActionStep) -> ExecutionResult:
        try:
            from .execution import get_execution_handler

            handler = get_execution_handler(step.kind)
            result = handler.execute(npc=npc, step=step)
        except Exception as err:
            return ExecutionResult(False, str(err), command=f"{step.kind}:{step.command}")
        if not isinstance(result, ExecutionResult):
            return ExecutionResult(
                False,
                f"Execution handler for {step.kind} returned an invalid result.",
                command=f"{step.kind}:{step.command}",
            )
        return result


def is_safe_command(command: str) -> bool:
    command = (command or "").strip()
    if not command:
        return False
    lowered = command.lower()
    if lowered in {"look", "l", "wait"}:
        return True
    if lowered.startswith("say ") and len(command) <= 200:
        return True
    if lowered == "train 1":
        return True
    if " " not in command and len(command) <= 64:
        return True
    return False
