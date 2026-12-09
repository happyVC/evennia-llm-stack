from __future__ import annotations

from math import ceil


def estimate_tokens(text: str) -> int:
    """Conservatively estimate mixed-language tokens without a model tokenizer.

    ASCII prose is commonly close to four characters per token. CJK and other
    non-ASCII characters are often one token each (and sometimes more), so the
    old blanket ``len(text) / 4`` estimate could under-count Chinese prompts by
    roughly four times. The UTF-8 floor also keeps emoji and other wide code
    points from becoming artificially cheap.
    """

    normalized = str(text or "")
    if not normalized:
        return 1
    ascii_count = sum(1 for char in normalized if ord(char) < 128)
    non_ascii_count = len(normalized) - ascii_count
    language_estimate = non_ascii_count + ceil(ascii_count / 4)
    utf8_estimate = ceil(len(normalized.encode("utf-8")) / 4)
    return max(1, language_estimate, utf8_estimate)


def truncate_text(text: str, token_budget: int, *, suffix: str = "…") -> str:
    """Return the longest prefix that fits the conservative token budget."""

    normalized = str(text or "").strip()
    budget = max(0, int(token_budget or 0))
    if not normalized or budget <= 0:
        return ""
    if estimate_tokens(normalized) <= budget:
        return normalized

    suffix = str(suffix or "")
    if suffix and estimate_tokens(suffix) > budget:
        suffix = ""
    low, high = 0, len(normalized)
    best = suffix
    while low <= high:
        middle = (low + high) // 2
        candidate = normalized[:middle].rstrip()
        if middle < len(normalized):
            candidate += suffix
        if candidate and estimate_tokens(candidate) <= budget:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    return best
