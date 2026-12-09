from __future__ import annotations

import json
from dataclasses import dataclass, replace
from time import monotonic

from django.conf import settings
from django.db import transaction
from evennia.objects.models import ObjectDB
from evennia.utils import logger
from twisted.internet import defer, reactor

from activity.tools import ActivityError, tools as activity_tools
from crawlerbrain.tools import CrawlerBrainToolError, tools as crawler_tools
from llmstore.token_budget import estimate_tokens
from llmstore.tools import tools as llmstore_tools

from .client import LLMAgentClientError, LLMAgentResponseError, OpenAICompatibleClient
from .dispatcher import (
    LLMAgentBusyError,
    LLMAgentQueueFullError,
    LLMAgentQueueTimeoutError,
    get_dispatcher,
)
from .formatter import LLMDecisionFormatter
from .models import LLMAgentProfile
from .registry import LLMPurpose, registry
from .protocol import (
    RP_DECISION_TEMPLATE,
    LLMAgentDecision,
    LLMAgentProtocolError,
    parse_decision,
)


class LLMAgentToolError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ReactionResult:
    ok: bool
    message: str
    decision: LLMAgentDecision | None = None


@dataclass(frozen=True, slots=True)
class _SceneSnapshot:
    npc_id: int
    actor_id: int | None
    location_id: int | None
    actor_location_id: int | None
    roleplay_revision: int | None = None


@dataclass(frozen=True, slots=True)
class _PromptEnvelope:
    prompt: str
    system_prompt: str
    purpose: str
    blueprint_revision: int = 0


