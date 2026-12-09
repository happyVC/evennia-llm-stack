from __future__ import annotations

import json

from evennia import CmdSet
from evennia.commands.default.muxcommand import MuxCommand
from evennia.utils.evtable import EvTable

from llmstore.services import DEMO_LORE_TITLE
from llmstore.tools import LLMStoreToolError, tools as llmstore_tools
from llmstore.blueprints import ContextBlueprintError, blueprint_service
from llmstore.models import ContextBlueprint, ContextBlueprintChange


class CmdContext(MuxCommand):
    """
    Preview LLM context for yourself or a target.

    Usage:
        context
        context <target>
        context/why <target>
    """

    key = "context"
    help_category = "LLM"

    def func(self):
        caller = self.caller
        target = caller
        if self.args:
            found = caller.search(self.args)
            if not found:
                return
            target = found

        result = llmstore_tools.assemble_context(
            character=caller,
            account=getattr(caller, "account", None),
            location=getattr(caller, "location", None),
            target=target,
            input_text=self.raw,
            command_name=self.cmdstring,
        )
        if "why" in self.switches:
            self.msg(result.trace.render())
        else:
            self.msg(result.text)


class CmdRemember(MuxCommand):
    """
    Store a manual memory for LLM context.

    Usage:
        remember <text>
        remember/about <target> = <text>
    """

    key = "remember"
    help_category = "LLM"

    def func(self):
        caller = self.caller
        target = None
        body = self.args
        if "about" in self.switches:
            if not self.rhs:
                self.msg("Usage: remember/about <target> = <text>")
                return
            target = caller.search(self.lhs)
            if not target:
                return
            body = self.rhs
        if not body:
            self.msg("Remember what?")
            return

        try:
            entry = llmstore_tools.remember(caller=caller, body=body, target=target)
        except LLMStoreToolError as err:
            self.msg(str(err))
            return
        if target:
            self.msg(f"Remembered #{entry.id} about {target.get_display_name(caller)}.")
        else:
            self.msg(f"Remembered #{entry.id}.")


class CmdLore(MuxCommand):
    """
    Search and manage LLM world knowledge.

    Usage:
        lore/search <query>
        lore/show <id>
        lore/create <title> = <body>
        lore/keys <id> = key1, key2
        lore/scope <id> = global|room|character|faction
        lore/enable <id>
        lore/disable <id>
        lore/import <path>
        lore/demo
    """

    key = "lore"
    help_category = "LLM"

    def func(self):
        if "search" in self.switches:
            self._search()
        elif "show" in self.switches:
            self._show()
        elif "create" in self.switches:
            self._create()
        elif "keys" in self.switches:
            self._keys()
        elif "scope" in self.switches:
            self._scope()
        elif "enable" in self.switches:
            self._set_enabled(True)
        elif "disable" in self.switches:
            self._set_enabled(False)
        elif "import" in self.switches:
            self._import()
        elif "demo" in self.switches:
            self._demo()
        else:
            self.msg("Usage: lore/search <query> or lore/show <id>")

    def _search(self):
        query = self.args.strip()
        if not query:
            self.msg("Search for what?")
            return
        entries = llmstore_tools.search_lore(query)
        if not entries:
            self.msg("No lore entries found.")
            return
        table = EvTable("ID", "Type", "Title", "Excerpt", border="rows")
        for entry in entries:
            excerpt = (entry.summary or entry.body).replace("\n", " ")[:80]
            table.add_row(entry.id, entry.entry_type, entry.title or entry.body[:40], excerpt)
        self.msg(str(table))
        self.msg("Use lore/show <id> for full text.")

    def _show(self):
        entry = self._get_entry(self.args)
        if not entry:
            return
        keys = ", ".join(entry.keys or [])
        self.msg(
            f"|w#{entry.id} {entry.title or entry.entry_type}|n\n"
            f"Type: {entry.entry_type} Source: {entry.source_type} Scope: {entry.scope}\n"
            f"Keys: {keys or 'none'}\n"
            f"{entry.body}"
        )

    def _create(self):
        if not self.lhs or not self.rhs:
            self.msg("Usage: lore/create <title> = <body>")
            return
        try:
            entry = llmstore_tools.create_lore(title=self.lhs, body=self.rhs, caller=self.caller)
        except LLMStoreToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Created lore #{entry.id}: {entry.title}")

    def _keys(self):
        try:
            result = llmstore_tools.set_keys(
                entry_id=self.lhs,
                keys=[part.strip() for part in self.rhs.split(",")],
                caller=self.caller,
            )
        except LLMStoreToolError as err:
            self.msg(str(err))
            return
        entry = result.entry
        self.msg(f"Updated keys for lore #{entry.id}.")

    def _scope(self):
        try:
            result = llmstore_tools.set_scope(entry_id=self.lhs, scope=self.rhs, caller=self.caller)
        except LLMStoreToolError as err:
            self.msg(str(err))
            return
        entry = result.entry
        self.msg(f"Updated scope for lore #{entry.id} to {entry.scope}.")

    def _set_enabled(self, enabled: bool):
        try:
            result = llmstore_tools.set_enabled(entry_id=self.args, enabled=enabled, caller=self.caller)
        except LLMStoreToolError as err:
            self.msg(str(err))
            return
        entry = result.entry
        self.msg(f"{'Enabled' if enabled else 'Disabled'} lore #{entry.id}.")

    def _import(self):
        path = self.args.strip()
        if not path:
            self.msg("Usage: lore/import <path>")
            return
        try:
            report = llmstore_tools.import_pack(path, caller=self.caller)
        except LLMStoreToolError as err:
            self.msg(str(err))
            return
        self.msg(
            f"Imported pack: created={report.created} updated={report.updated} "
            f"skipped={report.skipped} errors={len(report.errors)}"
        )
        for error in report.errors[:5]:
            self.msg(f"Import error: {error}")

    def _demo(self):
        try:
            entry = llmstore_tools.ensure_demo_lore(caller=self.caller)
        except LLMStoreToolError as err:
            self.msg(str(err))
            return
        self.msg(f"Demo lore ready #{entry.id}: {DEMO_LORE_TITLE}")

    def _get_entry(self, raw_id):
        try:
            return llmstore_tools.get_entry(raw_id)
        except LLMStoreToolError as err:
            self.msg(str(err))
            return None


