"""Opt-in whole-entry context runtime. Hosts supply authorized sources."""
from dataclasses import dataclass, field
from functools import lru_cache
import json
from llmstore.token_budget import estimate_tokens

class ContextError(ValueError):
    """A request must pause instead of silently losing required information."""


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _encode_choice_table(payload):
    """Pool repeated presentation values only when the complete table costs less."""
    best = encode(payload)
    table = payload
    columns = payload["choice_columns"]
    for key, dictionary in (("action", "choice_actions"), ("label", "choice_labels")):
        if key not in columns:
            continue
        index = columns.index(key)
        values = [row[index] for row in table["choices"]]
        if not all(isinstance(value, str) for value in values):
            continue
        pool = list(dict.fromkeys(values))
        indexed = dict(table, **{dictionary: pool}, choices=[
            row[:index] + [pool.index(row[index])] + row[index + 1:]
            for row in table["choices"]])
        compact = encode(indexed)
        if token_cost(compact) < token_cost(best):
            table, best = indexed, compact
    if "args" not in columns or not ("choice_args_schemas" in table or "choice_args_columns" in table):
        return best
    argument_index = columns.index("args")
    mixed = "choice_args_schemas" in table
    schemas = table["choice_args_schemas"] if mixed else [table["choice_args_columns"]]
    for key in dict.fromkeys(key for schema in schemas for key in schema):
        positions = []
        for row_index, row in enumerate(table["choices"]):
            arguments = row[argument_index]
            schema = schemas[arguments[0]] if mixed else schemas[0]
            if key in schema:
                positions.append((row_index, schema.index(key) + int(mixed)))
        values = [table["choices"][row][argument_index][position] for row, position in positions]
        if not values:
            continue
        # JSON identity keeps bool/int/float and nested argument types distinct.
        encoded_values = [encode(value) for value in values]
        pool_keys = list(dict.fromkeys(encoded_values))
        pool = [values[encoded_values.index(value)] for value in pool_keys]
        if len(pool) == len(values):
            continue
        indexed = dict(table, choice_args_values={**table.get("choice_args_values", {}), key: pool},
                       choices=[row[:argument_index] + [list(row[argument_index])] + row[argument_index + 1:]
                                for row in table["choices"]])
        for row, position in positions:
            indexed["choices"][row][argument_index][position] = pool_keys.index(encode(table["choices"][row][argument_index][position]))
        compact = encode(indexed)
        if token_cost(compact) < token_cost(best):
            table, best = indexed, compact
    return best


def compact_planning_choices(body):
    """Lossless presentation table; frozen commands retain their original objects."""
    payload = json.loads(body)
    choices = payload.get("choices", [])
    if not choices or any(set(row) != set(choices[0]) for row in choices):
        return body
    common = {key: value for key, value in choices[0].items()
              if key != "choice" and all(row[key] == value for row in choices)}
    columns = [key for key in choices[0] if key not in common]
    payload["choice_defaults"] = common
    payload["choice_columns"] = columns
    payload["choices"] = [[row[key] for key in columns] for row in choices]
    table = _encode_choice_table(payload)
    if "args" not in columns or any(not isinstance(row["args"], dict) for row in choices):
        return table
    schemas = []
    schema_indexes = []
    for row in choices:
        keys = list(row["args"])
        schema = next((i for i, existing in enumerate(schemas) if set(existing) == set(keys)), None)
        if schema is None:
            schema = len(schemas)
            schemas.append(keys)
        schema_indexes.append(schema)
    mixed = len(schemas) > 1
    if not mixed and not schemas[0]:
        return table
    # Mixed rows start args with a schema index; absent fields stay absent.
    argument_table = dict(payload, **({"choice_args_schemas": schemas} if mixed else
                                     {"choice_args_columns": schemas[0]}))
    arg_index = columns.index("args")
    arguments = [[row["args"][key] for key in schemas[schema]]
                 for row, schema in zip(choices, schema_indexes)]
    argument_table["choices"] = [
        values[:arg_index] + [([schema] if mixed else []) + args] + values[arg_index + 1:]
        for values, schema, args in zip(payload["choices"], schema_indexes, arguments)]
    compact = _encode_choice_table(argument_table)
    best = compact if token_cost(compact) < token_cost(table) else table
    prefixes = []
    for schema, keys in enumerate(schemas):
        aligned = []
        for key in keys:
            values = [row["args"][key] for row, index in zip(choices, schema_indexes) if index == schema]
            prefix = values[0] if all(isinstance(value, str) for value in values) else ""
            for value in values[1:] if prefix else []:
                while not value.startswith(prefix):
                    prefix = prefix[:-1]
            aligned.append(prefix)
        prefixes.append(aligned)
    if not any(prefix for aligned in prefixes for prefix in aligned):
        return best
    # Each string restores its aligned prefix; non-string values remain exact.
    prefixed_table = dict(argument_table, **({"choice_args_schema_prefixes": prefixes} if mixed else
                                           {"choice_args_prefixes": prefixes[0]}))
    prefixed_table["choices"] = [
        values[:arg_index] + [([schema] if mixed else []) + [value[len(prefix):] if prefix else value
                              for prefix, value in zip(prefixes[schema], args)]] + values[arg_index + 1:]
        for values, schema, args in zip(payload["choices"], schema_indexes, arguments)]
    prefixed = _encode_choice_table(prefixed_table)
    return prefixed if token_cost(prefixed) < token_cost(best) else best


