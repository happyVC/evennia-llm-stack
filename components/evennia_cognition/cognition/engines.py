"""Information-domain engines; host adapters supply world-specific projections."""
import json
from django.conf import settings
from django.utils.module_loading import import_string
from agency.models import AgencyProfile
from llmstore.context import ContextTrace
from llmstore.selection import ContextSelector
from llmstore.models import LLMStore
from cognition.context import Entry
from cognition.models import Plan


def adapter():
    from cognition.host import CognitionHost
    path = getattr(settings, 'COGNITION_HOST_ADAPTER', '')
    if not path:
        raise ValueError('COGNITION_HOST_ADAPTER must be explicitly configured')
    host = import_string(path)()
    if not isinstance(host, CognitionHost) or not host.evidence_source:
        raise ValueError('A CognitionHost with a unique evidence namespace is required')
    return host


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Engines:
    def __init__(self, npc, *, frozen=None):
        self.npc = npc
        self.host = adapter()
        self.frozen = frozen

    def collect(self, domain, request):
        if self.frozen is not None:
            entries = [Entry(**e) for e in self.frozen.get(domain, [])]
            if domain == "background":
                self.host.validate_background(self.npc, entries)
            return entries
        if domain in request.snapshot:
            return [Entry(**e) for e in request.snapshot[domain]]
        if domain == "goals":
            profile = AgencyProfile.objects.filter(npc=self.npc).select_related("current_motive").first()
            plan = Plan.objects.filter(npc=self.npc).first()
            value = {"goal": None, "plan": None}
            if profile:
                value["goal"] = {"text": profile.goal_text, "key": profile.goal_candidate_key,
                    "revision": profile.goal_revision, "status": profile.goal_status,
                    "motive": profile.current_motive.text if profile.current_motive else "",
                    "check": profile.last_check_truth, "outcome": profile.last_outcome}
            if plan:
                value["plan"] = {"revision": plan.revision, "steps": plan.steps,
                    "milestones": plan.milestones, "commitments": plan.commitments,
                    "blocked_reason": plan.blocked_reason}
            return [Entry(domain, f"agency:{self.npc.id}", dump(value), (self.npc.id,), True)]
        if domain == "memory":
            store_request = self.host.store_request(self.npc, request)
            selected = ContextSelector().select(store_request, ContextTrace())
            entries = []
            for item in selected:
                e = item.entry
                if not self.host.store_visible(e, store_request):
                    continue
                if e.visibility in (LLMStore.Visibility.PRIVATE, LLMStore.Visibility.LLM_ONLY) and e.character_id != self.npc.id:
                    continue
                if int(e.metadata.get("known_tick", 0)) > request.cutoff_tick:
                    continue
                if e.metadata.get("extractor") == "cognition" and not self.host.memory_visible(self.npc, e, request.cutoff_tick):
                    continue
                ref_type = "memory" if e.entry_type in {"memory_event", "memory_summary", "manual_note"} else "lore"
                entries.append(Entry(domain, f"{ref_type}:{e.id}", dump({"text": e.body,
                    "source_type": e.source_type, "confidence": e.confidence,
                    "evidence": e.metadata.get("evidence_refs", [])}), (self.npc.id,),
                    e.metadata.get("kind") == "promise" and e.metadata.get("open", True), item.score))
            return entries
        if domain == "evidence":
            return [Entry(domain, e["ref"], dump(e), (self.npc.id,),
                          e.get("required", False), e.get("priority", 50)) for e in request.evidence]
        if domain == "operations":
            return [Entry(domain, f"choice:{i}", dump({"choice": i, **choice}),
                          (self.npc.id,), True) for i, choice in enumerate(request.choices)]
        return self.host.entries(domain, self.npc, request)

    def freeze(self, request, domains):
        return {d: [{"domain": e.domain, "ref": e.ref, "body": e.body,
                    "visible_to": list(e.visible_to), "required": e.required, "priority": e.priority}
                    for e in self.collect(d, request)] for d in domains}
