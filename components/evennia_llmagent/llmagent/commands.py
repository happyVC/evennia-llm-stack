from __future__ import annotations

import json
import re

from evennia import CmdSet
from evennia.commands.default.muxcommand import MuxCommand

from llmagent.dispatcher import LLMAgentBusyError, LLMAgentQueueFullError
from llmagent.dispatcher import get_dispatcher
from llmagent.models import (
    ConversationSession,
    LLMAgentProfile,
    LLMModelPreset,
    LLMPurposePolicy,
    LLMProviderEndpoint,
    LLMRegistryChange,
    LLMTaskRoute,
    MemoryGenerationRequest,
    RPCommitment,
    RPDecisionLog,
    RPExperienceCandidate,
    RPWakeRequest,
)
from llmagent.registry import LLMPurpose, registry
from llmagent.registry.service import LLMRegistryError
from llmagent.tools import LLMAgentToolError, ReactionResult, tools as llmagent_tools
from llmagent.memory.tools import MemoryToolError, tools as memory_tools
from llmagent.conversation.commands import CmdTalk
from llmagent.conversation.tools import ConversationToolError, tools as conversation_tools


class CmdSayTo(MuxCommand):
    """
    Say something to a visible character and trigger LLMNPC reactions.

    Usage:
        sayto <target> = <text>
    """

    key = "sayto"
    help_category = "LLMAgent"

    def func(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: sayto <target> = <text>")
            return
        target = self.caller.search(self.lhs)
        if not target:
            return
        session = conversation_tools.active_for(self.caller)
        if session:
            try:
                other = conversation_tools.other_participant(session, self.caller)
                if other.id != target.id:
                    self.msg(
                        f"You are already in conversation #{session.id} with {other.key}. "
                        "Leave it before addressing another target."
                    )
                    return
                conversation_tools.append_player_turn(
                    session_id=session.id,
                    speaker=self.caller,
                    receiver=target,
                    text=self.rhs,
                )
            except ConversationToolError as err:
                self.msg(str(err))
                return
            self.msg(f"Your words were added to conversation #{session.id}.")
            return
        location = getattr(self.caller, "location", None)
        if location:
            location.msg_contents(f'{self.caller.key} says to {target.key}, "{self.rhs}"')
        try:
            request = llmagent_tools.react(npc=target, actor=self.caller, text=self.rhs)
        except LLMAgentBusyError:
            self.msg(f"{target.key} is already considering another request.")
            return
        except LLMAgentQueueFullError:
            self.msg("Too many LLMNPC requests are pending. Try again shortly.")
            return
        except LLMAgentToolError:
            return
        self.msg(f"{target.key} is considering your words...")
        request.addCallbacks(self._report_result, self._report_failure)

    def _report_result(self, result: ReactionResult):
        if not result.ok:
            self.caller.msg(result.message)
        return result

    def _report_failure(self, failure):
        self.caller.msg("LLMNPC request failed.")
        return None


class CmdLLMNPC(MuxCommand):
    """
    Manage and test LLMNPCs.

    Usage:
        llmnpc/status <npc>
        llmnpc/react <npc> = <text>
        llmnpc/setup <npc> = <persona>
    """

    key = "llmnpc"
    help_category = "LLMAgent"
    locks = "cmd:perm(Builder)"

    def func(self):
        if not _is_builder(self.caller):
            self.msg("You are not allowed to use this command.")
            return
        if "status" in self.switches:
            self._status()
        elif "rpstate" in self.switches:
            self._rpstate()
        elif "wakes" in self.switches:
            self._wakes()
        elif "decision" in self.switches:
            self._decision()
        elif "commitments" in self.switches:
            self._commitments()
        elif "experiences" in self.switches:
            self._experiences()
        elif "promote" in self.switches:
            self._promote_experience()
        elif "queue" in self.switches:
            self._queue()
        elif "conversations" in self.switches:
            self._conversations()
        elif "conversation" in self.switches:
            self._conversation()
        elif "conversationclose" in self.switches:
            self._conversation_close()
        elif "react" in self.switches:
            self._react()
        elif "setup" in self.switches:
            self._setup()
        else:
            self.msg(
                "Usage: llmnpc/status <npc>, llmnpc/react <npc> = <text>, "
                "llmnpc/rpstate|wakes|decision|commitments|experiences <npc>, llmnpc/promote <candidate id>, llmnpc/queue, "
                "llmnpc/conversations [npc], llmnpc/conversation <id>, "
                "llmnpc/conversationclose <id> = <reason>, "
                "llmnpc/setup <npc> = <persona>"
            )

    def _conversations(self):
        npc = self._find(self.args) if self.args.strip() else None
        rows = ConversationSession.objects.all()
        if npc:
            rows = rows.filter(participants__object=npc)
        rows = rows.distinct().order_by("-created_at")[:12]
        if not rows:
            self.msg("No conversations found.")
            return
        self.msg(
            "\n".join(
                f"#{row.id} {row.status} source={row.source} turns={row.turn_count}/{row.max_turns} "
                f"reason={row.end_reason or 'none'}"
                for row in rows
            )
        )

    def _conversation(self):
        session_id = (self.args or "").strip()
        if not session_id:
            self.msg("Usage: llmnpc/conversation <id>")
            return
        try:
            session = conversation_tools.get(session_id)
        except ConversationToolError as err:
            self.msg(str(err))
            return
        participants = ", ".join(
            f"{row.object.key}({row.role},{row.state},{'active' if row.active else 'inactive'})"
            for row in session.participants.all()
        )
        turns = "\n".join(
            f"  {turn.turn_index}. {turn.speaker.key if turn.speaker else 'System'} "
            f"[{turn.action}]: {turn.text}"
            for turn in session.turns.all()[:12]
        )
        self.msg(
            f"Conversation #{session.id}: {session.status}; rev={session.revision}; "
            f"turns={session.turn_count}/{session.max_turns}; topic={session.topic or 'none'}; "
            f"end={session.end_reason or 'none'}\nParticipants: {participants}\n"
            f"Turns:\n{turns or '  none'}"
        )

    def _conversation_close(self):
        session_id = (self.lhs or self.args or "").strip()
        if not session_id:
            self.msg("Usage: llmnpc/conversationclose <id> = <reason>")
            return
        try:
            session = conversation_tools.close(
                session_id=session_id,
                actor=None,
                reason_code=(self.rhs or "builder_closed").strip(),
            )
        except ConversationToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Conversation #{session.id} is now {session.status}.")

    def _status(self):
        npc = self._find(self.args)
        if not npc:
            return
        try:
            self.msg(llmagent_tools.describe(npc))
        except LLMAgentToolError as err:
            self.msg(str(err))

    def _react(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: llmnpc/react <npc> = <text>")
            return
        npc = self._find(self.lhs)
        if not npc:
            return
        try:
            request = llmagent_tools.react(npc=npc, actor=self.caller, text=self.rhs)
        except LLMAgentBusyError as err:
            self.msg(str(err))
            return
        except LLMAgentQueueFullError as err:
            self.msg(str(err))
            return
        except LLMAgentToolError as err:
            self.msg(str(err))
            return
        self.msg(f"{npc.key} LLMNPC request queued.")
        request.addCallbacks(self._report_reaction_result, self._report_reaction_failure)

    def _rpstate(self):
        npc = self._find(self.args)
        if not npc:
            return
        try:
            self.msg(llmagent_tools.describe(npc))
        except LLMAgentToolError as err:
            self.msg(str(err))

    def _wakes(self):
        npc = self._find(self.args)
        if not npc:
            return
        rows = RPWakeRequest.objects.filter(npc=npc).order_by("-queued_at")[:8]
        if not rows:
            self.msg(f"No RP wakes for {npc.key}.")
            return
        self.msg("\n".join(f"#{row.id} {row.kind} {row.status} p={row.priority} attempts={row.attempts}" for row in rows))

    def _decision(self):
        npc = self._find(self.args)
        if not npc:
            return
        row = RPDecisionLog.objects.filter(npc=npc).order_by("-created_at").first()
        if not row:
            self.msg(f"No RP decision log for {npc.key}.")
            return
        self.msg(
            f"Decision #{row.id}: {row.status}; stale={row.stale}; queue={row.queue_seconds:.2f}s; "
            f"total={row.total_seconds:.2f}s\nParsed: {row.parsed}\nApplied: {row.applied}\nError: {row.error or 'none'}"
        )

    def _commitments(self):
        npc = self._find(self.args)
        if not npc:
            return
        rows = RPCommitment.objects.filter(npc=npc).order_by("-priority", "due_second")[:8]
        if not rows:
            self.msg(f"No RP commitments for {npc.key}.")
            return
        self.msg("\n".join(f"#{row.id} {row.status} {row.action_id}: {row.summary}" for row in rows))

    def _experiences(self):
        npc = self._find(self.args)
        if not npc:
            return
        rows = RPExperienceCandidate.objects.filter(npc=npc).order_by("-created_at")[:8]
        if not rows:
            self.msg(f"No RP experience candidates for {npc.key}.")
            return
        self.msg("\n".join(f"#{row.id} {row.status}: {row.summary}" for row in rows))

    def _promote_experience(self):
        try:
            candidate_id = int((self.args or "").strip())
        except (TypeError, ValueError):
            self.msg("Usage: llmnpc/promote <candidate id>")
            return
        candidate = RPExperienceCandidate.objects.filter(id=candidate_id).first()
        if not candidate:
            self.msg(f"No RP experience candidate #{candidate_id}.")
            return
        try:
            from llmagent.rp.memory import ExperienceError, promote

            memory = promote(candidate)
        except ExperienceError as err:
            self.msg(str(err))
            return
        self.msg(f"Promoted RP experience #{candidate.id} to memory #{memory.id}.")

    def _queue(self):
        durable = RPWakeRequest.objects.filter(status=RPWakeRequest.Status.PENDING).count()
        dispatch = get_dispatcher().snapshot()
        self.msg(
            f"RP durable pending={durable}; dispatcher in-flight={dispatch['in_flight']}/"
            f"{dispatch['max_in_flight']}, queued={dispatch['queued']}/{dispatch['max_queue']}"
        )

    def _report_reaction_result(self, result: ReactionResult):
        self.caller.msg(result.message)
        return result

    def _report_reaction_failure(self, failure):
        self.caller.msg("LLMNPC request failed.")
        return None

    def _setup(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: llmnpc/setup <npc> = <persona>")
            return
        npc = self._find(self.lhs)
        if not npc:
            return
        profile = llmagent_tools.ensure_profile(npc, persona=self.rhs)
        self.msg(f"LLMNPC profile ready for {profile.npc.key}.")

    def _find(self, raw_name):
        raw_name = (raw_name or "").strip()
        if not raw_name:
            self.msg("Which NPC?")
            return None
        return self.caller.search(raw_name)


class LLMAgentCmdSet(CmdSet):
    key = "LLMAgent CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CmdSayTo)
        self.add(CmdTalk)
        self.add(CmdLLMNPC)
        self.add(CmdLLMRegistry)
        self.add(CmdLLMPolicy)


class CmdLLMMemory(MuxCommand):
    """
    Inspect and manage durable LLM memory generation.

    Usage:
        llmmemory/status
        llmmemory/list [npc]
        llmmemory/show <request id>
        llmmemory/commit|reject|retry <request id>
    """

    key = "llmmemory"
    help_category = "LLMAgent"
    locks = "cmd:perm(Builder)"

    def func(self):
        if not _is_builder(self.caller):
            self.msg("You are not allowed to use this command.")
            return
        if "status" in self.switches or not self.switches:
            counts = {
                status: MemoryGenerationRequest.objects.filter(status=status).count()
                for status, _label in MemoryGenerationRequest.Status.choices
            }
            self.msg("Memory requests: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
            return
        if "list" in self.switches:
            query = MemoryGenerationRequest.objects.select_related("npc").order_by("-queued_at")
            if (self.args or "").strip():
                npc = self.caller.search(self.args.strip(), global_search=True)
                if not npc:
                    return
                query = query.filter(npc=npc)
            rows = list(query[:20])
            self.msg(
                "\n".join(
                    f"#{row.id} {row.npc.key} {row.source_ref} {row.status} attempts={row.attempts}"
                    for row in rows
                )
                or "No memory requests."
            )
            return
        try:
            request_id = int((self.args or "").strip())
        except (TypeError, ValueError):
            self.msg("Provide a numeric memory request id.")
            return
        request = MemoryGenerationRequest.objects.select_related("npc").filter(id=request_id).first()
        if not request:
            self.msg(f"No memory request #{request_id}.")
            return
        if "show" in self.switches:
            self.msg(
                f"#{request.id} {request.npc.key} {request.source}:{request.source_ref} {request.status}\n"
                f"events={request.evidence_event_ids} memories={request.committed_memory_ids}\n"
                f"result={request.result_json}\nerror={request.error or 'none'}"
            )
            return
        try:
            if "commit" in self.switches:
                request = memory_tools.commit_request(request_id)
            elif "reject" in self.switches:
                request = memory_tools.reject_request(request_id)
            elif "retry" in self.switches:
                request = memory_tools.retry_request(request_id)
            else:
                self.msg("Use /show, /commit, /reject, or /retry.")
                return
        except MemoryToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Memory request #{request.id} is now {request.status}.")


class CmdLLMRegistry(MuxCommand):
    """
    Inspect and change the v0.4.4 model registry.

    Usage:
        llmregistry/list
        llmregistry/show <key>
        llmregistry/plan <purpose> = <preset>
        llmregistry/set <purpose> = <preset>
        llmregistry/preset <key> = model=<model>; max_tokens=<n>; temperature=<n>
        llmregistry/probe <preset>
        llmregistry/history [purpose]
        llmregistry/rollback <change-id>
        llmregistry/bootstrap[/apply]
        llmregistry/profile <npc> = <purpose>:<preset>
    """

    key = "llmregistry"
    help_category = "LLMAgent"
    locks = "cmd:perm(Builder)"

    def func(self):
        if not _is_builder(self.caller):
            self.msg("You are not allowed to use this command.")
            return
        try:
            if "list" in self.switches or not self.switches:
                self._list()
            elif "show" in self.switches:
                self._show()
            elif "plan" in self.switches:
                self._plan()
            elif "set" in self.switches:
                self._set()
            elif "preset" in self.switches:
                self._preset()
            elif "probe" in self.switches:
                self._probe()
            elif "history" in self.switches:
                self._history()
            elif "rollback" in self.switches:
                self._rollback()
            elif "bootstrap" in self.switches:
                self._bootstrap()
            elif "profile" in self.switches:
                self._profile()
            else:
                self.msg("Use /list, /show, /plan, /set, /preset, /probe, /history, /rollback, /bootstrap, or /profile.")
        except (LLMRegistryError, ValueError) as err:
            self.msg(str(err))

    def _list(self):
        routes = list(LLMTaskRoute.objects.select_related("preset").order_by("purpose"))
        presets = list(LLMModelPreset.objects.select_related("endpoint").order_by("key"))
        self.msg(
            "Routes:\n"
            + (
                "\n".join(
                    f"  {row.purpose} -> {row.preset.key} "
                    f"({'enabled' if row.enabled else 'disabled'}, rev={row.revision})"
                    for row in routes
                )
                or "  none"
            )
            + "\nPresets:\n"
            + (
                "\n".join(
                    f"  {row.key}: {row.model} @ {row.endpoint.key} "
                    f"({'enabled' if row.enabled else 'disabled'}, rev={row.revision})"
                    for row in presets
                )
                or "  none"
            )
        )

    def _show(self):
        key = (self.args or "").strip()
        route = LLMTaskRoute.objects.select_related("preset").filter(purpose=key).first()
        preset = LLMModelPreset.objects.select_related("endpoint").filter(key=key).first()
        endpoint = LLMProviderEndpoint.objects.filter(key=key).first()
        obj = route or preset or endpoint
        if not obj:
            self.msg(f"No registry object named {key}.")
            return
        self.msg(json.dumps(registry._snapshot(obj), ensure_ascii=False, indent=2))

    def _route_pair(self):
        if not self.lhs or not self.rhs:
            raise ValueError("Use <purpose> = <preset>.")
        return self.lhs.strip(), self.rhs.strip()

    def _plan(self):
        purpose, preset = self._route_pair()
        self.msg(
            json.dumps(
                registry.plan_route_change(purpose, preset),
                ensure_ascii=False,
                indent=2,
            )
        )

    def _set(self):
        purpose, preset = self._route_pair()
        obj = registry.set_route(
            purpose,
            preset,
            actor_ref=str(self.caller),
            reason="Evennia builder command",
        )
        self.msg(f"Route {obj.purpose} now uses {obj.preset.key}; revision={obj.revision}.")

    def _preset(self):
        if not self.lhs or not self.rhs:
            raise ValueError("Use llmregistry/preset <key> = field=value; ...")
        changes = _parse_registry_preset_options(self.rhs)
        obj = registry.set_preset(
            self.lhs.strip(),
            actor_ref=str(self.caller),
            reason="Evennia builder command",
            **changes,
        )
        self.msg(f"Preset {obj.key} updated; revision={obj.revision}.")

    def _probe(self):
        deferred = registry.probe((self.args or "").strip())
        deferred.addCallbacks(
            lambda result: self.caller.msg(
                json.dumps(result, ensure_ascii=False, indent=2)
            ),
            lambda failure: self.caller.msg(
                f"Probe failed: {failure.getErrorMessage()}"
            ),
        )

    def _history(self):
        purpose = (self.args or "").strip()
        rows = LLMRegistryChange.objects.all()
        if purpose:
            rows = rows.filter(object_key__icontains=purpose)
        rows = rows[:30]
        self.msg(
            "\n".join(
                f"#{row.id} {row.object_type}:{row.object_key} "
                f"{row.source} by={row.actor_ref or 'unknown'} reason={row.reason or 'none'}"
                for row in rows
            )
            or "No registry history."
        )

    def _rollback(self):
        obj = registry.rollback(
            int((self.args or "").strip()),
            actor_ref=str(self.caller),
            reason="Evennia builder rollback",
        )
        self.msg(f"Rolled back {obj}; new revision={obj.revision}.")

    def _bootstrap(self):
        result = registry.bootstrap(apply="apply" in self.switches)
        self.msg(json.dumps(result, ensure_ascii=False, indent=2))

    def _profile(self):
        if not self.lhs or not self.rhs or ":" not in self.rhs:
            raise ValueError(
                "Use llmregistry/profile <npc> = <purpose>:<preset>."
            )
        npc = self.caller.search(self.lhs.strip(), global_search=True)
        if not npc:
            return
        profile = LLMAgentProfile.objects.filter(npc=npc, active=True).first()
        if profile is None:
            raise ValueError(f"{npc.key} has no active LLMNPC profile.")
        purpose, preset = (item.strip() for item in self.rhs.split(":", 1))
        obj = registry.set_route(
            purpose,
            preset,
            profile=profile,
            actor_ref=str(self.caller),
            reason="Evennia builder profile route command",
        )
        self.msg(
            f"Profile {npc.key} now uses {obj.preset.key} for {obj.purpose}; "
            f"revision={obj.revision}."
        )


class CmdLLMPolicy(MuxCommand):
    """
    Inspect and tune editable per-purpose LLM execution policy.

    Usage:
      llmpolicy/list
      llmpolicy/show <purpose>
      llmpolicy/set <purpose> = temperature=<n>; max_tokens=<n>;
          work_class=<key>; parallel_group=<key>; priority=<n>;
          queue_deadline_seconds=<n>; total_deadline_seconds=<n>; enabled=<bool>
      llmpolicy/history [purpose]
      llmpolicy/rollback <change-id>

    Use ``none`` to clear an optional field. Temperature and max_tokens then
    come from the selected preset; dispatch fields must remain complete.
    """

    key = "llmpolicy"
    help_category = "LLMAgent"
    locks = "cmd:perm(Builder)"

    def func(self):
        if not _is_builder(self.caller):
            self.msg("You are not allowed to use this command.")
            return
        try:
            if "list" in self.switches or not self.switches:
                self._list()
            elif "show" in self.switches:
                self._show()
            elif "set" in self.switches:
                self._set()
            elif "history" in self.switches:
                self._history()
            elif "rollback" in self.switches:
                self._rollback()
            else:
                self.msg("Use /list, /show, /set, /history, or /rollback.")
        except (LLMRegistryError, ValueError) as err:
            self.msg(str(err))

    def _list(self):
        rows = LLMPurposePolicy.objects.order_by("purpose")
        self.msg(
            "\n".join(
                f"{row.purpose}: temp={row.temperature!r} max_tokens={row.max_tokens!r} "
                f"work={row.work_class or '-'} pool={row.parallel_group or '-'} "
                f"priority={row.priority!r} queue_deadline={row.queue_deadline_seconds!r} "
                f"total_deadline={row.total_deadline_seconds!r} "
                f"enabled={row.enabled} rev={row.revision}"
                for row in rows
            )
            or "No purpose policies."
        )

    def _show(self):
        purpose = (self.args or "").strip()
        row = LLMPurposePolicy.objects.filter(purpose=purpose).first()
        if row is None:
            raise ValueError(f"No purpose policy named {purpose}.")
        self.msg(json.dumps(registry._snapshot(row), ensure_ascii=False, indent=2))

    def _set(self):
        if not self.lhs or not self.rhs:
            raise ValueError("Use llmpolicy/set <purpose> = field=value; ...")
        row = registry.set_policy(
            self.lhs.strip(),
            actor_ref=str(self.caller),
            reason="Evennia builder purpose policy command",
            **_parse_purpose_policy_options(self.rhs),
        )
        self.msg(f"Purpose policy {row.purpose} updated; revision={row.revision}.")

    def _history(self):
        query = LLMRegistryChange.objects.filter(object_type="purpose_policy")
        purpose = (self.args or "").strip()
        if purpose:
            query = query.filter(object_key=purpose)
        rows = list(query.order_by("-id")[:30])
        self.msg(
            "\n".join(
                f"#{row.id} {row.object_key} {row.source} "
                f"by={row.actor_ref or 'unknown'} reason={row.reason or 'none'}"
                for row in rows
            )
            or "No purpose policy history."
        )

    def _rollback(self):
        try:
            change_id = int((self.args or "").strip())
        except (TypeError, ValueError):
            raise ValueError("Provide a numeric purpose policy change id.") from None
        row = registry.rollback(
            change_id,
            actor_ref=str(self.caller),
            reason="Evennia builder purpose policy rollback",
        )
        self.msg(f"Purpose policy {row.purpose} rolled back; revision={row.revision}.")


def _is_builder(caller) -> bool:
    account = getattr(caller, "account", None)
    return bool(
        getattr(caller, "check_permstring", lambda perm: False)("Builder")
        or (account and getattr(account, "check_permstring", lambda perm: False)("Builder"))
    )


def _parse_registry_preset_options(raw: str) -> dict:
    result = {}
    for part in re.split(r"[;\n]", raw or ""):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError(f"Preset option must be key=value: {part}")
        key, value = (item.strip() for item in part.split("=", 1))
        key = key.lower().replace("-", "_")
        if key in {"temperature", "top_p"}:
            result[key] = float(value)
        elif key == "max_tokens":
            result[key] = int(value)
        elif key == "enabled":
            lowered = value.lower()
            if lowered not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
                raise ValueError("enabled must be true or false.")
            result[key] = lowered in {"1", "true", "yes", "on"}
        elif key in {"provider_options", "capabilities"}:
            try:
                result[key] = json.loads(value)
            except json.JSONDecodeError as err:
                raise ValueError(f"{key} must be valid JSON: {err.msg}") from None
        elif key in {"model", "response_format", "prompt_suffix"}:
            result[key] = value
        else:
            raise ValueError(f"Unknown preset option: {key}")
    if not result:
        raise ValueError("No preset options supplied.")
    return result


def _parse_purpose_policy_options(raw: str) -> dict:
    result = {}
    nullable = {
        "temperature",
        "max_tokens",
        "work_class",
        "parallel_group",
        "priority",
        "queue_deadline_seconds",
        "total_deadline_seconds",
    }
    for part in re.split(r"[;\n]", raw or ""):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise ValueError(f"Purpose policy option must be key=value: {part}")
        key, value = (item.strip() for item in part.split("=", 1))
        key = key.lower().replace("-", "_")
        if key not in nullable | {"enabled"}:
            raise ValueError(f"Unknown purpose policy option: {key}")
        if value.lower() in {"none", "null", "inherit"}:
            if key == "enabled":
                raise ValueError("enabled cannot inherit; use true or false.")
            result[key] = None
        elif key in {
            "temperature",
            "queue_deadline_seconds",
            "total_deadline_seconds",
        }:
            result[key] = float(value)
        elif key in {"max_tokens", "priority"}:
            result[key] = int(value)
        elif key == "enabled":
            result[key] = value.lower() in {"1", "true", "yes", "on"}
        else:
            result[key] = value
    if not result:
        raise ValueError("No purpose policy options supplied.")
    return result
