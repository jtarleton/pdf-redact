"""Read characters and their boxes from a page, in several reading orders."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

import pymupdf

from .matching import Hit, Matcher, merge

EVERYWHERE = pymupdf.INFINITE_RECT()  # includes text outside the visible page
FLAGS = (
    pymupdf.TEXT_PRESERVE_WHITESPACE
    | pymupdf.TEXT_PRESERVE_LIGATURES
    | pymupdf.TEXT_IGNORE_ACTUALTEXT  # ActualText would hide the drawn glyphs
)
UNREADABLE = "\ufffd"  # what PyMuPDF returns when a font has no usable mapping
_MAX_COLUMN_ROWS = 8  # no secret spans more lines than this

Sequence = list[tuple[str, int | None]]


@dataclass(frozen=True)
class Char:
    text: str
    box: pymupdf.Rect
    direction: tuple[float, float]
    line: int


def page_chars(page: pymupdf.Page) -> list[Char]:
    """Characters in content order, with boxes in unrotated page coordinates."""
    chars, line_number = [], 0
    data = page.get_text("rawdict", clip=EVERYWHERE, flags=FLAGS)
    for block in data["blocks"]:
        for line in block.get("lines", ()):
            line_number += 1
            direction = (round(line["dir"][0], 2), round(line["dir"][1], 2))
            for span in line["spans"]:
                for char in span["chars"]:
                    box = pymupdf.Rect(char["bbox"])
                    chars.append(Char(char["c"], box, direction, line_number))
    return chars


def _content_order(chars: list[Char]) -> Sequence:
    sequence: Sequence = []
    for i, char in enumerate(chars):
        if i and char.line != chars[i - 1].line:
            sequence.append(("\n", None))
        sequence.append((char.text, i))
    return sequence


@dataclass
class _Segment:
    """Characters on one visual row with no wide gap between them."""

    items: Sequence
    x0: float
    x1: float
    y: float
    height: float


def _rows(chars: list[Char], direction: tuple[float, float]) -> list[list[_Segment]]:
    """Group characters with one writing direction into rows, top to bottom."""
    dx, dy = direction
    length = math.hypot(dx, dy) or 1
    dx, dy = dx / length, dy / length
    placed = []
    for i, char in enumerate(chars):
        if char.direction != direction or not char.text.strip():
            continue
        # Turn the box so that the writing direction points right.
        corners = [
            (p.x * dx + p.y * dy, p.y * dx - p.x * dy)
            for p in (char.box.tl, char.box.tr, char.box.bl, char.box.br)
        ]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        height = max(max(ys) - min(ys), 0.1)
        placed.append(((min(ys) + max(ys)) / 2, min(xs), max(xs), height, i))
    placed.sort()

    grouped: list[list[tuple]] = []
    for entry in placed:
        if grouped and entry[0] - grouped[-1][0][0] < 0.4 * grouped[-1][0][3]:
            grouped[-1].append(entry)
        else:
            grouped.append([entry])

    rows = []
    for group in grouped:
        row: list[_Segment] = []
        for y, x0, x1, height, i in sorted(group, key=lambda e: e[1]):
            text = chars[i].text
            gap = x0 - row[-1].x1 if row else math.inf
            if gap > 2 * height:
                row.append(_Segment([(text, i)], x0, x1, y, height))
                continue
            if gap > 0.12 * height:
                row[-1].items.append((" ", None))
            row[-1].items.append((text, i))
            row[-1].x1 = max(row[-1].x1, x1)
        rows.append(row)
    return rows


def _column(segments: list[_Segment], start: int) -> Sequence:
    """A segment followed by the ones directly below it."""
    last, rows = segments[start], 1
    column = list(last.items)
    for below in segments[start + 1 :]:
        if below.y - last.y > 3 * last.height or rows == _MAX_COLUMN_ROWS:
            break
        overlaps = below.x0 < last.x1 and last.x0 < below.x1
        if overlaps and below.y > last.y + 0.4 * last.height:
            column += [("\n", None), *below.items]
            last, rows = below, rows + 1
    return column


def sequences(chars: list[Char]) -> Iterator[Sequence]:
    """Content order, visual rows, and each text column read downwards.

    Content order can be scrambled, and visual rows mix side-by-side columns, so
    each order finds matches that the others miss.
    """
    yield _content_order(chars)
    for direction in sorted({c.direction for c in chars}):
        rows = _rows(chars, direction)
        visual: Sequence = []
        for row in rows:
            for segment in row:
                visual += [*segment.items, (" ", None)]
            visual.append(("\n", None))
        yield visual
        segments = [segment for row in rows for segment in row]
        for start in range(len(segments)):
            yield _column(segments, start)


def find_hits(chars: list[Char], matcher: Matcher, ocr: bool = False) -> list[Hit]:
    return merge(
        hit for sequence in sequences(chars) for hit in matcher.find(sequence, ocr)
    )
