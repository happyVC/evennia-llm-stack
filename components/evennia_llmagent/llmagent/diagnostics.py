"""Bounded, process-local records of model submission attempts for local maintenance."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
from threading import Lock
import json
import uuid
from llmagent.client import _append_prompt_suffix

_records = deque(maxlen=20)
_lock = Lock()
MAX_BYTES = 2_000_000


def record(family, state, actor, config, system, prompt, *, details=None):
    return record_messages(family, state, actor, config,
                           [{"role": "system", "content": system},
                            {"role": "user", "content": _append_prompt_suffix(prompt, config.prompt_suffix)}],
                           details=details)


def record_messages(family, state, actor, config, messages, *, details=None):
    item = {
        "id": uuid.uuid4().hex, "at": datetime.now(timezone.utc).isoformat(),
        "family": family, "state": state, "actor": actor, "model": config.model,
        "status": "submission_attempt", "system": messages[0]["content"],
        "prompt": messages[-1]["content"], "messages": messages,
        "output_reserve": config.max_tokens, "details": details or {},
    }
    size = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
    if size > MAX_BYTES:
        return  # Diagnostics cannot truncate or obstruct a production request.
    with _lock:
        _records.append(deepcopy(item))
        while sum(len(json.dumps(row, ensure_ascii=False).encode("utf-8")) for row in _records) > MAX_BYTES:
            _records.popleft()
    return item["id"]


def record_response(record_id, message, usage):
    """Attach backend evidence; absence of a cache metric is not a cache hit."""
    with _lock:
        for item in _records:
            if item["id"] == record_id:
                update = {"response": message, "response_usage": usage}
                if len(json.dumps({**item, **update}, ensure_ascii=False).encode("utf-8")) <= MAX_BYTES:
                    item.update(deepcopy(update))
                break
        while sum(len(json.dumps(row, ensure_ascii=False).encode("utf-8")) for row in _records) > MAX_BYTES:
            _records.popleft()


def recent():
    with _lock:
        return deepcopy(list(reversed(_records)))
