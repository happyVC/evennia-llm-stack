from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .context import ContextAssembler, ContextRequest, ContextResult
from .importers import PackImportReport, import_pack
from .models import LLMStore
from .schemas import LLMStorePackValidationError
from .services import (
    LLMStoreValidationError,
    LORE_ENTRY_TYPES,
    apply_memory_write,
    apply_generated_memory,
    create_manual_note,
    create_world_lore,
    ensure_demo_world_lore,
    is_builder,
    search_entries,
    rebuild_generated_summary,
)


class LLMStoreToolError(ValueError):
    """Raised when a caller asks the LLMStore tool facade to do invalid work."""


@dataclass(frozen=True, slots=True)
class EntryUpdateResult:
    entry: LLMStore
    changed: bool


class LLMStoreTools:
    """
    Stable in-game tool facade for LLM context, lore, and memory features.

    Other game modules should prefer this facade over importing command classes.
    Commands remain thin text adapters around these methods.
    """

    def assemble_context(
        self,
        *,
        character,
        account=None,
        location=None,
        target=None,
        input_text: str = "",
        command_name: str = "",
        token_budget: int = 1600,
        mode: str = "character_basic",
        recent_events: tuple[object, ...] = (),
        purpose: str = "",
    ) -> ContextResult:
        request = ContextRequest(
            character=character,
            account=account or getattr(character, "account", None),
            location=location if location is not None else getattr(character, "location", None),
            target=target,
            input_text=input_text,
            command_name=command_name,
            token_budget=token_budget,
            recent_events=recent_events,
            purpose=str(purpose or ""),
        )
        return ContextAssembler().assemble(request, mode=mode)

    def remember(self, *, caller, body: str, target=None) -> LLMStore:
        try:
            return create_manual_note(caller, body, target=target)
        except LLMStoreValidationError as err:
            raise LLMStoreToolError(str(err)) from err

    def search_lore(self, query: str, *, limit: int = 10) -> list[LLMStore]:
        return search_entries(query, entry_types=LORE_ENTRY_TYPES, limit=limit)

    def get_entry(self, entry_id: int | str) -> LLMStore:
        try:
            normalized_id = int(str(entry_id).strip())
        except (TypeError, ValueError):
            raise LLMStoreToolError("Please provide a numeric LLMStore entry id.") from None
        try:
            return LLMStore.objects.get(id=normalized_id)
        except LLMStore.DoesNotExist:
            raise LLMStoreToolError(f"No LLMStore entry #{normalized_id}.") from None

    def create_lore(
        self,
        *,
        title: str,
        body: str,
        keys: list[str] | None = None,
        scope: str = LLMStore.Scope.GLOBAL,
        caller=None,
        require_builder: bool = True,
    ) -> LLMStore:
        self._require_builder(caller, require_builder=require_builder)
        try:
            return create_world_lore(title=title, body=body, keys=keys, scope=scope)
        except LLMStoreValidationError as err:
            raise LLMStoreToolError(str(err)) from err

    def set_keys(self, *, entry_id: int | str, keys: list[str], caller=None, require_builder: bool = True) -> EntryUpdateResult:
        self._require_builder(caller, require_builder=require_builder)
        entry = self.get_entry(entry_id)
        cleaned = [str(key).strip() for key in keys if str(key).strip()]
        changed = entry.keys != cleaned
        if changed:
            entry.keys = cleaned
            entry.save(update_fields=["keys", "updated_at"])
        return EntryUpdateResult(entry=entry, changed=changed)

    def set_scope(self, *, entry_id: int | str, scope: str, caller=None, require_builder: bool = True) -> EntryUpdateResult:
        self._require_builder(caller, require_builder=require_builder)
        scope = scope.strip().lower()
        valid = {choice[0] for choice in LLMStore.Scope.choices}
        if scope not in valid:
            raise LLMStoreToolError(f"Invalid scope: {scope}")
        entry = self.get_entry(entry_id)
        changed = entry.scope != scope
        if changed:
            entry.scope = scope
            entry.save(update_fields=["scope", "updated_at"])
        return EntryUpdateResult(entry=entry, changed=changed)

    def set_enabled(self, *, entry_id: int | str, enabled: bool, caller=None, require_builder: bool = True) -> EntryUpdateResult:
        self._require_builder(caller, require_builder=require_builder)
        entry = self.get_entry(entry_id)
        status = LLMStore.Status.ACTIVE if enabled else LLMStore.Status.DISABLED
        changed = entry.status != status
        if changed:
            entry.status = status
            entry.save(update_fields=["status", "updated_at"])
        return EntryUpdateResult(entry=entry, changed=changed)

    def ensure_demo_lore(self, *, caller=None, require_builder: bool = True) -> LLMStore:
        self._require_builder(caller, require_builder=require_builder)
        return ensure_demo_world_lore()

    def apply_memory(self, data: dict[str, Any], *, actor=None, location=None):
        return apply_memory_write(data, actor=actor, location=location)

    def apply_generated_memory(
        self,
        data: dict[str, Any],
        *,
        actor,
        source_namespace: str,
        source_ref: str,
        request_id: int,
    ):
        return apply_generated_memory(
            data,
            actor=actor,
            source_namespace=source_namespace,
            source_ref=source_ref,
            request_id=request_id,
        )

    def rebuild_generated_summary(self, *, actor, source_namespace: str, interval: int = 7):
        return rebuild_generated_summary(actor=actor, source_namespace=source_namespace, interval=interval)

    def import_pack(self, data_or_path, *, caller=None, require_builder: bool = True) -> PackImportReport:
        self._require_builder(caller, require_builder=require_builder)
        try:
            return import_pack(data_or_path)
        except LLMStorePackValidationError as err:
            raise LLMStoreToolError(str(err)) from err

    def _require_builder(self, caller, *, require_builder: bool) -> None:
        if require_builder and not is_builder(caller):
            raise LLMStoreToolError("Only Builders can edit lore.")


tools = LLMStoreTools()
