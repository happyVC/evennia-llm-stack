from __future__ import annotations

from evennia.objects.models import ObjectDB

from .facade import facade


def handle_scene_outcomes(outcomes):
    """Consume only actor-scoped Scene outcomes, never canonical facts or other Receipts."""

    recorded = []
    for value in outcomes:
        outcome = dict(value or {})
        if outcome.get("status") == "closed":
            continue
        actor_id = outcome.get("actor_id")
        if not actor_id:
            continue
        npc = ObjectDB.objects.filter(id=int(actor_id)).first()
        if npc is None:
            continue
        target_ids = list(outcome.get("target_ids") or [])
        target = (
            ObjectDB.objects.filter(id=int(target_ids[0])).first()
            if target_ids
            else None
        )
        scene_id = outcome.get("scene_id")
        beat_id = outcome.get("beat_id")
        input_id = outcome.get("input_id")
        key = (
            f"agency:scene:{scene_id}:beat:{beat_id or 0}:"
            f"input:{input_id or 0}:actor:{actor_id}:"
            f"status:{outcome.get('status')}"
        )
        row = facade.record_external_outcome(
            npc=npc,
            idempotency_key=key,
            status=outcome.get("status"),
            reason_code=outcome.get("reason_code") or "scene_outcome",
            detail=(
                f"Scene #{scene_id} Beat #{beat_id or '-'} "
                f"returned {outcome.get('status')}."
            ),
            source="scene",
            action_id=outcome.get("action_id") or "",
            target=target,
            speech=outcome.get("speech") or "",
            metadata={
                "scene_id": scene_id,
                "beat_id": beat_id,
                "input_id": input_id,
                "fact_ids": list(outcome.get("fact_ids") or []),
            },
        )
        if row is not None:
            recorded.append(row)
    return tuple(recorded)
