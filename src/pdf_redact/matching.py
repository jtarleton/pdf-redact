"""Find secrets in text. Knows nothing about PDFs.

Text arrives as (string, index) pairs, where the index identifies a character
box on a page. Normalizing keeps the index of every output character, so a match
leads straight back to the boxes to redact.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from .secrets import Secret

_SIMPLIFY = {
    **dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-"),
    **{0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'},
}

# Characters OCR commonly confuses. Used on OCR text only.
_LOOKALIKES = {
    "0": "0oqd",
    "1": "1li|!",
    "2": "2z",
    "5": "5s",
    "6": "6b",
    "8": "8b",
    "9": "9gq",
    "o": "o0",
    "l": "l1i|",
    "i": "i1l|",
    "s": "s5",
    "b": "b86",
    "z": "z2",
}

_NUMERIC = re.compile(r"[0-9\s\-.()+]+")
_LONG = 8  # from this length, whitespace is allowed between any two characters
_RAW_DIGITS, _RAW_TEXT = 9, 6  # shortest secrets to look for in undecoded bytes


@dataclass(frozen=True)
class Hit:
    label: str
    indexes: frozenset[int]


def normalize(items: Iterable[tuple[str, int | None]]) -> tuple[str, list[int | None]]:
    """Fold case, width, accents, dashes and spaces; keep newlines."""
    text: list[str] = []
    indexes: list[int | None] = []
    for source, index in items:
        for char in unicodedata.normalize("NFKD", source).translate(_SIMPLIFY):
            if char in "\n\r":
                folded = "\n"
            elif char.isspace():
                folded = " "
            elif unicodedata.category(char) in ("Mn", "Cf", "Cc"):
                continue  # accents, zero-width characters, soft hyphens
            else:
                folded = char.casefold()
            text.append(folded)
            indexes.extend([index] * len(folded))
    return "".join(text), indexes


def _fold(value: str) -> str:
    return normalize([(value, None)])[0]


def significant(value: str) -> str:
    return "".join(c for c in _fold(value) if c.isalnum())


def _char(char: str, fuzzy: bool) -> str:
    if fuzzy and char in _LOOKALIKES:
        return "[" + re.escape(_LOOKALIKES[char]) + "]"
    return re.escape(char)


def _compile(value: str, fuzzy: bool) -> re.Pattern[str]:
    folded = _fold(value).strip()
    if _NUMERIC.fullmatch(folded):
        digits = [_char(c, fuzzy) for c in folded if c.isdigit()]
        body = r"[\s\-.()]{0,4}".join(digits)
        return re.compile("(?<![0-9])" + body + "(?![0-9])")

    # A space or hyphen in the secret matches any mix of them, or none. A comma
    # is optional, because a line break often replaces it in an address.
    words = [w for w in re.split(r"[\s,\-]+", folded) if w]

    def build(between_chars: str) -> str:
        return r"[\s,\-]*".join(
            between_chars.join(_char(c, fuzzy) for c in word) for word in words
        )

    if len(significant(value)) >= _LONG:
        body = build(r"\s*(?:-\n\s*)?")
    else:
        # Loose spacing would find "Ann" in "can now", so short secrets must be
        # either solid or evenly spaced out, as in one character per form box.
        body = "(?:" + build(r"(?:-\n)?") + "|" + build(r"\s+") + ")"
    before = "(?<![0-9])" if words[0][0].isdigit() else ""
    after = "(?![0-9])" if words[-1][-1].isdigit() else ""
    return re.compile(before + body + after)


class Matcher:
    def __init__(self, secrets: Iterable[Secret]):
        self._patterns = [
            (
                s.label,
                bool(_NUMERIC.fullmatch(_fold(s.value).strip())),
                len(significant(s.value)),
                _compile(s.value, False),
                _compile(s.value, True),
            )
            for s in secrets
        ]

    def _spans(self, text: str, ocr: bool):
        for label, numeric, _, exact, fuzzy in self._patterns:
            for match in (fuzzy if ocr else exact).finditer(text):
                if ocr and numeric:
                    # "lois" is not 1015: most characters must be real digits.
                    chars = [c for c in match.group() if c.isalnum() or c in "|!"]
                    if 2 * sum(c.isdigit() for c in chars) < len(chars):
                        continue
                yield label, match.start(), match.end()

    def find(
        self, items: Iterable[tuple[str, int | None]], ocr: bool = False
    ) -> list[Hit]:
        text, indexes = normalize(items)
        return [
            Hit(label, frozenset(i for i in indexes[a:b] if i is not None))
            for label, a, b in self._spans(text, ocr)
        ]

    def labels(self, text: str, ocr: bool = False) -> list[str]:
        """The label of each match in plain text."""
        return [label for label, _, _ in self._spans(_fold(text), ocr)]

    def raw_labels(self, data: bytes) -> list[str]:
        """Matches in undecoded bytes, for secrets too long to occur by chance."""
        text = data.replace(b"\0", b"").decode("latin-1").lower()
        return [
            label
            for label, numeric, size, exact, _ in self._patterns
            if size >= (_RAW_DIGITS if numeric else _RAW_TEXT)
            for _ in exact.finditer(text)
        ]

    def contains(self, text: str, ocr: bool = False) -> bool:
        return bool(self.labels(text, ocr))

    def mask(self, name: str, replacement=lambda label: "[" + label + "]") -> str:
        """Replace each secret in a file or directory name with its label."""
        hits = self.find((" " if c == "_" else c, i) for i, c in enumerate(name))
        spans = sorted((min(h.indexes), -max(h.indexes), h.label) for h in hits)
        out, position = [], 0
        for start, negative_end, label in spans:
            if start >= position:
                out += [name[position:start], replacement(label)]
            position = max(position, 1 - negative_end)
        return "".join(out) + name[position:]


def merge(hits: Iterable[Hit]) -> list[Hit]:
    """Join hits for the same label that share characters.

    The same text is searched in several reading orders, so one occurrence can be
    found more than once.
    """
    merged: list[Hit] = []
    for hit in hits:
        indexes = hit.indexes
        rest = []
        for other in merged:
            if other.label == hit.label and other.indexes & indexes:
                indexes |= other.indexes
            else:
                rest.append(other)
        merged = [*rest, Hit(hit.label, indexes)]
    return merged
