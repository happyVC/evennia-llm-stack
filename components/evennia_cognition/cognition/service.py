"""Versioned task lifecycle using Stack requests, Agency goals and LLMStore entries."""
import hashlib
from copy import deepcopy
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from agency.facade import facade as agency
from agency.models import AgencyProfile
from agency.types import GoalTruth
from llmagent.models import MemoryGenerationRequest, MemoryEvidenceCursor
from llmstore.models import LLMStore
from llmstore.services import create_entry
from cognition.models import Plan
from cognition.context import Request, policies, assemble, model_context
from cognition.engines import Engines, adapter

SOURCE = "cognition"


@transaction.atomic
def enqueue(npc, *, kind, source_ref, cutoff_tick, followup=None, host_snapshot=None):
    if not getattr(settings, 'COGNITION_ENABLED', False):
        raise ValueError('Cognition is disabled; configure a host adapter before enabling it')
    if type(cutoff_tick) is not int or cutoff_tick < 0 or not source_ref:
        raise ValueError('A non-negative host cutoff tick and stable source reference are required')
    fresh_background = host_snapshot is None
    if kind not in {"plan", "reflect", "consolidate"}:
        raise ValueError("Unsupported cognition task")
    existing = MemoryGenerationRequest.objects.filter(npc=npc, source=SOURCE, source_ref=source_ref).first()
    if existing and not existing.metadata.get("queue_error"):
        return existing
    host = adapter()
    profile, plan = host.ensure(npc)
    if host_snapshot is None and existing:
        host_snapshot = existing.metadata.get("host_snapshot")
    if host_snapshot is None:
        probe = Request(npc.id, kind, cutoff_tick)
        host_snapshot = {"revision": host.revision(npc),
            "entries": Engines(npc).freeze(probe, ("persona", "self", "scene"))}
    cursor, _ = MemoryEvidenceCursor.objects.get_or_create(npc=npc, stream_key=host.evidence_source)
    evidence = host.evidence(npc, after=cursor.last_committed_event_id, cutoff_tick=cutoff_tick)
    query = profile.goal_text + " " + " ".join(e["text"] for e in evidence)
    # Follow-up batches/reflections reuse the original catalogue as well as the
    # original world snapshot; current time must not rewrite historical options.
    host_snapshot = deepcopy(host_snapshot)
    if "plan_choices" not in host_snapshot:
        host_snapshot["plan_choices"] = host.plan_choices(npc)
    choices = tuple(host_snapshot["plan_choices"])
    request = Request(npc.id, kind, cutoff_tick, query=query,
                      choices=choices, evidence=tuple(evidence), snapshot=host_snapshot["entries"])
    engines = Engines(npc)
    if "background" not in host_snapshot["entries"]:
        # Freeze even for consolidate: its later reflection must keep this version.
        host_snapshot["entries"]["background"] = (
            engines.freeze(request, ("background",))["background"] if fresh_background else [])
    frozen = engines.freeze(request, policies()[kind])
    fields = dict(
        npc=npc, source=SOURCE, source_ref=source_ref,
        dedupe_key=hashlib.sha256(f"{npc.id}:{SOURCE}:{source_ref}".encode()).hexdigest(),
        commit_policy="confirmed", evidence_start_event_id=cursor.last_committed_event_id + 1,
        evidence_end_event_id=cursor.last_committed_event_id, schema_version="cognition.result.v1",
        prompt_version="cognition.states.v1", metadata={
            "kind": kind, "evidence_source": host.evidence_source, "cutoff_tick": cutoff_tick,
            "host_revision": host_snapshot["revision"], "host_snapshot": host_snapshot, "goal_revision": profile.goal_revision,
            "plan_revision": plan.revision, "frozen_engines": frozen,
            "prepared": False, "context": {}, "allowed_refs": [],
            "evidence": evidence, "templates": [x["args"]["template"] for x in choices],
            "goal_keys": host.goal_keys(npc),
            "followup": followup,
        })
    if existing:
        req = existing
        for name, value in fields.items():
            setattr(req, name, value)
        req.save()
    else:
        req = MemoryGenerationRequest.objects.create(**fields)
    try:
        return prepare(req.pk)
    except ValueError as error:
        # A required-domain overflow must not undo an already committed world event.
        req.status = "failed"
        req.error = f"preparation/{type(error).__name__}: {error}"[:400]
        req.save(update_fields=["status", "error", "updated_at"])
        return req


