"""RP Authority: Beat lifecycle scheduler.

Orchestrates:
  COLLECTING → LOCKED → RESOLVING → FACTS_COMMITTED → RENDERING → COMMITTED

Integrates with ConversationSession and handles three authority modes.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from llmagent.models import (
    ConversationSession,
    RPBeat,
    RPProposal,
    RPResolution,
    RPAuthorityEmission,
)

from .types import (
    AuthorityMode,
    AuthorityProfile,
    BeatStatus,
    NarrativeProfile,
    ProposalStatus,
    ProposalSource,
    ProposalType,
    RPProposalIntent,
    RuntimeStateSnapshot,
)
from .state_adapter import RPStateAuthorityAdapter, StubStateAdapter
from .resolver import (
    ResolutionOutcome,
    resolve_beat,
    compute_result_hash,
    normalize_state_patch,
)
from .renderer import (
    AuthorityEmission,
    build_renderer_prompt,
    fallback_render,
    validate_emission,
    NarrativeProfile,
)
from .pacing import PacingDecision


# ---------------------------------------------------------------------------
# Beat lifecycle
# ---------------------------------------------------------------------------


@transaction.atomic
def open_beat(session_id: int, authority_profile: AuthorityProfile | None = None) -> RPBeat:
    """Return the collecting beat or open the next beat for a session."""
    session = ConversationSession.objects.select_for_update().get(id=session_id)
    if session.status != ConversationSession.Status.ACTIVE:
        raise ValueError(
            f"Session {session_id} is {session.status}, not active"
        )

    collecting = RPBeat.objects.filter(
        session=session,
        status=BeatStatus.COLLECTING.value,
    ).order_by("-beat_index").first()
    if collecting:
        return collecting
    if RPBeat.objects.filter(
        session=session,
        status__in=(
            BeatStatus.LOCKED.value,
            BeatStatus.RESOLVING.value,
            BeatStatus.FACTS_COMMITTED.value,
            BeatStatus.RENDERING.value,
        ),
    ).exists():
        raise ValueError(f"Session {session_id} already has an in-flight beat")

    # Count existing
    existing = RPBeat.objects.filter(session=session).count()
    beat_index = existing + 1

    mode = (authority_profile.authority_mode if authority_profile else
            AuthorityMode(session.authority_mode))

    beat = RPBeat.objects.create(
        session=session,
        beat_index=beat_index,
        status=BeatStatus.COLLECTING.value,
        authority_mode=mode.value,
        phase="turn",
        expected_revision=int(session.revision or 0),
        deadline_at=timezone.now()
        + timedelta(
            seconds=max(
                1.0,
                float(authority_profile.proposal_deadline_seconds)
                if authority_profile
                else 30.0,
            )
        ),
    )
    return beat


@transaction.atomic
def submit_proposal(
    beat: RPBeat,
    actor_id: int,
    intent: RPProposalIntent,
    *,
    source: str = "llm",
    raw_text: str = "",
    visibility: str = "public",
    idempotency_key: str = "",
) -> RPProposal:
    """Submit an actor proposal into a beat."""
    beat = RPBeat.objects.select_for_update().get(id=beat.id)
    if beat.status != BeatStatus.COLLECTING.value:
        raise ValueError(f"Beat {beat.id} is {beat.status}, not collecting")
    idempotency_key = str(idempotency_key or "").strip() or f"rp_prop_{uuid.uuid4().hex}"
    existing = RPProposal.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.beat_id != beat.id or existing.actor_id != int(actor_id):
            raise ValueError("idempotency key belongs to another proposal")
        return existing
    if not beat.session.participants.filter(
        object_id=actor_id,
        active=True,
    ).exists():
        raise ValueError(f"Actor {actor_id} is not an active participant in session {beat.session_id}")
    if RPProposal.objects.filter(beat=beat, actor_id=actor_id).exists():
        raise ValueError(f"Actor {actor_id} already submitted a proposal for beat {beat.id}")
    try:
        normalized_source = ProposalSource(source).value
    except ValueError:
        raise ValueError(f"Unsupported proposal source: {source}") from None
    if intent.action_id == "speech.say":
        proposal_type = ProposalType.SPEECH.value
    elif intent.action_id.startswith("reaction."):
        proposal_type = ProposalType.REACTION.value
    elif intent.action_id == "pass":
        proposal_type = ProposalType.PASS.value
    else:
        proposal_type = ProposalType.ACTION.value

    return RPProposal.objects.create(
        beat=beat,
        actor_id=actor_id,
        source=normalized_source,
        proposal_type=proposal_type,
        raw_text=raw_text,
        intent_envelope={
            "action_id": intent.action_id,
            "target_ids": intent.target_ids,
            "parameters": intent.parameters,
            "desired_outcome": intent.desired_outcome,
            "speech": intent.speech,
            "performance_notes": intent.performance_notes,
        },
        target_ids=intent.target_ids,
        expected_revision=beat.expected_revision,
        visibility=visibility,
        idempotency_key=idempotency_key,
    )


@transaction.atomic
def mark_proposal_request(
    beat_id: int,
    actor_id: int,
    state: str,
    *,
    error: str = "",
) -> RPBeat:
    """Persist the lifecycle of one asynchronous actor-proposal request."""

    normalized = str(state or "").strip().lower()
    allowed = {"pending", "completed", "fallback", "timed_out", "stale"}
    if normalized not in allowed:
        raise ValueError(f"Unsupported proposal request state: {state}")
    beat = RPBeat.objects.select_for_update().get(id=int(beat_id))
    metadata = dict(beat.metadata or {})
    requests = dict(metadata.get("proposal_requests") or {})
    key = str(int(actor_id))
    row = dict(requests.get(key) or {})
    row.update(
        {
            "actor_id": int(actor_id),
            "state": normalized,
            "updated_at": timezone.now().isoformat(),
        }
    )
    if normalized == "pending" and not row.get("requested_at"):
        row["requested_at"] = row["updated_at"]
    if error:
        row["error"] = str(error)[:2000]
    requests[key] = row
    metadata["proposal_requests"] = requests
    beat.metadata = metadata
    beat.save(update_fields=["metadata"])
    return beat


def pending_proposal_actor_ids(beat_or_id) -> list[int]:
    """Return actor ids whose proposal requests are still in flight."""

    beat = (
        beat_or_id
        if isinstance(beat_or_id, RPBeat)
        else RPBeat.objects.get(id=int(beat_or_id))
    )
    requests = dict((beat.metadata or {}).get("proposal_requests") or {})
    result = []
    for key, row in requests.items():
        if str((row or {}).get("state") or "") != "pending":
            continue
        try:
            result.append(int((row or {}).get("actor_id", key)))
        except (TypeError, ValueError):
            continue
    return sorted(set(result))


@transaction.atomic
def lock_beat(beat_id: int, pacing: PacingDecision | None = None) -> RPBeat:
    """Lock a beat for resolution."""
    beat = RPBeat.objects.select_for_update().get(id=beat_id)
    if beat.status != BeatStatus.COLLECTING.value:
        raise ValueError(f"Beat {beat_id} is {beat.status}, not collecting")
    pending_actor_ids = pending_proposal_actor_ids(beat)
    now = timezone.now()
    if pending_actor_ids and beat.deadline_at and beat.deadline_at > now:
        raise ValueError(
            f"Beat {beat_id} has pending proposal requests from actors "
            f"{pending_actor_ids} until {beat.deadline_at.isoformat()}"
        )
    if pending_actor_ids:
        metadata = dict(beat.metadata or {})
        requests = dict(metadata.get("proposal_requests") or {})
        for actor_id in pending_actor_ids:
            row = dict(requests.get(str(actor_id)) or {})
            row.update(
                {
                    "actor_id": actor_id,
                    "state": "timed_out",
                    "updated_at": now.isoformat(),
                }
            )
            requests[str(actor_id)] = row
        metadata["proposal_requests"] = requests
        beat.metadata = metadata
    beat.status = BeatStatus.LOCKED.value
    beat.locked_at = now
    beat.save(update_fields=["status", "locked_at", "metadata"])
    if pacing:
        beat.metadata["pacing"] = {
            "spotlights": pacing.spotlights,
            "narrative_density": pacing.narrative_density,
            "tension": pacing.tension,
        }
        beat.save(update_fields=["metadata"])
    return beat


@transaction.atomic
def resolve_and_commit(
    beat_id: int,
    state_adapter: RPStateAuthorityAdapter,
    authority_profile: AuthorityProfile,
    engine=None,
    seed: int | None = None,
) -> RPResolution:
    """Run resolver pipeline and commit results."""
    beat = RPBeat.objects.select_for_update().get(id=beat_id)
    if beat.status != BeatStatus.LOCKED.value:
        raise ValueError(f"Beat {beat_id} is {beat.status}, not locked")
    beat.status = BeatStatus.RESOLVING.value
    beat.save(update_fields=["status"])

    proposals = RPProposal.objects.filter(beat=beat, status=ProposalStatus.PENDING.value)
    proposals = list(proposals.select_for_update().order_by("created_at", "id"))
    participant_ids = list(
        beat.session.participants.filter(active=True).values_list("object_id", flat=True)
    )
    if not participant_ids:
        participant_ids = list({p.actor_id for p in proposals})

    snapshots_before = state_adapter.snapshot(
        beat.session_id, participant_ids, authority_profile
    )

    intents: list[tuple[int, RPProposalIntent]] = []
    pre_rejected: list[dict[str, Any]] = []
    for prop in proposals:
        env = prop.intent_envelope or {}
        intent = RPProposalIntent(
            action_id=env.get("action_id", ""),
            target_ids=env.get("target_ids", []),
            parameters=env.get("parameters", {}),
            desired_outcome=env.get("desired_outcome", ""),
            speech=env.get("speech", ""),
            performance_notes=env.get("performance_notes", ""),
        )
        snapshot = snapshots_before.get(prop.actor_id)
        violations = (
            state_adapter.validate_action(
                snapshot,
                intent.action_id,
                intent.parameters,
            )
            if snapshot
            else ["no_snapshot"]
        )
        if violations:
            pre_rejected.append(
                {
                    "actor_id": prop.actor_id,
                    "action_id": intent.action_id,
                    "reason": violations,
                }
            )
        else:
            intents.append((prop.actor_id, intent))
    outcome = resolve_beat(intents, snapshots_before, engine=engine, seed=seed)
    if pre_rejected:
        outcome = ResolutionOutcome(
            canonical_actions=outcome.canonical_actions,
            checks=outcome.checks,
            results=outcome.results,
            accepted_claims=outcome.accepted_claims,
            rejected_claims=pre_rejected + outcome.rejected_claims,
            state_patch=outcome.state_patch,
            resolver_id=outcome.resolver_id,
        )

    # Mark accepted/rejected
    accepted_ids = {c["actor_id"] for c in outcome.accepted_claims if "actor_id" in c}
    rejected_ids = {r["actor_id"] for r in outcome.rejected_claims if "actor_id" in r}
    for prop in proposals:
        if prop.actor_id in accepted_ids:
            prop.status = ProposalStatus.ACCEPTED.value
        elif prop.actor_id in rejected_ids:
            prop.status = ProposalStatus.REJECTED.value
        else:
            prop.status = ProposalStatus.ACCEPTED.value
        prop.save(update_fields=["status"])

    result_hash = compute_result_hash(outcome)
    applied_patches: list[dict[str, Any]] = []
    state_revisions = {
        actor_id: snapshot.revision
        for actor_id, snapshot in snapshots_before.items()
    }
    for index, operation in enumerate(normalize_state_patch(outcome.state_patch)):
        actor_id = int(operation["actor_id"])
        snapshot = snapshots_before.get(actor_id)
        if snapshot is None:
            raise ValueError(f"State patch references actor {actor_id} without a snapshot")
        changes = dict(operation["changes"])
        patch = {"actor_id": actor_id, **changes}
        current_revision = int(state_revisions.get(actor_id, snapshot.revision))
        if not state_adapter.validate_patch(current_revision, patch):
            raise ValueError(f"State adapter rejected patch for actor {actor_id}: {sorted(changes)}")
        new_revision = state_adapter.apply_patch(
            current_revision,
            patch,
            f"resolve_{beat.id}_{actor_id}_{index}",
        )
        if int(new_revision) < current_revision:
            raise ValueError(f"State revision moved backwards for actor {actor_id}")
        state_revisions[actor_id] = int(new_revision)
        applied_patches.append({"actor_id": actor_id, "changes": changes})

    snapshots_after = state_adapter.snapshot(
        beat.session_id, participant_ids, authority_profile
    )

    resolution = RPResolution.objects.create(
        beat=beat,
        snapshot_revision=max(
            (snapshot.revision for snapshot in snapshots_before.values()),
            default=0,
        ),
        resolver_id=outcome.resolver_id,
        canonical_actions=outcome.canonical_actions,
        checks=[
            {
                "check_id": r.check_id,
                "system": r.system,
                "dc": r.dc,
                "modifier": r.modifier,
                "natural_roll": r.natural_roll,
                "total": r.total,
                "degree": r.degree.value,
            }
            for r in outcome.results
        ],
        accepted_claims=outcome.accepted_claims,
        rejected_claims=outcome.rejected_claims,
        state_patch=applied_patches,
        snapshot_before=_snapshots_to_json(snapshots_before),
        snapshot_after=_snapshots_to_json(snapshots_after),
        state_revisions={str(key): value for key, value in state_revisions.items()},
        result_hash=result_hash,
    )

    beat.status = BeatStatus.FACTS_COMMITTED.value
    beat.resolved_at = timezone.now()
    beat.save(update_fields=["status", "resolved_at"])

    return resolution


@transaction.atomic
def render_emission(
    beat_id: int,
    renderer_prompt_fn,
    state_adapter: RPStateAuthorityAdapter,
    authority_profile: AuthorityProfile,
    narrative_profile: NarrativeProfile | None = None,
    recent_emissions: list[str] | None = None,
    profiles: dict[int, dict[str, Any]] | None = None,
    model_metadata: dict[str, Any] | None = None,
) -> RPAuthorityEmission:
    """Call the Narrative Renderer (LLM) or fallback, and commit emission."""
    beat = RPBeat.objects.select_for_update().get(id=beat_id)
    resolution = RPResolution.objects.filter(beat=beat).first()
    proposals = list(RPProposal.objects.filter(beat=beat).values(
        "id", "actor_id", "proposal_type", "intent_envelope", "raw_text", "status"
    ))

    if beat.status not in (BeatStatus.FACTS_COMMITTED.value, BeatStatus.RENDERING.value):
        raise ValueError(f"Beat {beat_id} is {beat.status}, not ready for rendering")

    beat.status = BeatStatus.RENDERING.value
    beat.save(update_fields=["status"])

    # Build prompts for renderer
    snapshots_before = _snapshots_from_json(
        resolution.snapshot_before if resolution else {}
    )
    snapshots_after = _snapshots_from_json(
        resolution.snapshot_after if resolution else {}
    )
    participant_ids = sorted(
        {p["actor_id"] for p in proposals}
        | set(snapshots_before)
        | set(snapshots_after)
    )
    if not snapshots_before:
        snapshots_before = state_adapter.snapshot(
            beat.session_id, participant_ids, authority_profile
        )
    if not snapshots_after:
        snapshots_after = state_adapter.snapshot(
            beat.session_id, participant_ids, authority_profile
        )

    # Gather opaque host-specific state for the read-only renderer prompt.
    detailed_states: dict[int, dict[str, Any]] = {}
    for pid in participant_ids:
        detailed = getattr(state_adapter, "detailed_state", None)
        if detailed:
            detailed_states[pid] = detailed(pid)
        else:
            detailed_states[pid] = {}

    narrative = narrative_profile or NarrativeProfile()

    outcome = ResolutionOutcome(
        canonical_actions=resolution.canonical_actions if resolution else [],
        checks=[],
        results=_check_results_from_json(resolution.checks if resolution else []),
        accepted_claims=resolution.accepted_claims if resolution else [],
        rejected_claims=resolution.rejected_claims if resolution else [],
        state_patch=resolution.state_patch if resolution else {},
        resolver_id=resolution.resolver_id if resolution else "",
    )

    # Try LLM renderer; fall back to template
    emission = None
    try:
        if renderer_prompt_fn:
            prompt = build_renderer_prompt(
                phase=beat.phase,
                beat_index=beat.beat_index,
                outcomes=outcome,
                proposals=_proposals_as_dicts(proposals),
                snapshots_before=snapshots_before,
                snapshots_after=snapshots_after,
                detailed_states=detailed_states,
                profiles=profiles or {},
                narrative_profile=narrative,
                recent_emissions=recent_emissions or [],
                authority_profile=authority_profile,
            )
            rendered = renderer_prompt_fn(prompt)
            if rendered:
                emission = AuthorityEmission(
                    history_text=rendered.get("history_text", ""),
                    included_proposal_ids=rendered.get("included_proposal_ids", []),
                    fact_refs=rendered.get("fact_refs", []),
                    next_focus_actor_ids=rendered.get("next_focus_actor_ids", []),
                    rendered_by="llm",
                    state_patch=rendered.get("state_patch", []),
                )
    except Exception as err:
        renderer_error = str(err)
    else:
        renderer_error = ""

    used_deterministic_fallback = emission is None
    if used_deterministic_fallback:
        emission = fallback_render(outcome, _proposals_as_dicts(proposals), narrative)

    # Validate
    violations = validate_emission(
        emission,
        outcome,
        snapshots_before,
        allowed_proposal_ids={int(proposal["id"]) for proposal in proposals},
    )
    if violations:
        emission = fallback_render(outcome, _proposals_as_dicts(proposals), narrative)
        validation_stage = "fallback_after_violation"
    elif renderer_error:
        validation_stage = "fallback_after_error"
    elif used_deterministic_fallback:
        validation_stage = "deterministic_fallback"
    else:
        validation_stage = "passed"

    db_emission = RPAuthorityEmission.objects.create(
        beat=beat,
        history_text=emission.history_text,
        accepted_proposal_ids=emission.included_proposal_ids,
        state_patch=resolution.state_patch if resolution else [],
        resolution=resolution,
        state_revision=max(
            (int(value) for value in (resolution.state_revisions or {}).values()),
            default=0,
        ) if resolution else 0,
        renderer_model=emission.rendered_by,
        model_metadata=dict(model_metadata or {}),
        validation_stage=validation_stage,
        public_state_summary={
            "violations": violations,
            "renderer_error": renderer_error,
        },
    )
    _record_authority_event(db_emission)

    beat.status = BeatStatus.COMMITTED.value
    beat.committed_at = timezone.now()
    beat.save(update_fields=["status", "committed_at"])

    return db_emission


def prepare_renderer_prompt(
    beat_id: int,
    *,
    state_adapter: RPStateAuthorityAdapter,
    authority_profile: AuthorityProfile,
    narrative_profile: NarrativeProfile | None = None,
    recent_emissions: list[str] | None = None,
    profiles: dict[int, dict[str, Any]] | None = None,
) -> str:
    """Build a renderer prompt from persisted, already committed facts."""

    beat = RPBeat.objects.get(id=int(beat_id))
    resolution = RPResolution.objects.get(beat=beat)
    proposals = list(
        RPProposal.objects.filter(beat=beat).values(
            "id",
            "actor_id",
            "proposal_type",
            "intent_envelope",
            "raw_text",
            "status",
        )
    )
    snapshots_before = _snapshots_from_json(resolution.snapshot_before)
    snapshots_after = _snapshots_from_json(resolution.snapshot_after)
    participant_ids = sorted(set(snapshots_after) | {p["actor_id"] for p in proposals})
    detailed_states = {
        actor_id: state_adapter.detailed_state(actor_id)
        for actor_id in participant_ids
    }
    outcome = ResolutionOutcome(
        canonical_actions=resolution.canonical_actions or [],
        results=_check_results_from_json(resolution.checks or []),
        accepted_claims=resolution.accepted_claims or [],
        rejected_claims=resolution.rejected_claims or [],
        state_patch=resolution.state_patch or [],
        resolver_id=resolution.resolver_id,
    )
    return build_renderer_prompt(
        phase=beat.phase,
        beat_index=beat.beat_index,
        outcomes=outcome,
        proposals=_proposals_as_dicts(proposals),
        snapshots_before=snapshots_before,
        snapshots_after=snapshots_after,
        detailed_states=detailed_states,
        profiles=profiles or {},
        narrative_profile=narrative_profile or NarrativeProfile(),
        recent_emissions=recent_emissions or [],
        authority_profile=authority_profile,
    )


# ---------------------------------------------------------------------------
# Mode-switching helpers
# ---------------------------------------------------------------------------


def set_authority_mode(session_id: int, mode: AuthorityMode) -> ConversationSession:
    with transaction.atomic():
        session = ConversationSession.objects.select_for_update().get(id=session_id)
        session.authority_mode = mode.value
        session.save(update_fields=["authority_mode"])
    return session


def mode_for_session(session: ConversationSession, default: AuthorityMode | None = None) -> AuthorityMode:
    try:
        return AuthorityMode(session.authority_mode)
    except (ValueError, AttributeError):
        return default or AuthorityMode.FREE


def should_use_beat_pipeline(session: ConversationSession) -> bool:
    """True if this session should route proposals through RPBeat pipeline."""
    mode = mode_for_session(session)
    return mode in (AuthorityMode.ACTIONS_ONLY, AuthorityMode.FULL_BEAT)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _proposals_as_dicts(proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for p in proposals:
        env = p.get("intent_envelope") or {}
        result.append({
            "id": p.get("id"),
            "actor_id": p.get("actor_id"),
            "proposal_type": p.get("proposal_type"),
            "action_id": env.get("action_id", ""),
            "speech": env.get("speech", ""),
            "performance_notes": env.get("performance_notes", ""),
            "desired_outcome": env.get("desired_outcome", ""),
            "accepted": p.get("status") == "accepted",
            "status": p.get("status"),
        })
    return result


def _snapshots_to_json(
    snapshots: dict[int, RuntimeStateSnapshot],
) -> dict[str, dict[str, Any]]:
    return {str(actor_id): asdict(snapshot) for actor_id, snapshot in snapshots.items()}


def _snapshots_from_json(
    values: dict[str, dict[str, Any]],
) -> dict[int, RuntimeStateSnapshot]:
    result = {}
    for raw_actor_id, value in (values or {}).items():
        if not isinstance(value, dict):
            continue
        try:
            actor_id = int(raw_actor_id)
            result[actor_id] = RuntimeStateSnapshot(**value)
        except (TypeError, ValueError):
            continue
    return result


def _check_results_from_json(values: list[dict[str, Any]]):
    from .types import CheckDegree, CheckResult

    results = []
    for value in values or []:
        try:
            results.append(
                CheckResult(
                    check_id=str(value.get("check_id") or ""),
                    system=str(value.get("system") or "d20"),
                    dc=int(value.get("dc", 0)),
                    modifier=int(value.get("modifier", 0)),
                    natural_roll=int(value.get("natural_roll", 0)),
                    total=int(value.get("total", 0)),
                    degree=CheckDegree(str(value.get("degree"))),
                )
            )
        except (TypeError, ValueError):
            continue
    return results


def _record_authority_event(emission: RPAuthorityEmission) -> None:
    """Write committed authority history to the shared event stream."""

    try:
        from activity.tools import tools as activity_tools

        session = emission.beat.session
        target = (
            session.participants.filter(active=True)
            .exclude(object_id=session.initiator_id)
            .select_related("object")
            .first()
        )
        event = activity_tools.create_event(
            event_type="rp_authority_frame",
            body=emission.history_text,
            actor=session.initiator,
            target=target.object if target else None,
            location=session.location,
            metadata={
                "schema": "llmagent.rp_authority.event.v1",
                "conversation_session_id": session.id,
                "beat_id": emission.beat_id,
                "beat_index": emission.beat.beat_index,
                "resolution_id": emission.resolution_id,
            },
            broadcast=False,
        )
        emission.activity_event_ids = [event.id]
        emission.save(update_fields=["activity_event_ids"])
        if emission.resolution_id:
            emission.resolution.activity_event_ids = [event.id]
            emission.resolution.save(update_fields=["activity_event_ids"])
    except Exception:
        # Event projection must not roll back already committed authority facts.
        return
