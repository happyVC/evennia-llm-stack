"""Deterministic commitment lifecycle; LLM output may propose, never settle outcomes."""

from __future__ import annotations

from importlib import import_module

from django.conf import settings
from django.db import transaction

from llmagent.models import RPCommitment
from llmagent.rp.state import current_game_second


class CommitmentError(ValueError):
    pass


def create_commitment(
    *,
    npc,
    action_id: str,
    summary: str,
    target=None,
    earliest_second: int | None = None,
    due_second: int | None = None,
    priority: int = 70,
    hard_anchor: bool = False,
    interruptible: bool = True,
    source_revision: int = 0,
    metadata: dict | None = None,
) -> RPCommitment:
    action_id = str(action_id or "").strip()
    summary = str(summary or "").strip()
    if not action_id or not summary:
        raise CommitmentError("Commitment action_id and summary are required.")
    if len(action_id) > 96 or len(summary) > 320:
        raise CommitmentError("Commitment action_id or summary is too long.")
    now = current_game_second()
    earliest = now if earliest_second is None else max(0, int(earliest_second))
    due = int(due_second) if due_second is not None else None
    if due is not None and due < earliest:
        raise CommitmentError("Commitment due_second cannot be before earliest_second.")
    return RPCommitment.objects.create(
        npc=npc,
        target=target,
        action_id=action_id,
        summary=summary,
        earliest_second=earliest,
        due_second=due,
        priority=max(1, min(100, int(priority))),
        hard_anchor=bool(hard_anchor),
        interruptible=bool(interruptible),
        source_revision=max(0, int(source_revision)),
        metadata=metadata or {},
    )


def active_for(npc, *, now_second: int | None = None) -> list[RPCommitment]:
    now = current_game_second() if now_second is None else int(now_second)
    expire_overdue(npc=npc, now_second=now)
    return list(
        RPCommitment.objects.filter(
            npc=npc,
            status__in=[RPCommitment.Status.PENDING, RPCommitment.Status.ACTIVE],
            earliest_second__lte=now,
        ).order_by("-hard_anchor", "-priority", "due_second", "created_at")
    )


def expire_overdue(*, npc=None, now_second: int | None = None) -> int:
    now = current_game_second() if now_second is None else int(now_second)
    query = RPCommitment.objects.filter(
        status__in=[RPCommitment.Status.PENDING, RPCommitment.Status.ACTIVE],
        due_second__isnull=False,
        due_second__lt=now,
    )
    if npc is not None:
        query = query.filter(npc=npc)
    commitments = list(query.select_related("npc", "target"))
    for commitment in commitments:
        _settle(commitment, fulfilled=False, now_second=now, reason="deadline missed")
    return len(commitments)


def fulfill_for_action(*, npc, action_id: str, now_second: int | None = None) -> list[RPCommitment]:
    now = current_game_second() if now_second is None else int(now_second)
    candidates = RPCommitment.objects.filter(
        npc=npc,
        action_id=action_id,
        status__in=[RPCommitment.Status.PENDING, RPCommitment.Status.ACTIVE],
        earliest_second__lte=now,
    ).select_related("npc", "target")
    settled = []
    for commitment in candidates:
        _settle(commitment, fulfilled=True, now_second=now, reason="matching action executed")
        settled.append(commitment)
    return settled


def _settle(commitment: RPCommitment, *, fulfilled: bool, now_second: int, reason: str) -> None:
    with transaction.atomic():
        commitment = RPCommitment.objects.select_for_update().select_related("npc", "target").get(id=commitment.id)
        if commitment.status not in {RPCommitment.Status.PENDING, RPCommitment.Status.ACTIVE}:
            return
        commitment.status = RPCommitment.Status.FULFILLED if fulfilled else RPCommitment.Status.BROKEN
        if fulfilled:
            commitment.fulfilled_second = now_second
        else:
            commitment.broken_second = now_second
        commitment.save(update_fields=["status", "fulfilled_second", "broken_second", "updated_at"])
    _emit_outcome(commitment, fulfilled=fulfilled, now_second=now_second, reason=reason)


def _emit_outcome(commitment: RPCommitment, *, fulfilled: bool, now_second: int, reason: str) -> None:
    from activity.tools import tools as activity_tools

    event_type = "commitment_fulfilled" if fulfilled else "commitment_broken"
    activity_tools.create_event(
        event_type=event_type,
        receiver=commitment.target,
        actor=commitment.npc,
        target=commitment.target,
        location=getattr(commitment.npc, "location", None),
        body=f"{commitment.npc.key} {'kept' if fulfilled else 'missed'} a commitment: {commitment.summary}.",
        metadata={"commitment_id": commitment.id, "reason": reason, "llm_generated": False},
        broadcast=False,
    )
    if commitment.target is None:
        return
    dotted = str(getattr(settings, "LLMAGENT_COMMITMENT_OUTCOME_HOOK", "") or "").strip()
    if not dotted:
        return
    try:
        module_name, attribute = dotted.rsplit(".", 1)
        callback = getattr(import_module(module_name), attribute)
        callback(commitment=commitment, fulfilled=fulfilled)
    except Exception:
        # Optional host hooks never invalidate the authoritative factual outcome.
        return