@transaction.atomic
def prepare(request_id):
    req = MemoryGenerationRequest.objects.select_for_update().get(pk=request_id, source=SOURCE)
    meta = req.metadata
    Engines(req.npc, frozen=meta.get("frozen_engines", {})).collect(
        "background", Request(req.npc_id, meta["kind"], meta["cutoff_tick"]))
    if meta.get("kind") == "consolidate" and not req.result_json and not meta.get("queue_error"):
        cursor, _ = MemoryEvidenceCursor.objects.select_for_update().get_or_create(
            npc=req.npc, stream_key=meta["evidence_source"])
        if cursor.last_committed_event_id >= req.evidence_start_event_id:
            # Earlier tasks may have consumed this batch while it waited in the queue.
            evidence = [e for e in meta["evidence"] if e["id"] > cursor.last_committed_event_id]
            refs = {e["ref"] for e in evidence}
            frozen = {**meta["frozen_engines"], "evidence": [e for e in meta["frozen_engines"]["evidence"] if e["ref"] in refs]}
            meta = {**meta, "prepared": False, "evidence": evidence, "frozen_engines": frozen}
            req.metadata = meta
            req.evidence_start_event_id = cursor.last_committed_event_id + 1
            req.save(update_fields=["metadata", "evidence_start_event_id", "updated_at"])
    if req.metadata.get("prepared", True):
        return req
    meta = req.metadata
    if meta.get("queue_error"):
        return enqueue(req.npc, kind=meta["kind"], source_ref=req.source_ref,
            cutoff_tick=meta["cutoff_tick"], followup=meta.get("followup"), host_snapshot=meta.get("host_snapshot"))
    request = Request(req.npc_id, meta["kind"], meta["cutoff_tick"], evidence=tuple(meta["evidence"]))
    bundle = assemble(request, Engines(req.npc, frozen=meta["frozen_engines"]))
    used_refs = {e["source"] for d in ("memory", "evidence") for e in bundle["sections"].get(d, [])}
    upper = req.evidence_start_event_id - 1
    for item in meta["evidence"]:
        if item["ref"] not in used_refs:
            break  # Never advance over a hole in the chronological evidence stream.
        upper = item["id"]
    req.evidence_end_event_id = upper
    req.metadata = {**meta, "prepared": True, "context": model_context(bundle), "allowed_refs": sorted(used_refs)}
    req.save(update_fields=["evidence_end_event_id", "metadata", "updated_at"])
    return req


