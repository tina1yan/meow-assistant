"""Lightweight fuzzy matching for local list search boxes.

Matching tolerates whitespace/punctuation, multiple keywords in any order,
non-contiguous characters (bounded subsequence), and a single wrong character
for longer queries.  It stays pure Python so desktop UI startup remains fast.
"""
from __future__ import annotations

import re
import unicodedata

_SEPARATORS = re.compile(
    r"[\s\u3000·•・._\-—–/\\|,，。.:：;；!！?？、'\"“”‘’()（）\[\]【】《》<>{}]+"
)


def normalize_text(value) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold()


def compact_text(value: str) -> str:
    return _SEPARATORS.sub("", normalize_text(value))


def _compact_normalized(normalized: str) -> str:
    return _SEPARATORS.sub("", normalized)


def _bounded_subsequence(needle: str, haystack: str, max_span: int) -> bool:
    if len(needle) < 2 or len(haystack) < len(needle):
        return False
    start = 0
    attempts = 0
    while attempts < 32:
        attempts += 1
        first = haystack.find(needle[0], start)
        if first < 0:
            return False
        end = first + max_span
        index = first
        for char in needle[1:]:
            index = haystack.find(char, index + 1, end)
            if index < 0:
                break
        else:
            return True
        start = first + 1
    return False


def _contains_one_substitution(needle: str, haystack: str) -> bool:
    """True when a same-length window differs by at most one character."""
    size = len(needle)
    if size < 4 or len(haystack) < size:
        return False
    # Avoid pathological work on very large fields.
    haystack = haystack[:512]
    last = len(haystack) - size
    for start in range(last + 1):
        mismatches = 0
        for offset, char in enumerate(needle):
            if haystack[start + offset] != char:
                mismatches += 1
                if mismatches > 1:
                    break
        else:
            return True
    return False


class FuzzyQuery:
    """Prepared query; create once per filter pass and call match() per row."""

    def __init__(self, text):
        raw = normalize_text(text).strip()
        tokens = []
        for part in raw.split():
            token = compact_text(part)
            if token:
                tokens.append(token)
        self.tokens = tuple(tokens)

    @property
    def empty(self) -> bool:
        return not self.tokens

    def _token_matches(self, token: str, fields: tuple[str, ...]) -> bool:
        # 1) direct / punctuation & whitespace-insensitive substring
        for compact in fields:
            if token in compact:
                return True
        # 2) characters in order, with gaps limited to avoid wild matches
        if len(token) >= 2:
            span = max(len(token) * 3, len(token) + 4)
            for compact in fields:
                if _bounded_subsequence(token, compact, span):
                    return True
        # 3) typo tolerance for longer queries (one wrong character)
        if len(token) >= 4:
            for compact in fields:
                if _contains_one_substitution(token, compact):
                    return True
        return False

    def match(self, fields) -> bool:
        if self.empty:
            return True
        prepared = []
        for value in fields:
            if value is None:
                continue
            norm = normalize_text(value)
            if not norm:
                continue
            compact = _compact_normalized(norm)
            if compact:
                prepared.append(compact)
        if not prepared:
            return False
        fields_tuple = tuple(prepared)
        return all(self._token_matches(token, fields_tuple) for token in self.tokens)


def fuzzy_match(text, fields) -> bool:
    return FuzzyQuery(text).match(fields)


__all__ = ["FuzzyQuery", "compact_text", "fuzzy_match", "normalize_text"]