"""Check a saved file for surviving secrets. Any doubt raises RedactError.

Nothing found while redacting is trusted here except which pages needed OCR and
which black boxes were painted, so that the boxes can be lifted off again.
"""

from __future__ import annotations

import pymupdf

from .errors import RedactError
from .extract import EVERYWHERE, FLAGS, find_hits, page_chars
from .matching import Matcher
from .objects import find_in_objects, leftovers, page_texts
from .ocr import find_in_page, needs_ocr
from .redact import Redacted, expose_layers, open_pdf


def verify(data: bytes, matcher: Matcher, redacted: Redacted) -> None:
    try:
        _check_text(data, matcher)
        _check_pypdf(data, matcher)
        _check_objects(data, matcher)
        _check_ocr(data, matcher, redacted)
    except RedactError:
        raise
    except Exception:
        raise RedactError("verify-unchecked") from None


def _check_text(data: bytes, matcher: Matcher) -> None:
    plain = open_pdf(data)
    for doc in (plain, expose_layers(open_pdf(data))):
        for page in doc:
            if find_hits(page_chars(page), matcher):
                raise RedactError("verify-text")
            # Again with ActualText, which replaces glyphs, taking effect.
            flags = FLAGS & ~pymupdf.TEXT_IGNORE_ACTUALTEXT
            if matcher.contains(page.get_text(clip=EVERYWHERE, flags=flags)):
                raise RedactError("verify-text")
            if _has_invisible_text(page):
                raise RedactError("verify-structure")


def _has_invisible_text(page: pymupdf.Page) -> bool:
    drawn = pymupdf.mupdf.FZ_STEXT_FILLED | pymupdf.mupdf.FZ_STEXT_STROKED
    flags = FLAGS | pymupdf.TEXT_COLLECT_STYLES
    data = page.get_text("dict", clip=EVERYWHERE, flags=flags)
    return any(
        span["text"].strip() and not span["char_flags"] & drawn
        for block in data["blocks"]
        for line in block.get("lines", ())
        for span in line["spans"]
    )


def _check_pypdf(data: bytes, matcher: Matcher) -> None:
    if any(matcher.contains(text) for text in page_texts(data)):
        raise RedactError("verify-pypdf")


def _check_objects(data: bytes, matcher: Matcher) -> None:
    if leftovers(data):
        raise RedactError("verify-structure")
    if find_in_objects(data, matcher, content=True):
        raise RedactError("verify-objects")


def _check_ocr(data: bytes, matcher: Matcher, redacted: Redacted) -> None:
    """OCR again with the black boxes lifted off.

    A black box would hide pixels that were not really removed.
    """
    doc = open_pdf(data)
    for number, painted in redacted.overlays.items():
        contents = doc[number].get_contents()
        if doc.xref_stream(contents[-1]) != painted:
            raise RedactError("verify-unchecked")
        rest = " ".join(f"{xref} 0 R" for xref in contents[:-1])
        doc.xref_set_key(doc[number].xref, "Contents", f"[{rest}]")
    doc = pymupdf.open("pdf", doc.tobytes(garbage=3))
    versions = [doc]
    if doc.get_ocgs():  # layers can hide or cover each other
        exposed = pymupdf.open("pdf", doc.tobytes())
        versions.append(expose_layers(exposed))
    for version in versions:
        for page in version:
            if page.number in redacted.ocr_pages or needs_ocr(page):
                if find_in_page(page, matcher):
                    raise RedactError("verify-ocr")