@lru_cache(maxsize=2048)
def token_cost(text, counter="stack.mixed.v1"):
    if counter != "stack.mixed.v1":
        raise ContextError("未知上下文计数器")
    return estimate_tokens(text)


@dataclass(frozen=True)
class Entry:
    key: str
    kind: str
    subject: str
    body: str
    source: str
    revision: str = "1"
    access: tuple = ()  # Empty means public, otherwise observer keys.
    tags: tuple = ()
    valid: bool = True
    score: int = 0

    def render(self):
        return f"[{self.kind} {self.key} subject={self.subject} source={self.source} revision={self.revision}]\n{self.body}"

    def readable(self, actor):
        return self.valid and (not self.access or actor in self.access)


@dataclass(frozen=True)
class Binding:
    key: str = ""
    kind: str = ""
    count: int = 1
    revision: str = ""
    subject: str = ""
    tags: tuple = ()

    def matches(self, entry):
        return ((not self.key or entry.key == self.key) and (not self.kind or entry.kind == self.kind)
                and (not self.subject or entry.subject == self.subject)
                and all(tag in entry.tags for tag in self.tags))


@dataclass
class Result:
    state: str
    entries: list = field(default_factory=list)
    trace: list = field(default_factory=list)
    budgets: dict = field(default_factory=dict)
    sections: dict = field(default_factory=dict)

    @property
    def text(self):
        return "\n".join(e.render() for e in self.entries)


def select_engine(name, entries, bindings, budget, actor, owned, trace, *, continuous=False):
    """Required entries first; optional knowledge skips, history keeps a suffix."""
    selected = []
    seen = set()
    used = 0
    unique = {}
    for entry in entries:
        if entry.key in unique and unique[entry.key] != entry:
            raise ContextError(f"条目标识冲突：{entry.key}")
        unique[entry.key] = entry
    entries = list(unique.values())
    for binding in bindings:
        matches = [e for e in entries if binding.matches(e)]
        if len(matches) != binding.count:
            raise ContextError(f"{name} 必选条目数量不符：{binding.key or binding.kind}")
        for entry in matches:
            if not entry.readable(actor):
                raise ContextError(f"{name} 必选条目无权读取或已失效：{entry.key}")
            if binding.revision and entry.revision != binding.revision:
                raise ContextError(f"{name} 必选条目版本冲突：{entry.key}")
            if entry.key not in owned and entry.key not in seen:
                used += token_cost(entry.render()) + 1
                selected.append(entry)
                trace.append({"engine": name, "key": entry.key, "reason": "required"})
            seen.add(entry.key)
    if used > budget:
        raise ContextError(f"{name} 必选条目超出手工预算（{used}/{budget}），请调整配置")
    optional = [e for e in entries if e.key not in seen and e.key not in owned]
    if not continuous:
        optional.sort(key=lambda e: (-e.score, e.key))
    for entry in optional:
        reason = "selected"
        cost = token_cost(entry.render()) + 1
        if not entry.readable(actor):
            reason = "access_or_validity"
        elif used + cost > budget:
            reason = "budget"
        else:
            selected.append(entry)
            seen.add(entry.key)
            used += cost
        trace.append({"engine": name, "key": entry.key, "reason": reason, "cost": cost})
        if continuous and reason != "selected":
            break
    if continuous:
        selected.reverse()
    owned.update(e.key for e in selected)
    return selected, used


