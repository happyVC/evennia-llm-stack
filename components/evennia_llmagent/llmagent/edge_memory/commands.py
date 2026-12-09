from __future__ import annotations

import json

from django.conf import settings
from evennia import CmdSet
from evennia.commands.default.muxcommand import MuxCommand
from evennia.utils.search import search_object

from llmagent.models import (
    MemoryEpoch,
    MemoryRecallTrace,
    MemoryRetainOperation,
    MemorySpace,
)

from .facade import EdgeMemoryError, facade


class CmdEdgeMemory(MuxCommand):
    """
    Inspect and control the v0.7 Edge Memory control plane.

    Usage:
      llmmemory/status
      llmmemory/health
      llmmemory/epoch
      llmmemory/guard
      llmmemory/spaces [<npc>]
      llmmemory/operations [<npc>]
      llmmemory/recalls [<npc>]
      llmmemory/trace <id>
      llmmemory/retain <npc> = receipts=1,2; events=3,4; source=sleep-1
      llmmemory/inherit <npc> = from=<epoch>; memory=<id>; type=core; reason=<why>; text=<body>
      llmmemory/rotate [fresh|core_only|selected] = <reason>
      llmmemory/branch <parent-epoch-uuid> [fresh|core_only|selected] = <reason>
      llmmemory/guard-init = <trusted first-install reason>

    All Edge Memory diagnostics are Builder-only because banks and evidence
    traces are private cognition data.
    """

    key = "llmmemory"
    aliases = ["llmmemory/status"]
    locks = "cmd:perm(Builder)"
    help_category = "LLM"

    def func(self):
        if not self.caller.check_permstring("Builder"):
            self.caller.msg("Builder permission is required for Edge Memory.")
            return
        switches = {value.lower() for value in self.switches}
        try:
            if not switches or "status" in switches:
                self._status()
            elif "health" in switches:
                self._health()
            elif "epoch" in switches:
                self._epoch()
            elif "guard" in switches:
                self._guard()
            elif "guard-init" in switches:
                self._guard_init()
            elif "spaces" in switches:
                self._spaces()
            elif "operations" in switches:
                self._operations()
            elif "recalls" in switches:
                self._recalls()
            elif "trace" in switches:
                self._trace()
            elif "retain" in switches:
                self._retain()
            elif "inherit" in switches:
                self._inherit()
            elif "rotate" in switches:
                self._rotate()
            elif "branch" in switches:
                self._branch()
            else:
                self.caller.msg(
                    "Use /status, /health, /epoch, /spaces, /operations, "
                    "/recalls, /trace, /retain, /inherit, /guard, "
                    "/guard-init, /rotate, or /branch."
                )
        except (EdgeMemoryError, ValueError) as err:
            self.caller.msg(str(err))

    def _status(self):
        epochs = {
            status: MemoryEpoch.objects.filter(status=status).count()
            for status, _label in MemoryEpoch.Status.choices
        }
        retains = {
            status: MemoryRetainOperation.objects.filter(status=status).count()
            for status, _label in MemoryRetainOperation.Status.choices
        }
        recalls = {
            status: MemoryRecallTrace.objects.filter(status=status).count()
            for status, _label in MemoryRecallTrace.Status.choices
        }
        self.caller.msg(
            f"Edge Memory enabled={bool(getattr(settings, 'LLMAGENT_EDGE_MEMORY_ENABLED', False))} "
            f"backend={getattr(settings, 'LLMAGENT_MEMORY_BACKEND', 'hindsight')} "
            f"game={getattr(settings, 'LLMAGENT_MEMORY_GAME_UID', '') or '<unset>'}\n"
            f"Epoch guard: {facade.epoch_guard_status()}\n"
            f"Epochs: {_counts(epochs)}\n"
            f"Spaces: {MemorySpace.objects.count()}\n"
            f"Retain: {_counts(retains)}\n"
            f"Recall: {_counts(recalls)}"
        )

    def _health(self):
        deferred = facade.backend_health()
        deferred.addCallbacks(
            lambda result: self.caller.msg(
                f"backend={result.backend} healthy={result.healthy} "
                f"status={result.status} detail={result.detail or '-'} "
                f"trace={json.dumps(result.trace, ensure_ascii=False, sort_keys=True)}"
            ),
            lambda failure: self.caller.msg(
                f"Edge Memory health failed: {failure.getErrorMessage()[:1000]}"
            ),
        )

    def _epoch(self):
        rows = MemoryEpoch.objects.all()[:30]
        self.caller.msg(
            "\n".join(
                f"#{row.id} {row.epoch_uid} game={row.game_uid} "
                f"status={row.status} parent={row.parent_id or '-'} "
                f"policy={row.inherit_policy} reason={row.reset_reason or '-'}"
                for row in rows
            )
            or "No MemoryEpoch rows."
        )

    def _guard(self):
        self.caller.msg(
            json.dumps(
                facade.epoch_guard_status(),
                ensure_ascii=False,
                sort_keys=True,
            )
        )

    def _guard_init(self):
        reason = (self.rhs or self.args).strip()
        self.caller.msg(
            json.dumps(
                facade.initialize_epoch_guard(reason=reason),
                ensure_ascii=False,
                sort_keys=True,
            )
        )

    def _spaces(self):
        query = MemorySpace.objects.select_related(
            "epoch", "owner_object"
        ).order_by("-id")
        npc = self._optional_npc()
        if npc is not None:
            query = query.filter(owner_object=npc)
        self.caller.msg(
            "\n".join(
                f"#{row.id} owner={getattr(row.owner_object, 'key', '-')}"
                f"/{row.owner_uid} epoch={row.epoch.epoch_uid} "
                f"backend={row.backend} bank={row.external_bank_id} status={row.status}"
                for row in query[:30]
            )
            or "No MemorySpace rows."
        )

    def _operations(self):
        query = MemoryRetainOperation.objects.select_related(
            "npc", "space"
        ).order_by("-id")
        npc = self._optional_npc()
        if npc is not None:
            query = query.filter(npc=npc)
        self.caller.msg(
            "\n".join(
                f"#{row.id} npc={row.npc.key} document={row.document_id} "
                f"status={row.status} attempts={row.attempts} "
                f"operation={row.external_operation_id or row.operation_uuid} "
                f"evidence={row.evidence_refs} error={row.error[:160] or '-'}"
                for row in query[:30]
            )
            or "No retain operations."
        )

    def _recalls(self):
        query = MemoryRecallTrace.objects.select_related(
            "npc", "space"
        ).order_by("-id")
        npc = self._optional_npc()
        if npc is not None:
            query = query.filter(npc=npc)
        self.caller.msg(
            "\n".join(
                f"#{row.id} npc={row.npc.key} purpose={row.purpose} "
                f"query={row.query_hash[:12]} status={row.status} "
                f"results={row.result_count} injected={bool(row.injected_at)} "
                f"latency_ms={row.latency_ms} error={row.error[:160] or '-'}"
                for row in query[:30]
            )
            or "No recall traces."
        )

    def _trace(self):
        value = int(self.args.strip().lstrip("#"))
        recall = MemoryRecallTrace.objects.select_related(
            "npc", "space__epoch"
        ).filter(id=value).first()
        if recall is not None:
            self.caller.msg(
                f"Recall #{recall.id} npc={recall.npc.key} status={recall.status}\n"
                f"epoch={recall.space.epoch.epoch_uid} bank={recall.space.external_bank_id}\n"
                f"query_hash={recall.query_hash} results={recall.result_refs}\n"
                f"backend_trace={recall.backend_trace}\n"
                f"error={recall.error or '-'}"
            )
            return
        retain = MemoryRetainOperation.objects.select_related(
            "npc", "space__epoch"
        ).filter(id=value).first()
        if retain is None:
            self.caller.msg(f"No Recall or Retain trace #{value}.")
            return
        self.caller.msg(
            f"Retain #{retain.id} npc={retain.npc.key} status={retain.status}\n"
            f"epoch={retain.space.epoch.epoch_uid} bank={retain.space.external_bank_id}\n"
            f"document={retain.document_id} operation={retain.external_operation_id or retain.operation_uuid}\n"
            f"evidence={retain.evidence_refs} backend_trace={retain.backend_trace}\n"
            f"error={retain.error or '-'}"
        )

    def _retain(self):
        npc = self._required_npc(self.lhs)
        values = _pairs(self.rhs)
        operation = facade.queue_sleep_retain(
            npc=npc,
            receipt_ids=_ids(values.get("receipts", "")),
            activity_event_ids=_ids(values.get("events", "")),
            source_ref=values.get("source", ""),
            trigger=values.get("trigger", "builder"),
        )
        if operation is None:
            self.caller.msg("No Edge Memory retain was queued.")
        else:
            self.caller.msg(
                f"Retain #{operation.id} {operation.document_id} is {operation.status}."
            )

    def _inherit(self):
        npc = self._required_npc(self.lhs)
        values = _pairs(self.rhs)
        operation = facade.queue_inherited_memory(
            npc=npc,
            derived_from_epoch=values.get("from", ""),
            derived_from_memory_id=values.get("memory", ""),
            memory_type=values.get("type", "experience"),
            transfer_reason=values.get("reason", ""),
            text=values.get("text", ""),
        )
        self.caller.msg(
            f"Inheritance Retain #{operation.id} "
            f"{operation.document_id} is {operation.status}."
        )

    def _rotate(self):
        policy = (self.lhs or self.args or "fresh").strip().lower()
        reason = (self.rhs or "").strip()
        epoch = facade.rotate_epoch(
            reason=reason,
            inherit_policy=policy,
            metadata={"actor": str(self.caller), "command": "rotate"},
        )
        self.caller.msg(
            f"Active MemoryEpoch is now {epoch.epoch_uid}; "
            f"parent={epoch.parent_id or '-'} policy={epoch.inherit_policy}."
        )

    def _branch(self):
        parts = (self.lhs or "").split()
        if not parts:
            raise EdgeMemoryError(
                "Use llmmemory/branch <parent-epoch-uuid> [policy] = <reason>."
            )
        parent_uid = parts[0]
        policy = parts[1].lower() if len(parts) > 1 else "fresh"
        epoch = facade.branch_epoch(
            parent_epoch=parent_uid,
            reason=self.rhs,
            inherit_policy=policy,
            metadata={"actor": str(self.caller), "command": "branch"},
        )
        self.caller.msg(
            f"Branched MemoryEpoch {epoch.epoch_uid} from "
            f"{epoch.parent.epoch_uid}; policy={epoch.inherit_policy}."
        )

    def _optional_npc(self):
        value = self.args.strip()
        return self._required_npc(value) if value else None

    @staticmethod
    def _required_npc(value):
        matches = search_object(str(value or "").strip())
        if len(matches) != 1:
            raise EdgeMemoryError(f"Expected one NPC, found {len(matches)}.")
        return matches[0]


class EdgeMemoryCmdSet(CmdSet):
    key = "Edge Memory CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CmdEdgeMemory())


def _counts(values):
    return ", ".join(f"{key}={value}" for key, value in values.items())


def _pairs(raw):
    result = {}
    for part in str(raw or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise EdgeMemoryError(f"Expected key=value, got: {part}")
        key, value = part.split("=", 1)
        result[key.strip().lower()] = value.strip()
    return result


def _ids(raw):
    if not str(raw or "").strip():
        return ()
    try:
        return tuple(
            int(value.strip().lstrip("#"))
            for value in str(raw).split(",")
            if value.strip()
        )
    except ValueError:
        raise EdgeMemoryError("Receipt and ActivityEvent ids must be integers") from None
