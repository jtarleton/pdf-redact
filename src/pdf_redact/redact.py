"""Flatten, sanitize and redact one document, entirely in memory."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

import pymupdf
from pypdf.generic import ContentStream, DictionaryObject

from .errors import RedactError
from .extract import Char, find_hits, page_chars
from .matching import Matcher
from .objects import find_in_objects
from .ocr import OcrHit, count, find_in_page, is_complex, needs_ocr

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

# Anything not listed here is dropped, so unknown features cannot leak.
_CATALOG_KEYS = {"Type", "Pages", "Version", "OCProperties"}
_PAGE_KEYS = {
    "Type", "Parent", "Contents", "Resources", "MediaBox", "CropBox", "Rotate",
    "UserUnit", "Group",
}  # fmt: skip
_TREE_KEYS = {
    "Type", "Parent", "Kids", "Count", "Resources", "MediaBox", "CropBox", "Rotate",
}  # fmt: skip
_OBJECT_KEYS_TO_DROP = (
    "Metadata", "PieceInfo", "LastModified", "Alternates", "OPI", "AF", "ActualText",
    "Alt", "StructParent", "StructParents", "Measure", "PtData",
)  # fmt: skip
_HIDDEN_TEXT_KEYS = ("/ActualText", "/Alt", "/E", "/Lang")
_PARKED_LAYERS = "PdfRedactLayers"
_WHOLE_PAGE = pymupdf.Rect(-100000, -100000, 100000, 100000)
_MAX_ROUNDS = 3


@dataclass
class Redacted:
    data: bytes
    counts: Counter[str] = field(default_factory=Counter)  # found on the pages
    other: Counter[str] = field(default_factory=Counter)  # metadata, hidden text...
    ocr_pages: list[int] = field(default_factory=list)
    overlays: dict[int, bytes] = field(default_factory=dict)  # black boxes, by page


def open_pdf(data: bytes) -> pymupdf.Document:
    try:
        doc = pymupdf.open("pdf", data)
    except Exception:
        raise RedactError("corrupt") from None
    if doc.needs_pass:
        raise RedactError("encrypted")
    if doc.xref_get_key(-1, "Encrypt")[0] != "null":
        raise RedactError("permission-restricted")
    if not doc.is_pdf or doc.is_repaired or doc.page_count == 0:
        raise RedactError("corrupt")
    return doc


def _reopen(doc: pymupdf.Document) -> pymupdf.Document:
    """Write and reload, so that dropped objects are really gone."""
    return pymupdf.open("pdf", doc.tobytes(garbage=3))


def _keep_only(doc: pymupdf.Document, xref: int, allowed: set[str]) -> None:
    for key in doc.xref_get_keys(xref):
        if key not in allowed:
            doc.xref_set_key(xref, key, "null")


def expose_layers(doc: pymupdf.Document, parked: bool = False) -> pymupdf.Document:
    """Reload with all layers showing. PyMuPDF skips text in hidden layers.

    `parked` keeps the layer settings under another name for restore_layers().
    """
    root = doc.pdf_catalog()
    kind, value = doc.xref_get_key(root, "OCProperties")
    if kind == "null":
        return doc
    if parked:
        doc.xref_set_key(root, _PARKED_LAYERS, value)
    doc.xref_set_key(root, "OCProperties", "null")
    return _reopen(doc)


def _restore_layers(doc: pymupdf.Document) -> None:
    root = doc.pdf_catalog()
    kind, value = doc.xref_get_key(root, _PARKED_LAYERS)
    if kind != "null":
        doc.xref_set_key(root, "OCProperties", value)
        doc.xref_set_key(root, _PARKED_LAYERS, "null")


def _wrap_layered_images(doc: pymupdf.Document) -> None:
    """Move each image's layer link to a form around it.

    Redaction rebuilds images without that link, which would make an image in a
    hidden layer visible. Forms keep theirs.
    """
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "Subtype")[1] != "/Image":
            continue
        kind, layer = doc.xref_get_key(xref, "OC")
        if kind == "null":
            continue
        image = doc.get_new_xref()
        doc.update_object(image, "<<>>")
        doc.xref_copy(xref, image)
        doc.xref_set_key(image, "OC", "null")
        doc.update_object(
            xref,
            f"<</Type/XObject/Subtype/Form/BBox[0 0 1 1]/OC {layer}"
            f"/Resources<</XObject<</Im {image} 0 R>>>>>>",
        )
        doc.update_stream(xref, b"/Im Do", new=True)


def _strip_marked_text(doc: pymupdf.Document) -> None:
    """Remove replacement text, which extraction uses in place of the glyphs."""
    wanted = re.compile(rb"/(ActualText|Alt|E|Lang)\b")
    streams = []
    for page in doc:
        parts = page.get_contents()
        if any(wanted.search(doc.xref_stream(x) or b"") for x in parts):
            page.clean_contents()  # joins the parts, which may split mid-token
            streams += page.get_contents()
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "Subtype")[1] == "/Form":
            if wanted.search(doc.xref_stream(xref) or b""):
                streams.append(xref)
    for xref in streams:
        content = ContentStream(None, None)
        content.set_data(doc.xref_stream(xref))
        for operands, operator in content.operations:
            if operator in (b"BDC", b"DP"):
                for operand in operands:
                    if isinstance(operand, DictionaryObject):
                        for key in _HIDDEN_TEXT_KEYS:
                            operand.pop(key, None)
        content.operations = list(content.operations)  # forces re-serialization
        doc.update_stream(xref, content.get_data())


def _sanitize(doc: pymupdf.Document) -> pymupdf.Document:
    """Flatten forms and annotations, then drop everything but page content."""
    not_shown = pymupdf.PDF_ANNOT_IS_HIDDEN | pymupdf.PDF_ANNOT_IS_NO_VIEW
    for page in doc:
        for xref, *_ in page.annot_xrefs():
            kind, flags = doc.xref_get_key(xref, "F")
            if kind == "int" and int(flags) & not_shown:
                # bake() drops hidden ones but would make "no view" ones visible.
                doc.xref_set_key(xref, "F", str(pymupdf.PDF_ANNOT_IS_HIDDEN))
    doc.bake()

    doc.xref_set_key(-1, "Info", "null")
    _keep_only(doc, doc.pdf_catalog(), _CATALOG_KEYS)
    page_xrefs = {doc.page_xref(n) for n in range(doc.page_count)}
    for xref in range(1, doc.xref_length()):
        if xref in page_xrefs:
            _keep_only(doc, xref, _PAGE_KEYS)
        elif doc.xref_get_key(xref, "Type")[1] == "/Pages":
            _keep_only(doc, xref, _TREE_KEYS)
        else:
            keys = doc.xref_get_keys(xref)
            for key in _OBJECT_KEYS_TO_DROP:
                if key in keys:
                    doc.xref_set_key(xref, key, "null")

    _strip_marked_text(doc)
    _wrap_layered_images(doc)
    doc = expose_layers(_reopen(doc), parked=True)
    for page in doc:
        page.add_redact_annot(_WHOLE_PAGE, fill=False, cross_out=False)
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.PDF_REDACT_TEXT_REMOVE_INVISIBLE,
        )
    return _reopen(doc)


def _band(char: Char) -> pymupdf.Rect:
    """The middle of a character box.

    Redaction removes every character it touches, and boxes on tightly spaced
    lines overlap, so only the middle of the target is used.
    """
    box = pymupdf.Rect(char.box)
    dx, dy = abs(char.direction[0]), abs(char.direction[1])
    along, across = 0.1, 0.35
    x = box.width * (along * dx + across * dy)
    y = box.height * (along * dy + across * dx)
    # Combining marks can have an empty box; a redaction needs some area.
    return box + (x - 0.05, y - 0.05, 0.05 - x, 0.05 - y)


def _black_box(char: Char) -> pymupdf.Rect:
    box = pymupdf.Rect(char.box)
    if abs(char.direction[0]) > abs(char.direction[1]):
        trim = box.height * 0.15
        return pymupdf.Rect(box.x0, box.y0 + trim, box.x1, box.y1 - trim)
    trim = box.width * 0.15
    return pymupdf.Rect(box.x0 + trim, box.y0, box.x1 - trim, box.y1)


def _redact_text(page: pymupdf.Page, matcher: Matcher):
    """Remove matching text once. Returns (labels found, boxes to paint)."""
    chars = page_chars(page)
    hits = find_hits(chars, matcher)
    if not hits:
        return [], []
    targets = [chars[i] for i in sorted(set().union(*(h.indexes for h in hits)))]
    for char in targets:
        page.add_redact_annot(_band(char), fill=False, cross_out=False)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
        graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
        text=pymupdf.PDF_REDACT_TEXT_REMOVE,
    )
    return [h.label for h in hits], [_black_box(c) for c in targets if c.text.strip()]


def _redact_ocr(page: pymupdf.Page, hits: list[OcrHit]) -> list[pymupdf.Rect]:
    """Blank the pixels, outlines and text at each match. Returns the boxes."""
    boxes = []
    for hit in hits:
        for box in hit.boxes:
            pad = 0.15 * min(box.width, box.height) + 0.5  # OCR boxes are approximate
            boxes.append(box + (-pad, -pad, pad, pad))
    graphics = pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED
    for drawing in page.get_drawings():
        if is_complex(drawing) and any(drawing["rect"].intersects(b) for b in boxes):
            # Possibly letter outlines, where one shape can hold a whole line.
            graphics = pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
    chars = page_chars(page)
    for box in boxes:
        page.add_redact_annot(box, fill=False, cross_out=False)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
        graphics=graphics,
        text=pymupdf.PDF_REDACT_TEXT_NONE,
    )
    # Text under a match looks like a secret but did not extract as one. It is
    # removed separately, by narrower boxes, so that adjacent lines survive.
    under = [
        c for c in chars if any(b.contains((c.box.tl + c.box.br) / 2) for b in boxes)
    ]
    for char in under:
        page.add_redact_annot(_band(char), fill=False, cross_out=False)
    if under:
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
            text=pymupdf.PDF_REDACT_TEXT_REMOVE,
        )
    return boxes


def _paint(page: pymupdf.Page, boxes: list[pymupdf.Rect]) -> bytes:
    """Draw black boxes in a content stream of their own and return it.

    The verifier removes this stream again to look underneath.
    """
    shape = page.new_shape()
    for box in boxes:
        shape.draw_rect(box)
    shape.finish(color=None, fill=(0, 0, 0), width=0)
    shape.commit(overlay=True)
    return page.parent.xref_stream(page.get_contents()[-1])


def redact(data: bytes, matcher: Matcher, use_ocr: bool = True) -> Redacted:
    doc = open_pdf(data)
    try:
        other = find_in_objects(data, matcher, content=False)
    except Exception:
        raise RedactError("corrupt") from None
    before: Counter[str] = Counter()
    for page in doc:
        before.update(h.label for h in find_hits(page_chars(page), matcher))

    if doc.is_repaired:  # damage can also surface while reading pages
        raise RedactError("corrupt")

    doc = _sanitize(doc)
    result = Redacted(b"")
    boxes: dict[int, list[pymupdf.Rect]] = {}
    for number in range(doc.page_count):
        if needs_ocr(doc[number]):
            if not use_ocr:
                raise RedactError("needs-ocr")
            result.ocr_pages.append(number)
    for number in range(doc.page_count):
        painted = boxes.setdefault(number, [])
        for _ in range(_MAX_ROUNDS):  # removal can bring a new match together
            labels, found = _redact_text(doc[number], matcher)
            if not labels:
                break
            result.counts.update(labels)
            painted += found
        if number not in result.ocr_pages:
            continue
        for _ in range(_MAX_ROUNDS):  # what OCR misses once it can catch later
            hits = find_in_page(doc[number], matcher)
            if not hits:
                break
            result.counts.update(count(hits))
            painted += _redact_ocr(doc[number], hits)

    # Hidden text is already gone, so count it from the difference.
    result.other = other + (before - result.counts)
    for number, painted in boxes.items():
        if painted:
            result.overlays[number] = _paint(doc[number], painted)
    for page in doc:  # applying redactions leaves an empty list behind
        doc.xref_set_key(page.xref, "Annots", "null")
    _restore_layers(doc)
    # Never an incremental save: that would keep the old content.
    result.data = doc.tobytes(garbage=4, deflate=True)
    return result

