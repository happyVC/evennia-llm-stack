"""Read-only LLMStore source for host-driven context, with fail-closed scopes."""
from llmstore.services import active_entries
from llmstore.runtime import Entry


def entries(*, character, location=None, account=None, entry_types=(), text='', authorize=None):
    """No selection side effects or last_used_at writes; host owns extra knowledge rules.

    authorize(row) may further RESTRICT access; it cannot grant unsupported scopes.
    Dynamic game facts should be projected separately, never copied here as lore.
    """
    npc_id = getattr(character, 'pk', None)
    if npc_id is None:
        raise ValueError('A concrete observer is required')
    rows = active_entries().filter(include_in_context=True).exclude(memory_state__in=['forgotten', 'superseded'])
    if entry_types:
        rows = rows.filter(entry_type__in=entry_types)
    if text:
        from django.db.models import Q
        rows = rows.filter(Q(title__icontains=text) | Q(body__icontains=text))
    result = []
    for row in rows.order_by('id'):
        if row.scope not in {'global', 'character', 'npc', 'room', 'account'} or row.condition:
            continue
        if row.visibility not in {'public', 'private', 'llm_only', 'room'}:
            continue
        if row.scope in {'character', 'npc'} or row.visibility in {'private', 'llm_only'}:
            if row.character_id != npc_id:
                continue
        if row.character_id and row.character_id != npc_id:
            continue
        if row.scope == 'room' or row.visibility == 'room':
            if not row.location_id or row.location_id != getattr(location, 'pk', None):
                continue
        if row.account_id and row.account_id != getattr(account, 'pk', None):
            continue
        if row.scope == 'account' and not row.account_id:
            continue
        # Unknown host conditions are never assumed satisfied.
        if row.metadata.get('knowledge') and authorize is None:
            continue
        if authorize is not None and not authorize(row):
            continue
        result.append(Entry(f'llmstore:{row.pk}', row.metadata.get('kind', row.entry_type),
            str(row.character_id or 'world'), row.body, f'llmstore:{row.pk}',
            revision=row.updated_at.isoformat(), access=(str(npc_id),),
            score=row.priority * 10 + row.importance, tags=tuple(row.keys)))
    return result
