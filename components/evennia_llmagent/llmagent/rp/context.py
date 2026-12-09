"""ContextEngine provider for dynamic LLMNPC roleplay direction."""

from __future__ import annotations

from llmagent.models import RoleplayState
from llmagent.rp.state import current_game_second
from llmstore.context import ContextBlock, ContextProvider


class RoleplayStateProvider(ContextProvider):
    """Render the short-lived intent that keeps an NPC coherent between calls."""

    provider_name = "roleplay_state"

    def collect(self, request, trace):
        try:
            state = RoleplayState.objects.select_related("attention_target").get(npc=request.character)
        except RoleplayState.DoesNotExist:
            return []
        if state.activation == RoleplayState.Activation.COLD:
            return []
        now_second = current_game_second()
        if state.intent_expires_second is not None and state.intent_expires_second <= now_second:
            return []
        lines = [f"Activation: {state.activation}", f"Revision: {state.revision}"]
        if state.scene_goal:
            lines.append(f"Scene goal: {state.scene_goal}")
        if state.stance:
            lines.append(f"Stance: {state.stance}")
        if state.attention_target:
            lines.append(f"Attention target: {state.attention_target.key} (id={state.attention_target_id})")
        if state.preferred_tags:
            lines.append(f"Preferred action tags: {', '.join(state.preferred_tags)}")
        if state.avoid_tags:
            lines.append(f"Avoid action tags: {', '.join(state.avoid_tags)}")
        if state.open_threads:
            lines.append("Open threads:")
            lines.extend(f"- {item}" for item in state.open_threads)
        if state.scene_summary:
            lines.append(f"Scene summary: {state.scene_summary}")
        if state.intent_expires_second is not None:
            lines.append(f"Intent expires at game second: {state.intent_expires_second}")
        return [
            ContextBlock(
                "roleplay_state",
                "Current roleplay direction",
                "\n".join(lines),
                provider=self.provider_name,
                score=state.revision,
            )
        ]


class CrawlerCapabilityProvider(ContextProvider):
    """Expose a compact allowlist of editable action capabilities to the RP envelope."""

    provider_name = "crawler_capabilities"

    def collect(self, request, trace):
        try:
            from crawlerbrain.actions.registry import get_registry

            actions = get_registry().all()[:24]
            body = "\n".join(f"- {action.id}: {action.label} [{', '.join(action.tags)}]" for action in actions)
        except Exception:
            return []
        return [
            ContextBlock(
                "crawler_capabilities",
                "Editable crawler capabilities",
                body,
                provider=self.provider_name,
            )
        ]
