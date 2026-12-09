from __future__ import annotations

import json

from evennia import CmdSet
from evennia.commands.default.muxcommand import MuxCommand
from evennia.utils.search import search_object

from llmagent.models import RPBeat, RPObservationReceipt, RPScene

from .facade import facade


class CmdRPScene(MuxCommand):
    """
    Inspect Scene Authority or replay your own receipts.

    Usage:
      rpscene/status [<scope>]
      rpscene/replay [<scene-id>]
      rpscene/members <scene-id>
      rpscene/facts <beat-id>
      rpscene/views <beat-id>
      rpscene/receipt <beat-id> = <observer>

    Full members, canonical facts, view routing, and another object's Receipt
    require Builder permission.
    """

    key = "rpscene"
    aliases = ["rpscene/status"]
    locks = "cmd:all()"
    help_category = "LLM"

    def func(self):
        switches = {value.lower() for value in self.switches}
        if not switches or "status" in switches:
            self._status()
            return
        if "replay" in switches:
            self._replay()
            return
        if not self.caller.check_permstring("Builder"):
            self.caller.msg("Builder permission is required for Scene Authority audit data.")
            return
        if "members" in switches:
            self._members()
        elif "facts" in switches:
            self._facts()
        elif "views" in switches:
            self._views()
        elif "receipt" in switches:
            self._receipt()
        else:
            self.caller.msg("Use /status, /replay, /members, /facts, /views, or /receipt.")

    def _status(self):
        query = self.args.strip()
        if query and not self.caller.check_permstring("Builder"):
            self.caller.msg("Builder permission is required to inspect another scope.")
            return
        scope = self.caller.location
        if query:
            matches = search_object(query)
            if len(matches) != 1:
                self.caller.msg(f"Expected one Scene scope, found {len(matches)}.")
                return
            scope = matches[0]
        if scope is None:
            self.caller.msg("You have no current Scene scope.")
            return
        scenes = list(
            RPScene.objects.filter(
                scope_object=scope,
                status=RPScene.Status.ACTIVE,
            ).order_by("id")
        )
        if not scenes:
            self.caller.msg(f"No active Scene in {scope.key}.")
            return
        lines = [f"Active Scenes in {scope.key}:"]
        for scene in scenes:
            member = scene.members.filter(object=self.caller, active=True).first()
            membership = (
                f"{member.role}/{member.presence}, submit={member.can_submit}"
                if member
                else "not a member"
            )
            lines.append(
                f"#{scene.id} kind={scene.scene_kind} status={scene.status} "
                f"rev={scene.revision} beat={scene.current_beat_index} "
                f"membership={membership}"
            )
        self.caller.msg("\n".join(lines))

    def _replay(self):
        scene = None
        value = self.args.strip().lstrip("#")
        if value:
            try:
                scene = RPScene.objects.get(id=int(value))
            except (ValueError, RPScene.DoesNotExist):
                self.caller.msg("Unknown Scene id.")
                return
        delivered = facade.replay_receipts(observer=self.caller, scene=scene)
        self.caller.msg(f"Replayed {len(delivered)} of your Scene Receipt(s).")

    def _members(self):
        scene = self._scene_arg()
        if scene is None:
            return
        lines = [f"Scene #{scene.id} members (rev={scene.revision}):"]
        for member in scene.members.select_related("object").order_by("id"):
            lines.append(
                f"#{member.object_id} {member.object.key} role={member.role} "
                f"presence={member.presence} active={member.active} "
                f"submit={member.can_submit} joined_rev={member.joined_revision} "
                f"joined_seq={member.joined_input_seq} eligible_beat={member.eligible_beat_index}"
            )
        self.caller.msg("\n".join(lines))

    def _facts(self):
        beat = self._beat_arg()
        if beat is None:
            return
        try:
            resolution = beat.resolution
        except Exception:
            self.caller.msg(f"Beat #{beat.id} has no Resolution.")
            return
        self.caller.msg(
            f"Beat #{beat.id} canonical facts:\n"
            f"{json.dumps(resolution.canonical_facts, ensure_ascii=False, sort_keys=True)}"
        )

    def _views(self):
        beat = self._beat_arg()
        if beat is None:
            return
        lines = [f"Beat #{beat.id} Observation Views:"]
        for receipt in beat.observation_receipts.select_related("observer").order_by(
            "view_hash",
            "observer_id",
        ):
            lines.append(
                f"observer=#{receipt.observer_id} {receipt.observer.key} "
                f"view={receipt.view_hash} facts={receipt.fact_refs} "
                f"delivery={receipt.delivery_status}"
            )
        self.caller.msg("\n".join(lines))

    def _receipt(self):
        lhs, rhs = self._split()
        try:
            beat = RPBeat.objects.get(id=int(lhs.lstrip("#")))
        except (ValueError, RPBeat.DoesNotExist):
            self.caller.msg("Unknown Beat id.")
            return
        matches = search_object(rhs)
        if len(matches) != 1:
            self.caller.msg(f"Expected one observer, found {len(matches)}.")
            return
        receipt = RPObservationReceipt.objects.filter(
            beat=beat,
            observer=matches[0],
        ).first()
        if receipt is None:
            self.caller.msg("No Receipt exists for that Beat and observer.")
            return
        self.caller.msg(
            f"Receipt #{receipt.id} beat=#{beat.id} observer=#{receipt.observer_id}\n"
            f"view_hash={receipt.view_hash}\n"
            f"facts={receipt.fact_refs}\n"
            f"modalities={receipt.modalities}\n"
            f"identified={receipt.identified_entities}\n"
            f"redactions={receipt.redactions}\n"
            f"text={receipt.emission_text}"
        )

    def _scene_arg(self):
        value = self.args.strip().lstrip("#")
        try:
            return RPScene.objects.get(id=int(value))
        except (ValueError, RPScene.DoesNotExist):
            self.caller.msg("Unknown Scene id.")
            return None

    def _beat_arg(self):
        value = self.args.strip().lstrip("#")
        try:
            return RPBeat.objects.get(id=int(value), scene__isnull=False)
        except (ValueError, RPBeat.DoesNotExist):
            self.caller.msg("Unknown Scene Beat id.")
            return None

    def _split(self):
        if "=" not in self.args:
            return self.args.strip(), ""
        lhs, rhs = self.args.split("=", 1)
        return lhs.strip(), rhs.strip()


class SceneAuthorityCmdSet(CmdSet):
    key = "Scene Authority CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CmdRPScene())