@transaction.atomic
def apply_result(request_id, result):
    req = MemoryGenerationRequest.objects.select_for_update().get(pk=request_id, source=SOURCE)
    if req.status in {"committed", "noop", "cancelled"}:
        return req
    if req.status not in {"running", "ready"}:
        raise ValueError("Task is not ready to apply")
    from cognition.protocol import parse
    import json
    result = parse(json.dumps(result, ensure_ascii=False), state=req.metadata["kind"],
        allowed_refs=set(req.metadata["allowed_refs"]),
        allowed_templates=set(req.metadata["templates"]), goal_keys=set(req.metadata["goal_keys"]))
    host = adapter()
    # Recheck permissions at application, even though input was frozen before generation.
    for memory in result["memories"]:
        refs = memory["evidence"] + ([memory["supersedes"]] if memory.get("supersedes") else [])
        if not host.references_visible(req.npc, refs, req.metadata):
            raise ValueError("Evidence permission changed before application")
    if result["plan"] and not host.references_visible(req.npc, result["plan"]["evidence"], req.metadata):
        raise ValueError("Plan evidence is no longer authorized")
    profile = AgencyProfile.objects.select_for_update().get(npc=req.npc)
    plan = Plan.objects.select_for_update().get(npc=req.npc)
    cursor, _ = MemoryEvidenceCursor.objects.select_for_update().get_or_create(
        npc=req.npc, stream_key=req.metadata["evidence_source"])
    new_evidence = {e["ref"] for e in req.metadata["evidence"] if e["id"] > cursor.last_committed_event_id}
    stale = (profile.goal_revision != req.metadata["goal_revision"] or
             plan.revision != req.metadata["plan_revision"] or
             host.revision(req.npc) != req.metadata["host_revision"])
    memory_ids, promise_ids = [], []
    for item in result["memories"]:
        if item["confidence"] < 0.5:
            continue  # Weak interpretations are recorded in the task, not promoted to memory.
        if req.metadata["kind"] == "consolidate" and not new_evidence.intersection(item["evidence"]):
            continue  # READY replay also cannot consolidate an already consumed episode twice.
        old = None
        if item.get("supersedes"):
            old = LLMStore.objects.filter(pk=int(item["supersedes"].split(":")[1]),
                character=req.npc, source_type="inferred", status="active").first()
            if not old or item["kind"] != "reflection":
                raise ValueError("Only an owned inferred belief can be revised")
        provenance = item["evidence"]
        if old:
            # Preserve the model's original citation for audit, but use durable underlying
            # evidence for retrieval after this request intentionally supersedes the old belief.
            provenance = list(dict.fromkeys([r for r in provenance if r != item["supersedes"]] +
                                            old.metadata.get("evidence_refs", [])))
        entry = create_entry(entry_type="memory_event",
            source_type="inferred" if item["kind"] == "reflection" else "observed",
            visibility="llm_only", scope="character", character=req.npc, actor=req.npc,
            title=f"Cognition: {item['kind']}", body=item["body"],
            insertion_mode="memory_block", importance=70 if item["kind"] == "promise" else 50,
            priority=70 if item["kind"] == "promise" else 50, confidence=item["confidence"],
            memory_state="raw", parent=old, metadata={"extractor": SOURCE,
                "kind": item["kind"], "evidence_refs": provenance, "model_evidence_refs": item["evidence"],
                "source_ref": req.source_ref, "request_id": req.pk,
                "known_tick": req.metadata["cutoff_tick"], "open": item["kind"] == "promise"})
        memory_ids.append(entry.pk)
        if item["kind"] == "promise":
            promise_ids.append(entry.pk)
        if old and old.pk != entry.pk:
            old.memory_state = "superseded"
            old.save(update_fields=["memory_state"])
    change = "stale" if stale else "kept"
    if not stale:
        op = result["goal_op"]
        if op == "replace":
            agency.assign_goal(npc=req.npc, goal_candidate_key=result["goal_key"])
            profile.refresh_from_db()
            change = "replaced"
        elif op == "complete":
            truth, evidence, _ = agency.check_goal(profile)
            if truth == GoalTruth.TRUE:
                profile.goal_status = "completed"
                profile.goal_revision += 1
                profile.save(update_fields=["goal_status", "goal_revision", "updated_at"])
                change = "completed"
            else:
                change = "completion_rejected"
        elif op == "abandon":
            profile.goal_status = "abandoned"
            profile.goal_revision += 1
            profile.save(update_fields=["goal_status", "goal_revision", "updated_at"])
            change = "abandoned"
        proposed = result["plan"]
        if proposed is not None and change != "completion_rejected":
            if not host.references_visible(req.npc, proposed.get("evidence", []), req.metadata):
                raise ValueError("Plan evidence is no longer authorized")
            plan.milestones = proposed["milestones"]
            plan.steps = proposed["steps"]
            plan.blocked_reason = proposed["blocked_reason"]
            plan.goal_revision = profile.goal_revision
            plan.source_request = req
            plan.revision += 1
            plan.save()
            change += ":plan_applied"
    if promise_ids:
        plan.commitments = list(dict.fromkeys(plan.commitments + [f"memory:{i}" for i in promise_ids]))
        plan.revision += 1
        plan.save(update_fields=["commitments", "revision", "updated_at"])
    cursor.last_committed_event_id = max(cursor.last_committed_event_id, req.evidence_end_event_id)
    cursor.save(update_fields=["last_committed_event_id", "updated_at"])
    req.result_json = result
    req.committed_memory_ids = memory_ids
    req.metadata = {**req.metadata, "application": change}
    req.status = "committed" if memory_ids or result["plan"] is not None or result["goal_op"] != "keep" else "noop"
    req.finished_at = timezone.now()
    req.error = ""
    req.save()
    # Consume chronological batches before reflection; newly consolidated memories are then available.
    if req.metadata["kind"] == "consolidate":
        remaining = host.evidence(req.npc, after=cursor.last_committed_event_id,
                                  cutoff_tick=req.metadata["cutoff_tick"])
        if remaining:
            enqueue(req.npc, kind="consolidate", cutoff_tick=req.metadata["cutoff_tick"],
                source_ref=f"batch:{req.id}:{cursor.last_committed_event_id}",
                followup=req.metadata.get("followup"), host_snapshot=req.metadata.get("host_snapshot"))
        elif req.metadata.get("followup"):
            next_task = req.metadata["followup"]
            enqueue(req.npc, kind=next_task["kind"], source_ref=next_task["source_ref"],
                    cutoff_tick=req.metadata["cutoff_tick"], host_snapshot=req.metadata.get("host_snapshot"))
    return req


def recover():
    return MemoryGenerationRequest.objects.filter(source=SOURCE, status="running").update(
        status="retry", next_retry_at=timezone.now(), error="Recovered after server restart")