class CmdLLMContext(MuxCommand):
    """
    Manage purpose-aware Context Blueprints.

    Usage:
        llmcontext/list
        llmcontext/show <purpose>
        llmcontext/bootstrap[/apply]
        llmcontext/provider <purpose> = <provider>:on|off; order=<n>; tokens=<n>; options=<json>
        llmcontext/budget <purpose> = <tokens>
        llmcontext/system <purpose> = <text>
        llmcontext/prefix <purpose> = <text>
        llmcontext/enable|disable <purpose>
        llmcontext/history [purpose]
        llmcontext/rollback <change-id>

    Builder-only context composition, budget, and prompt-template controls.
    """

    key = "llmcontext"
    help_category = "LLM"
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
            elif "bootstrap" in self.switches:
                self._bootstrap()
            elif "provider" in self.switches:
                self._provider()
            elif "budget" in self.switches:
                self._budget()
            elif "system" in self.switches:
                self._text("system_prompt")
            elif "prefix" in self.switches:
                self._text("prompt_prefix")
            elif "enable" in self.switches:
                self._enabled(True)
            elif "disable" in self.switches:
                self._enabled(False)
            elif "history" in self.switches:
                self._history()
            elif "rollback" in self.switches:
                self._rollback()
            else:
                self.msg("Use /list, /show, /bootstrap, /provider, /budget, /system, /prefix, /enable, /disable, /history, or /rollback.")
        except (ContextBlueprintError, ValueError, json.JSONDecodeError) as err:
            self.msg(str(err))

    @property
    def actor_ref(self):
        return str(self.caller)

    def _list(self):
        purposes = set(blueprint_service.configured())
        purposes.update(ContextBlueprint.objects.values_list("purpose", flat=True))
        if not purposes:
            self.msg("No Context Blueprints are configured.")
            return
        lines = []
        for purpose in sorted(purposes):
            resolved = blueprint_service.resolve(purpose)
            lines.append(
                f"{purpose}: source={resolved.source} rev={resolved.revision} "
                f"budget={resolved.token_budget or 'caller'} providers={len([row for row in resolved.providers if row.enabled])}"
            )
        self.msg("\n".join(lines))

    def _show(self):
        resolved = blueprint_service.resolve(self.args.strip())
        if resolved is None:
            raise ContextBlueprintError(f"No Context Blueprint is configured for purpose: {self.args.strip()}")
        self.msg(json.dumps(resolved.snapshot(), ensure_ascii=False, indent=2))

    def _bootstrap(self):
        apply = "apply" in self.switches
        plan = blueprint_service.bootstrap(apply=apply, actor_ref=self.actor_ref)
        prefix = "Applied" if apply else "Plan"
        self.msg(prefix + ":\n" + "\n".join(f"  {row['purpose']}: {row['action']}" for row in plan))

    def _provider(self):
        purpose = self.lhs.strip()
        if not purpose or not self.rhs.strip():
            raise ValueError("Use llmcontext/provider <purpose> = <provider>:on|off; order=<n>; tokens=<n>.")
        parts = [part.strip() for part in self.rhs.split(";") if part.strip()]
        head = parts.pop(0)
        if ":" in head:
            provider_key, state = (item.strip() for item in head.split(":", 1))
            if state.lower() not in {"on", "off", "true", "false", "1", "0"}:
                raise ValueError("Provider state must be on or off.")
            enabled = state.lower() in {"on", "true", "1"}
        else:
            provider_key, enabled = head, None
        values = {"enabled": enabled}
        for part in parts:
            if "=" not in part:
                raise ValueError(f"Provider option must be key=value: {part}")
            key, value = (item.strip() for item in part.split("=", 1))
            key = key.lower()
            if key == "order":
                values["order"] = int(value)
            elif key in {"tokens", "token_limit"}:
                values["token_limit"] = int(value)
            elif key == "options":
                values["options"] = json.loads(value)
            else:
                raise ValueError(f"Unknown provider option: {key}")
        row = blueprint_service.set_provider(
            purpose,
            provider_key,
            actor_ref=self.actor_ref,
            **values,
        )
        self.msg(f"Updated {purpose} provider {provider_key}; revision={row.revision}.")

    def _budget(self):
        if not self.lhs.strip() or not self.rhs.strip():
            raise ValueError("Use llmcontext/budget <purpose> = <tokens>.")
        row = blueprint_service.set_budget(self.lhs.strip(), int(self.rhs.strip()), actor_ref=self.actor_ref)
        self.msg(f"Updated {row.purpose} budget to {row.token_budget}; revision={row.revision}.")

    def _text(self, field):
        if not self.lhs.strip():
            raise ValueError(f"Use llmcontext/{'system' if field == 'system_prompt' else 'prefix'} <purpose> = <text>.")
        row = blueprint_service.set_text(self.lhs.strip(), field, self.rhs, actor_ref=self.actor_ref)
        self.msg(f"Updated {row.purpose} {field}; revision={row.revision}.")

    def _enabled(self, enabled):
        purpose = self.args.strip()
        if not purpose:
            raise ValueError("Provide a Context Blueprint purpose.")
        row = blueprint_service.set_enabled(purpose, enabled, actor_ref=self.actor_ref)
        self.msg(f"{'Enabled' if enabled else 'Disabled'} {row.purpose}; revision={row.revision}.")

    def _history(self):
        rows = ContextBlueprintChange.objects.all()
        purpose = self.args.strip()
        if purpose:
            rows = rows.filter(purpose=purpose)
        rows = rows[:20]
        self.msg(
            "\n".join(
                f"#{row.id} {row.purpose} rev={row.revision} actor={row.actor_ref or '-'} reason={row.reason or '-'}"
                for row in rows
            )
            or "No Context Blueprint history."
        )

    def _rollback(self):
        row = blueprint_service.rollback(int(self.args.strip()), actor_ref=self.actor_ref)
        self.msg(f"Rolled back {row.purpose}; revision={row.revision}.")


def _is_builder(caller) -> bool:
    account = getattr(caller, "account", None)
    return bool(
        getattr(caller, "check_permstring", lambda perm: False)("Builder")
        or (account and getattr(account, "check_permstring", lambda perm: False)("Builder"))
    )


class LLMStoreCmdSet(CmdSet):
    key = "LLMStore CmdSet"

    def at_cmdset_creation(self):
        super().at_cmdset_creation()
        self.add(CmdContext)
        self.add(CmdRemember)
        self.add(CmdLore)
        self.add(CmdLLMContext)
