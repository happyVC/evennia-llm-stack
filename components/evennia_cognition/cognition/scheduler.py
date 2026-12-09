"""Cognition shares Stack task records and failure policy; the host serializes model work."""
import json
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from twisted.internet.defer import inlineCallbacks
from llmagent.models import MemoryGenerationRequest
from llmagent.memory.service import mark_generation_failure
from cognition.engines import adapter
from cognition.protocol import instruction, parse, schema
from cognition.service import SOURCE, apply_result, prepare


@inlineCallbacks
def process(request_id, *, client=None):
    if not getattr(settings, 'COGNITION_ENABLED', False):
        raise ValueError('Cognition is disabled')
    with transaction.atomic():
        req = MemoryGenerationRequest.objects.select_for_update().select_related("npc").get(pk=request_id, source=SOURCE)
        if req.status not in {"pending", "retry", "ready"} or req.next_retry_at > timezone.now():
            return req
        req.status = "running"
        req.attempts += 1
        req.started_at = timezone.now()
        req.error = ""
        req.save(update_fields=["status", "attempts", "started_at", "error", "updated_at"])
    stage = "preparation"
    try:
        req = prepare(req.pk)
        if req.status != "running":
            return req
        meta = req.metadata
        if meta["kind"] == "consolidate" and not meta["evidence"] and not req.result_json:
            return apply_result(req.pk, {"memories": [], "goal_op": "keep", "goal_key": "", "plan": None})
        if req.result_json:
            stage = "application"
            return apply_result(req.pk, req.result_json)
        host = adapter()
        config = host.model_config()
        model = client or host.model_client()
        stage = "transport"
        prompt = json.dumps(meta["context"], ensure_ascii=False)
        system = instruction(meta["kind"], meta["goal_keys"], meta["templates"])
        from llmagent.client import _append_prompt_suffix
        from llmagent.diagnostics import record
        from llmstore.runtime import validate_messages
        validate_messages([{'role': 'system', 'content': system},
                           {'role': 'user', 'content': _append_prompt_suffix(prompt, config.prompt_suffix)}],
                          capacity=getattr(settings, 'COGNITION_CONTEXT_CAPACITY', 32768),
                          output_reserve=config.max_tokens,
                          safety=getattr(settings, 'COGNITION_CONTEXT_SAFETY', 1024))
        record('cognition', meta['kind'], req.npc_id, config, system, prompt,
               details={'request_id': req.pk, 'attempt': req.attempts})
        observer = getattr(host, "record_context_submission", None)
        if observer:
            observer(req, config, system, prompt)
        content = yield model.complete_structured_resolved(config,
            prompt, system=system,
            schema_name="cognition_result", schema=schema(meta["kind"], meta["allowed_refs"], meta["templates"], meta["goal_keys"]))
        stage = "validation"
        result = parse(content, state=meta["kind"], allowed_refs=set(meta["allowed_refs"]),
            allowed_templates=set(meta["templates"]), goal_keys=set(meta["goal_keys"]))
        req.refresh_from_db()
        if req.status != "running":
            return req
        req.provider_model = config.model
        req.result_json = result
        req.status = "ready"
        req.save(update_fields=["provider_model", "result_json", "status"])
        stage = "application"
        return apply_result(req.pk, result)
    except Exception as error:
        # Provider responses can contain credentials or prompt text. Keep only a bounded diagnostic.
        diagnostic = str(error)[:400] if stage != "transport" else "model request failed"
        return mark_generation_failure(req.pk, f"{stage}/{type(error).__name__}: {diagnostic}")


@inlineCallbacks
def pump():
    if not getattr(settings, 'COGNITION_ENABLED', False):
        return False
    if MemoryGenerationRequest.objects.filter(source=SOURCE, status="running").exists():
        return False
    row = MemoryGenerationRequest.objects.filter(source=SOURCE, status__in=["pending", "retry", "ready"],
        next_retry_at__lte=timezone.now()).order_by("queued_at", "id").first()
    if not row:
        return False
    yield process(row.pk)
    return True
