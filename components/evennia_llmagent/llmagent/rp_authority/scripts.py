"""RP Authority: Frame heartbeat script (Stack layer).

Generic 120s heartbeat that advances beats for all active full_beat sessions.
Host games may extend this with game-specific tick logic.
"""

from __future__ import annotations

import logging

from evennia.scripts.scripts import DefaultScript

from django.utils import timezone

logger = logging.getLogger("rp_authority.heartbeat")


class RPFrameHeartbeatScript(DefaultScript):
    """Every 120s: find active full_beat ConversationSessions and auto-advance.

    - Due COLLECTING beats are locked, resolved and rendered with the generic
      no-op State Adapter.
    - Hosts with real state rules replace this Script typeclass and use their
      concrete adapter; the generic heartbeat never leaves a Beat half-locked.
    """

    def at_script_creation(self):
        self.key = "rp_frame_heartbeat"
        self.desc = "Auto-advance RP authority beats every 120s"
        self.interval = 120
        self.persistent = True

    def at_repeat(self):
        from django.db.models import Q
        from llmagent.models import ConversationSession, RPBeat
        from llmagent.rp_authority.state_adapter import StubStateAdapter
        from llmagent.rp_authority.types import (
            AuthorityMode,
            AuthorityProfile,
            BeatStatus,
            NarrativeProfile,
        )
        from llmagent.rp_authority.scheduler import (
            lock_beat,
            open_beat,
            render_emission,
            resolve_and_commit,
        )

        active_sessions = ConversationSession.objects.filter(
            status="active",
            authority_mode__in=(AuthorityMode.ACTIONS_ONLY.value, AuthorityMode.FULL_BEAT.value),
        )

        count = 0
        for session in active_sessions:
            try:
                beat = RPBeat.objects.filter(
                    session=session,
                    status=BeatStatus.COLLECTING.value,
                ).filter(
                    Q(deadline_at__isnull=True) | Q(deadline_at__lte=timezone.now())
                ).order_by("beat_index").first()

                if beat is None:
                    continue

                mode = AuthorityMode(session.authority_mode)
                profile = AuthorityProfile(authority_mode=mode)
                adapter = StubStateAdapter()
                lock_beat(beat.id)
                resolve_and_commit(beat.id, adapter, profile)
                render_emission(
                    beat.id,
                    renderer_prompt_fn=None,
                    state_adapter=adapter,
                    authority_profile=profile,
                    narrative_profile=NarrativeProfile(max_sentences=5),
                )
                open_beat(session.id, authority_profile=profile)
                count += 1

            except Exception:
                logger.exception("rp_frame_heartbeat: error advancing session #%s", session.id)

        if count:
            logger.info("rp_frame_heartbeat: committed %s beats", count)
