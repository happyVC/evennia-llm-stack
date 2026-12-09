"""Bridge dynamic RoleplayState into crawlerbrain's optional PolicyOverlay."""

from __future__ import annotations

from crawlerbrain.policy import EMPTY_POLICY_OVERLAY, PolicyOverlay
from llmagent.models import RoleplayState
from llmagent.rp.state import current_game_second


class RoleplayPolicyProvider:
    """Return soft action preferences without making crawlerbrain depend on llmagent."""

    def get_overlay(self, *, npc, profile, blackboard) -> PolicyOverlay:
        try:
            state = RoleplayState.objects.get(npc=npc)
        except RoleplayState.DoesNotExist:
            return EMPTY_POLICY_OVERLAY
        now_second = current_game_second()
        if state.intent_expires_second is not None and state.intent_expires_second <= now_second:
            return EMPTY_POLICY_OVERLAY
        return PolicyOverlay(
            preferred_tags=tuple(state.preferred_tags or ()),
            avoid_tags=tuple(state.avoid_tags or ()),
            attention_target_id=state.attention_target_id,
            expires_second=state.intent_expires_second,
            source_revision=state.revision,
        )