class LLMAgentTools:
    """Stable facade for asynchronous server-side LLMNPC behavior."""

    client_cls = OpenAICompatibleClient
    formatter_cls = LLMDecisionFormatter

    def ensure_profile(
        self,
        npc,
        persona: str = "",
        *,
        active: bool = True,
    ) -> LLMAgentProfile:
        desc = str(getattr(getattr(npc, "db", None), "desc", "") or "")
        role_label = getattr(settings, "LLMAGENT_NPC_ROLE_LABEL", "LLMNPC")
        profile, _ = LLMAgentProfile.objects.update_or_create(
            npc=npc,
            defaults={
                "active": active,
                "persona": persona or desc or f"{npc.key} is a {role_label}.",
            },
        )
        if self._rp_enabled():
            self.ensure_roleplay_state(npc)
        return profile

    def ensure_roleplay_state(self, npc):
        """Create the lazily-owned RP state for an LLMNPC when enabled."""

        from .rp.state import ensure_roleplay_state

        return ensure_roleplay_state(npc)

    def describe(self, npc) -> str:
        profile = self._get_profile(npc)
        dispatch = get_dispatcher().snapshot()
        lines = [
            f"NPC: {profile.npc.key}",
            f"Active: {profile.active}",
            f"Busy: {get_dispatcher().is_npc_busy(profile.npc_id)}",
            f"Queue: in-flight={dispatch['in_flight']}/{dispatch['max_in_flight']}, queued={dispatch['queued']}/{dispatch['max_queue']}",
            f"Allowed intents: {', '.join(profile.allowed_intents or [])}",
            f"Last error: {profile.last_error or 'none'}",
            "Persona:",
            profile.persona,
        ]
        for purpose in (
            LLMPurpose.NPC_DIRECT,
            LLMPurpose.NPC_EVENT,
            LLMPurpose.NPC_REFLECTION,
        ):
            resolved = registry.resolve(purpose, profile=profile)
            policy = registry.resolve_policy(purpose)
            lines.append(
                f"{purpose}: model={resolved.model} temp={resolved.temperature} "
                f"max_tokens={resolved.max_tokens} pool={policy.parallel_group} "
                f"priority={policy.priority} deadline={policy.total_deadline_seconds}s"
            )
        if self._rp_enabled():
            state = self.ensure_roleplay_state(npc)
            lines.extend(
                [
                    "Roleplay:",
                    f"Activation: {state.activation}",
                    f"Revision: {state.revision}",
                    f"Scene goal: {state.scene_goal or 'none'}",
                    f"Stance: {state.stance or 'none'}",
                    f"Preferred tags: {', '.join(state.preferred_tags or []) or 'none'}",
                    f"Avoid tags: {', '.join(state.avoid_tags or []) or 'none'}",
                ]
            )
        return "\n".join(lines)

    def react(self, *, npc, actor=None, text: str = "", event_type: str = "sayto", client=None):
        """Submit one NPC reaction and return a Deferred[ReactionResult]."""

        profile = self._get_profile(npc)
        if not profile.active:
            return defer.succeed(ReactionResult(False, f"{npc.key} LLM agent is inactive."))
        if self._rp_enabled() and getattr(settings, "RP_EVENT_ROUTER_ENABLED", False):
            from .rp.wake import tools as wake_tools

            return wake_tools.enqueue_direct(
                npc=npc,
                actor=actor,
                text=text,
                event_type=event_type,
                client=client,
            )
        return self._submit_reaction(npc=npc, actor=actor, text=text, event_type=event_type, client=client)

    def _submit_reaction(self, *, npc, actor=None, text: str = "", event_type: str = "sayto", client=None):
        """Run the legacy immediate path; the durable scheduler deliberately calls this internally."""

        profile = self._get_profile(npc)
        if not profile.active:
            return defer.succeed(ReactionResult(False, f"{npc.key} LLM agent is inactive."))
        snapshot = self._capture_scene(npc=npc, actor=actor)
        envelope = self.build_prompt_envelope(
            profile=profile,
            npc=npc,
            actor=actor,
            text=text,
            event_type=event_type,
        )
        started_at = monotonic()
        purpose = (
            LLMPurpose.NPC_DIRECT
            if event_type in {"say", "sayto", "talk"}
            else LLMPurpose.NPC_EVENT
        )
        purpose_policy = registry.resolve_policy(purpose)
        resolved_config = registry.resolve(purpose, profile=profile)
        request = get_dispatcher().submit(
            npc_id=npc.id,
            priority=purpose_policy.priority,
            purpose=purpose,
            work_class=purpose_policy.work_class,
            parallel_group=purpose_policy.parallel_group,
            provider_key=resolved_config.endpoint_key,
            deadline_seconds=purpose_policy.queue_deadline_seconds,
            factory=lambda: self._run_reaction(
                profile=profile,
                prompt=envelope.prompt,
                system_prompt=envelope.system_prompt,
                snapshot=snapshot,
                actor=actor,
                client=client,
                resolved_config=resolved_config,
            ),
        )
        request_id = getattr(request, "request_id", "unknown")
        request.addTimeout(purpose_policy.total_deadline_seconds, reactor)
        request.addErrback(self._reaction_failure, profile, actor)
        request.addBoth(self._log_completion, request_id, npc.id, started_at)
        return request

    def build_prompt(self, *, profile, npc, actor=None, text: str = "", event_type: str = "sayto") -> str:
        return self.build_prompt_envelope(
            profile=profile,
            npc=npc,
            actor=actor,
            text=text,
            event_type=event_type,
        ).prompt

    def build_prompt_envelope(self, *, profile, npc, actor=None, text: str = "", event_type: str = "sayto"):
        rp_enabled = self._rp_enabled()
        mode = "direct_reply" if rp_enabled else "npc_reaction"
        budget = self._context_budget(mode)
        allowed_intents = tuple(profile.allowed_intents or ())
        allowed = ", ".join(allowed_intents)
        actor_name = getattr(actor, "key", "Someone") if actor else "Someone"
        npc_control_label = getattr(settings, "LLMAGENT_NPC_CONTROL_LABEL", "NPC")
        if rp_enabled:
            prefix = (
                f"You control one {npc_control_label}. Return exactly one compact JSON object and no markdown.\n"
                f"Use this schema: {RP_DECISION_TEMPLATE}\n"
                "Only visible_action kind say, sayto, or none is allowed. rp_patch is optional and only changes "
                "short-lived scene direction; it must never modify relation values, world facts, attributes, or inventory. "
                "plan_patch is optional and may only use ActionSpec IDs from the capability context; it cannot remove "
                "or rewrite a hard anchor. commitment_ops may only create bounded promises that become true after a "
                "matching crawler action actually executes. experience_candidates require ActivityEvent IDs and need Builder promotion "
                "before becoming long-term memory. Omit base_revision because the server binds this reply to its request snapshot. "
                "Use only concise tags present in the context or capability rules.\n\n"
                f"The current conversation partner is {actor_name}. Names mentioned inside their input are third parties unless the "
                "context explicitly says otherwise. For sayto, address and target the current conversation partner; do not call them "
                "by a quoted third party's name. Mentioned third parties are absent unless the location context lists them; do not "
                "address absent people as 'you' or 'each of you'. Use plain punctuation and avoid typographic dashes.\n\n"
                f"NPC persona:\n{profile.persona}\n\n"
                f"Event: {event_type} from {actor_name}. The exact current input is in the [input] context block.\n\n"
                "Context:\n"
            )
        else:
            intent_rules = []
            if {"say", "sayto"}.intersection(allowed_intents):
                intent_rules.append("say/sayto are immediate messages only.")
            if "remember" in allowed_intents:
                intent_rules.append("remember may only record the NPC's own bounded observation.")
            if "start_activity" in allowed_intents:
                intent_rules.append("start_activity may only use the NPC as actor, never the player.")
            if "pin_easy" in allowed_intents:
                intent_rules.append("pin_easy may only send registered safe crawlerbrain commands.")
            intent_rules.append("Do not invent world facts outside context.")
            prefix = (
                f"You control one {npc_control_label}. Return exactly one compact JSON object.\n"
                f"Allowed intents: {allowed}.\n"
                + " ".join(intent_rules)
                + "\n\n"
                f"The current conversation partner is {actor_name}; names mentioned in their input are third parties unless explicitly "
                "identified otherwise. Mentioned third parties are absent unless the location context lists them; do not address absent "
                "people as 'you' or 'each of you'. Use plain punctuation and avoid typographic dashes.\n\n"
                f"NPC persona:\n{profile.persona}\n\n"
                f"Trigger: {event_type} from {actor_name}. The exact current input is in the [input] context block.\n\n"
                "Context:\n"
            )
        system_prompt = str(
            getattr(
                settings,
                "LLMAGENT_SYSTEM_PROMPT",
                "Choose one legal LLM NPC intent. Return compact JSON only.",
            )
        )
        purpose = (
            LLMPurpose.NPC_DIRECT
            if event_type in {"say", "sayto", "talk"}
            else LLMPurpose.NPC_EVENT
        )
        prompt_suffix = registry.resolve(purpose, profile=profile).prompt_suffix
        overhead = estimate_tokens(f"{system_prompt}\n\n{prefix}\n\n{prompt_suffix}")
        context_budget = max(64, budget - overhead)
        context = llmstore_tools.assemble_context(
            character=npc,
            target=actor,
            location=getattr(npc, "location", None),
            input_text=text,
            command_name=event_type,
            token_budget=context_budget,
            mode="npc_reaction",
            purpose=purpose,
        )
        context_text = context.text
        if context.prompt_prefix:
            context_text = f"{context.prompt_prefix}\n\n{context_text}".strip()
        return _PromptEnvelope(
            prompt=f"{prefix}{context_text}",
            system_prompt=context.system_prompt or system_prompt,
            purpose=purpose,
            blueprint_revision=context.blueprint_revision,
        )

    @defer.inlineCallbacks
    def decide(
        self,
        *,
        profile,
        prompt: str,
        actor=None,
        client=None,
        formatter=None,
        resolved_config=None,
        system_prompt=None,
    ):
        client = client or self.client_cls()
        allowed = profile.allowed_intents or []
        require_rp = self._rp_enabled()
        content = ""
        resolved_config = resolved_config or registry.resolve(
            LLMPurpose.NPC_DECISION,
            profile=profile,
        )
        logger.log_info(
            "LLMAgent model_resolution="
            + json.dumps(
                resolved_config.audit_snapshot(),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        try:
            content = yield client.complete_resolved(
                resolved_config,
                prompt,
                system=system_prompt,
            )
            decision = parse_decision(content, allowed_intents=allowed, require_rp=require_rp)
        except defer.CancelledError:
            raise
        except (LLMAgentProtocolError, LLMAgentResponseError) as primary_error:
            formatter = formatter or self.formatter_cls()
            repair_config = registry.resolve(
                LLMPurpose.DECISION_REPAIR,
                profile=profile,
            )
            stage = "formatter"
            try:
                decision = yield formatter.format(
                    original_prompt=prompt,
                    invalid_content=content,
                    parse_error=str(primary_error),
                    allowed_intents=allowed,
                    require_rp=require_rp,
                    resolved_config=repair_config,
                )
            except defer.CancelledError:
                raise
            except Exception as second_error:
                self._save_last_error(profile, f"primary: {primary_error} | {stage}: {second_error}")
                return self._fallback_decision(profile=profile, actor=actor)
            self._clear_last_error(profile)
            return replace(decision, resolution_stage=stage)
        except LLMAgentClientError as primary_error:
            self._save_last_error(profile, str(primary_error))
            return self._fallback_decision(profile=profile, actor=actor)
        else:
            self._clear_last_error(profile)
            return replace(decision, resolution_stage="primary")

    def apply_decision(
        self,
        *,
        npc,
        actor=None,
        decision: LLMAgentDecision,
        expected_roleplay_revision: int | None = None,
    ) -> ReactionResult:
        if decision.rp_patch:
            if not self._rp_enabled():
                return ReactionResult(False, "RP patch received while RP orchestration is disabled.", decision=decision)
            try:
                from .rp.state import RoleplayStateError, apply_roleplay_patch

                with transaction.atomic():
                    apply_roleplay_patch(
                        npc=npc,
                        patch=decision.rp_patch,
                        expected_revision=expected_roleplay_revision,
                    )
                    if decision.rp_patch.plan_patch:
                        try:
                            from crawlerbrain.llm_editor import apply_llm_patch

                            crawler_profile = crawler_tools.ensure_profile(npc)
                            apply_llm_patch(crawler_profile, decision.rp_patch.plan_patch)
                        except Exception as err:
                            raise LLMAgentToolError(f"LLMNPC plan patch was rejected: {err}") from err
                    if decision.rp_patch.commitment_ops:
                        try:
                            self._apply_commitment_ops(npc=npc, actor=actor, operations=decision.rp_patch.commitment_ops)
                        except Exception as err:
                            raise LLMAgentToolError(f"LLMNPC commitment was rejected: {err}") from err
                    if decision.rp_patch.experience_candidates:
                        try:
                            from .rp.memory import create_candidates

                            state = self.ensure_roleplay_state(npc)
                            create_candidates(
                                npc=npc,
                                target=actor,
                                candidates=decision.rp_patch.experience_candidates,
                                source_revision=state.revision,
                            )
                        except Exception as err:
                            raise LLMAgentToolError(f"LLMNPC experience candidate was rejected: {err}") from err
            except RoleplayStateError as err:
                return ReactionResult(False, str(err), decision=decision)
            except LLMAgentToolError as err:
                return ReactionResult(False, str(err), decision=decision)

        intent = decision.intent
        if intent == "none":
            result = ReactionResult(True, "No LLMNPC action.", decision=decision)
        elif intent in {"say", "sayto"}:
            result = self._apply_speech(npc=npc, actor=actor, decision=decision)
        elif intent == "remember":
            result = self._apply_remember(npc=npc, actor=actor, decision=decision)
        elif intent == "start_activity":
            result = self._apply_start_activity(npc=npc, actor=actor, decision=decision)
        elif intent == "pin_easy":
            result = self._apply_pin_easy(npc=npc, decision=decision)
        else:
            raise LLMAgentToolError(f"Unsupported intent: {intent}")
        return result

    def _apply_commitment_ops(self, *, npc, actor, operations: list[dict]) -> None:
        from crawlerbrain.actions.registry import get_registry
        from llmagent.rp.commitments import CommitmentError, create_commitment

        allowed_targets = {getattr(actor, "id", None)} if actor else set()
        state = self.ensure_roleplay_state(npc)
        if state.attention_target_id:
            allowed_targets.add(state.attention_target_id)
        for operation in operations:
            action_id = operation["action_id"]
            try:
                get_registry().get(action_id)
            except Exception as err:
                raise LLMAgentToolError(f"Unknown commitment action_id: {action_id}") from err
            target = None
            target_id = operation.get("target_id")
            if target_id is not None:
                if target_id not in allowed_targets:
                    raise LLMAgentToolError("Commitment target must be the current actor or RP attention target.")
                target = ObjectDB.objects.filter(id=target_id).first()
                if not target:
                    raise LLMAgentToolError(f"Unknown commitment target id: {target_id}")
            try:
                create_commitment(
                    npc=npc,
                    target=target,
                    action_id=action_id,
                    summary=operation["summary"],
                    earliest_second=operation.get("earliest_second"),
                    due_second=operation.get("due_second"),
                    priority=operation.get("priority", 70),
                    hard_anchor=False,
                    interruptible=operation.get("interruptible", True),
                    source_revision=state.revision,
                    metadata={"source": "llmagent.rp_envelope"},
                )
            except CommitmentError as err:
                raise LLMAgentToolError(str(err)) from None

    def _run_reaction(
        self,
        *,
        profile,
        prompt: str,
        snapshot: _SceneSnapshot,
        actor,
        client,
        resolved_config=None,
        system_prompt=None,
    ):
        decision = self.decide(
            profile=profile,
            prompt=prompt,
            actor=actor,
            client=client,
            resolved_config=resolved_config,
            system_prompt=system_prompt,
        )
        decision.addCallback(lambda value: self._apply_in_original_scene(snapshot, value))
        return decision

    def _apply_in_original_scene(self, snapshot: _SceneSnapshot, decision: LLMAgentDecision) -> ReactionResult:
        npc, actor = self._resolve_original_scene(snapshot)
        if not npc:
            return ReactionResult(False, "LLMNPC response was discarded because the scene changed.", decision=decision)
        return self.apply_decision(
            npc=npc,
            actor=actor,
            decision=decision,
            expected_roleplay_revision=snapshot.roleplay_revision,
        )

    def _apply_speech(self, *, npc, actor, decision: LLMAgentDecision) -> ReactionResult:
        text = decision.text or "..."
        target = self._visible_target(npc=npc, actor=actor, decision=decision)
        if decision.intent == "sayto" and target:
            body = f'{npc.key} says to {target.key}, "{text}"'
        else:
            body = f'{npc.key} says, "{text}"'
        activity_tools.create_event(
            event_type="llmnpc_say",
            receiver=target if decision.intent == "sayto" else None,
            actor=npc,
            target=target,
            location=getattr(npc, "location", None),
            body=body,
            metadata={"reason": decision.reason, "llm_generated": True},
            broadcast=True,
        )
        return ReactionResult(True, body, decision=decision)

    def _apply_remember(self, *, npc, actor, decision: LLMAgentDecision) -> ReactionResult:
        body = decision.memory or decision.text
        if not body:
            return ReactionResult(False, "Remember intent had no memory text.", decision=decision)
        entry = llmstore_tools.remember(caller=npc, body=body, target=actor)
        return ReactionResult(True, f"LLMNPC remembered #{entry.id}.", decision=decision)

    def _apply_start_activity(self, *, npc, actor, decision: LLMAgentDecision) -> ReactionResult:
        if not decision.activity_key:
            return ReactionResult(False, "start_activity intent had no activity_key.", decision=decision)
        target = self._find_in_location(npc, decision.target) if decision.target else actor
        try:
            result = activity_tools.start_activity(
                actor=npc,
                activity_key=decision.activity_key,
                target=target,
                metadata={"reason": decision.reason, **decision.metadata},
            )
        except ActivityError as err:
            return ReactionResult(False, str(err), decision=decision)
        return ReactionResult(result.ok, result.message, decision=decision)

    def _apply_pin_easy(self, *, npc, decision: LLMAgentDecision) -> ReactionResult:
        target = self._find_in_location(npc, decision.target)
        if not target:
            return ReactionResult(False, f"No easyNPC target found: {decision.target}", decision=decision)
        try:
            crawler_tools.pin_directive(
                target,
                {
                    "kind": "command",
                    "command": decision.command,
                    "priority": int(decision.metadata.get("priority", 100)),
                    "expires_after_ticks": int(decision.metadata.get("expires_after_ticks", 3)),
                },
                source=f"llmagent:{npc.key}",
            )
        except CrawlerBrainToolError as err:
            return ReactionResult(False, str(err), decision=decision)
        return ReactionResult(True, f"Pinned easyNPC command for {target.key}: {decision.command}", decision=decision)

    def _reaction_failure(self, failure, profile, actor):
        if failure.check(LLMAgentQueueTimeoutError):
            self._save_last_error(profile, "LLMNPC request expired in the dispatch queue.")
            return ReactionResult(False, "LLMNPC request waited too long. Try again shortly.")
        if failure.check(defer.TimeoutError):
            self._save_last_error(profile, "LLMNPC request exceeded the total deadline.")
            return ReactionResult(False, "LLMNPC could not respond in time.")
        if failure.check(defer.CancelledError):
            return ReactionResult(False, "LLMNPC request was cancelled.")
        self._save_last_error(profile, failure.getErrorMessage())
        return ReactionResult(False, "LLMNPC request failed.")

    def _log_completion(self, value, request_id: str, npc_id: int, started_at: float):
        status = "ok" if isinstance(value, ReactionResult) and value.ok else "failed"
        logger.log_info(
            f"LLMAgent request={request_id} npc_id={npc_id} status={status} "
            f"total_seconds={monotonic() - started_at:.3f}"
        )
        return value

    def _capture_scene(self, *, npc, actor) -> _SceneSnapshot:
        roleplay_revision = None
        if self._rp_enabled():
            roleplay_revision = self.ensure_roleplay_state(npc).revision
        return _SceneSnapshot(
            npc_id=int(npc.id),
            actor_id=int(actor.id) if actor else None,
            location_id=getattr(getattr(npc, "location", None), "id", None),
            actor_location_id=getattr(getattr(actor, "location", None), "id", None) if actor else None,
            roleplay_revision=roleplay_revision,
        )

    def _resolve_original_scene(self, snapshot: _SceneSnapshot):
        npc = ObjectDB.objects.filter(id=snapshot.npc_id).first()
        if not npc or getattr(getattr(npc, "location", None), "id", None) != snapshot.location_id:
            return None, None
        if snapshot.actor_id is None:
            return npc, None
        actor = ObjectDB.objects.filter(id=snapshot.actor_id).first()
        if not actor:
            return None, None
        actor_location_id = getattr(getattr(actor, "location", None), "id", None)
        if (
            snapshot.actor_location_id != snapshot.location_id
            or actor_location_id != snapshot.location_id
        ):
            return None, None
        return npc, actor

    def _clear_last_error(self, profile) -> None:
        if profile.last_error:
            self._save_last_error(profile, "")

    def _save_last_error(self, profile, message: str) -> None:
        profile.last_error = message
        profile.save(update_fields=["last_error", "updated_at"])

    def _fallback_decision(self, *, profile, actor=None) -> LLMAgentDecision:
        target = getattr(actor, "key", "") if actor else ""
        text = f"I need a moment to think, {target}." if target else "I need a moment to think."
        return LLMAgentDecision(
            intent="sayto" if target else "say",
            target=target,
            text=text,
            reason="fallback",
            resolution_stage="fallback",
        )

    def _find_in_location(self, actor, name: str):
        name = (name or "").strip().lower()
        if not name or not getattr(actor, "location", None):
            return None
        for obj in actor.location.contents:
            if obj.key.lower() == name:
                return obj
        return None

    def _visible_target(self, *, npc, actor, decision: LLMAgentDecision):
        target_id = decision.metadata.get("visible_target_id") if isinstance(decision.metadata, dict) else None
        if target_id is not None:
            try:
                target_id = int(target_id)
            except (TypeError, ValueError):
                target_id = None
            if actor and getattr(actor, "id", None) == target_id:
                return actor
            if getattr(npc, "location", None):
                return next((obj for obj in npc.location.contents if getattr(obj, "id", None) == target_id), None)
        return actor if decision.intent == "sayto" and actor else self._find_in_location(npc, decision.target)

    def _get_profile(self, npc) -> LLMAgentProfile:
        try:
            return LLMAgentProfile.objects.select_related("npc").get(npc=npc)
        except LLMAgentProfile.DoesNotExist:
            raise LLMAgentToolError(f"{npc.key} does not have an LLM agent profile.") from None

    def _rp_enabled(self) -> bool:
        return bool(getattr(settings, "RP_ORCHESTRATION_ENABLED", False))

    def _context_budget(self, mode: str) -> int:
        configured = getattr(settings, "RP_CONTEXT_BUDGETS", {}) or {}
        value = configured.get(mode, {}) if isinstance(configured, dict) else {}
        if isinstance(value, dict):
            value = value.get("input")
        try:
            return max(256, int(value))
        except (TypeError, ValueError):
            return 1800


tools = LLMAgentTools()
