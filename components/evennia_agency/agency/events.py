from __future__ import annotations

from .facade import facade


def handle_activity_event(event):
    metadata = dict(getattr(event, "metadata", None) or {})
    decision_id = metadata.get("agency_decision_id")
    if not decision_id:
        return None
    event_type = str(getattr(event, "event_type", "") or "").lower()
    if "cancel" in event_type or "interrupt" in event_type:
        status = "interrupted"
    elif "fail" in event_type:
        status = "failed"
    else:
        status = "succeeded"
    return facade.record_outcome(
        decision_id=decision_id,
        status=status,
        reason_code=event_type or "activity_event",
        detail=str(getattr(event, "body", "") or ""),
        activity_event_id=event.id,
    )