@dataclass(frozen=True)
class ContextEngine:
    """One domain. History sources must supply complete turns, newest first."""
    name: str
    bindings: tuple = ()
    continuous: bool = False


def _nonnegative(value, name):
    if type(value) is not int or value < 0:
        raise ContextError(f'{name} must be a non-negative integer')
    return value


def assemble(*, state, actor, sources, engines, states, budgets, capacity,
             output_reserve, safety=1024, wrapper=1024, extra_engines=()):
    """Read-only assembly; no host settings, ORM queries, or command execution.

    sources(name) returns Entry objects already projected by the host. An empty
    access tuple explicitly means public. Mandatory bindings never bypass access.
    Conditional domains are named explicitly in extra_engines and cost a budget.
    """
    if state not in states:
        raise ContextError(f'Unknown request state: {state}')
    names = list(states[state]) + list(extra_engines)
    if len(names) != len(set(names)) or any(name not in engines for name in names):
        raise ContextError('Duplicate or unknown context engine')
    for name in names:
        if engines[name].name != name or name not in budgets:
            raise ContextError(f'Invalid engine registration or missing budget: {name}')
        _nonnegative(budgets[name], name)
    capacity = _nonnegative(capacity, 'capacity')
    reserves = sum(_nonnegative(value, key) for key, value in
                   [('output_reserve', output_reserve), ('safety', safety), ('wrapper', wrapper)])
    if sum(budgets[name] for name in names) + reserves > capacity:
        raise ContextError('Engine budgets and reserves exceed request capacity')
    result = Result(state)
    owned, identities = set(), {}
    for name in names:
        entries = list(sources(name))
        for entry in entries:
            if not isinstance(entry, Entry) or not entry.key or not entry.body:
                raise ContextError('Sources must provide non-empty, stable Entry objects')
            identity = (entry.render(), tuple(entry.access), entry.valid)
            if entry.key in identities and identities[entry.key] != identity:
                raise ContextError(f'Conflicting context entry: {entry.key}')
            identities[entry.key] = identity
        engine = engines[name]
        bindings = list(engine.bindings)
        bindings.extend(Binding(key=e.key) for e in entries if 'required' in e.tags)
        selected, used = select_engine(name, entries, bindings, budgets[name], actor,
                                       owned, result.trace, continuous=engine.continuous)
        result.sections[name] = selected
        result.entries.extend(selected)
        result.budgets[name] = used
    return result


def validate_messages(messages, *, capacity, output_reserve, safety=1024):
    """Check exact outgoing messages, including transport suffix and retry text."""
    if not isinstance(messages, list) or not messages:
        raise ContextError('A complete non-empty message list is required')
    used = token_cost(encode(messages)) + _nonnegative(output_reserve, 'output_reserve')
    used += _nonnegative(safety, 'safety')
    if used > _nonnegative(capacity, 'capacity'):
        raise ContextError('Complete model request exceeds capacity')
    return used


def freeze(sources, names):
    """Detached JSON-ready input snapshot; authorization remains a host duty."""
    from dataclasses import asdict
    return {name: [asdict(entry) for entry in sources(name)] for name in names}


def restore(snapshot, *, revalidate):
    """Reject changed/revoked entries before reusing a frozen request.

    The required callback verifies current permission and source/body revision.
    No current data is substituted for the original snapshot.
    """
    result = {}
    for name, rows in snapshot.items():
        result[name] = []
        for row in rows:
            values = dict(row)
            for field_name in ('access', 'tags'):
                values[field_name] = tuple(values.get(field_name, ()))
            entry = Entry(**values)
            if not revalidate(entry):
                raise ContextError(f'Frozen entry was changed or revoked: {entry.key}')
            result[name].append(entry)
    return result
