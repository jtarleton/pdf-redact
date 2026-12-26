"""Read text from pixels, for pages where the PDF text is not the whole story.

Each page is read twice: once as rendered, and once image by image. The second
pass finds text that rendering hides, such as images that are cropped, turned
sideways or covered by another object.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .errors import RedactError
from .extract import UNREADABLE, Char, find_hits, page_chars
from .matching import Matcher

DPI = 300
_MAX_PIXELS = 80_000_000
_ENOUGH_WORDS = 10  # with fewer, the page may be sideways, so try other angles
_MIN_IMAGE = (20, 10)  # pixels; anything smaller cannot hold readable text
_MANY_IMAGES = 10  # but many small ones may be slices of a scan
_MANY_SHAPES = 20  # small curved shapes that may be text drawn as outlines


@dataclass(frozen=True)
class OcrHit:
    label: str
    boxes: tuple[pymupdf.Rect, ...]  # in unrotated page coordinates


def needs_ocr(page: pymupdf.Page) -> bool:
    images = page.get_image_info()
    if len(images) >= _MANY_IMAGES or any(_is_readable_size(i) for i in images):
        return True
    text = "".join(c.text for c in page_chars(page))
    if UNREADABLE in text:
        return True
    if page.parent.xref_get_key(page.xref, "Resources/Pattern")[0] != "null":
        return True  # patterns can contain images that are not listed
    drawings = page.get_drawings()
    if drawings and not text.strip():
        return True
    shapes = [d for d in drawings if is_complex(d) and d["rect"].height < 40]
    return len(shapes) >= _MANY_SHAPES


def is_complex(drawing: dict) -> bool:
    """Whether a drawing could be letter outlines, not just a line or a box."""
    items = drawing["items"]
    return len(items) > 8 or any(item[0] == "c" for item in items)


def _is_readable_size(image: dict) -> bool:
    return image["width"] >= _MIN_IMAGE[0] and image["height"] >= _MIN_IMAGE[1]


def _tessdata() -> str:
    try:
        folder = pymupdf.get_tessdata()
    except Exception:
        folder = None
    if not folder or not (Path(folder) / "eng.traineddata").is_file():
        raise RedactError("ocr-unavailable")
    return str(folder)


def _read(page: pymupdf.Page, angle: int) -> tuple[list[Char], pymupdf.Matrix]:
    """OCR a page turned by `angle`.

    Boxes are relative to the turned picture, so that reading order works. The
    matrix takes them to unrotated page coordinates.
    """
    zoom = DPI / 72
    if page.rect.width * page.rect.height * zoom * zoom > _MAX_PIXELS:
        raise RedactError("ocr-page-too-large")
    matrix = pymupdf.Matrix(zoom, zoom).prerotate(angle)
    pixmap = page.get_pixmap(matrix=matrix, alpha=False)
    pixmap.set_dpi(DPI, DPI)
    ocr = pymupdf.open(
        "pdf", pixmap.pdfocr_tobytes(language="eng", tessdata=_tessdata())
    )
    # OCR page -> pixels -> rendered page -> unrotated page
    back = (
        pymupdf.Matrix(
            pixmap.width / ocr[0].rect.width, pixmap.height / ocr[0].rect.height
        )
        * pymupdf.Matrix(1, 0, 0, 1, pixmap.x, pixmap.y)
        * ~matrix
        * page.derotation_matrix
    )
    return page_chars(ocr[0]), back


def _whole_words(chars: list[Char], indexes: frozenset[int]) -> set[int]:
    """Extend to full words: Tesseract places words, not single characters."""
    result = set(indexes)
    for step in (-1, 1):
        for start in indexes:
            i = start + step
            while (
                0 <= i < len(chars)
                and i not in result
                and chars[i].line == chars[start].line
                and chars[i].text.strip()
            ):
                result.add(i)
                i += step
    return result


def _find(page: pymupdf.Page, matcher: Matcher) -> Iterator[OcrHit]:
    """OCR one page, trying other angles when it does not read well."""
    for angle in (0, 90, 180, 270):
        chars, to_page = _read(page, angle)
        for hit in find_hits(chars, matcher, ocr=True):
            words = _whole_words(chars, hit.indexes)
            boxes = [chars[i].box for i in sorted(words) if chars[i].text.strip()]
            yield OcrHit(hit.label, tuple((b.quad * to_page).rect for b in boxes))
        text = "".join(
            c.text if i == 0 or c.line == chars[i - 1].line else " " + c.text
            for i, c in enumerate(chars)
        )
        words = [w for w in text.split() if len(w) >= 3 and w.isalpha()]
        if angle == 0 and len(words) >= _ENOUGH_WORDS:
            return


def _image_pages(doc: pymupdf.Document, image: dict) -> Iterator[pymupdf.Document]:
    """Put one image alone on a white page, with and without its soft mask."""
    pixmap = pymupdf.Pixmap(doc, image["xref"])
    if pixmap.colorspace is None:  # a stencil, which only says where to paint
        size = pixmap.width, pixmap.height
        pixmap = pymupdf.Pixmap(pymupdf.csGRAY, *size, pixmap.samples, False)
        pixmap.invert_irect()
    if pixmap.colorspace.n != 3:
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
    variants = [pixmap]
    kind, value = doc.xref_get_key(image["xref"], "SMask")
    if kind == "xref":
        mask = pymupdf.Pixmap(doc, int(value.split()[0]))
        if (mask.width, mask.height) == (pixmap.width, pixmap.height):
            base = pymupdf.Pixmap(pixmap, 0) if pixmap.alpha else pixmap
            variants.append(pymupdf.Pixmap(base, mask))
    shown = pymupdf.Rect(image["bbox"])
    # As large as displayed, but never so small that pixels are lost.
    longest = max(shown.width, shown.height, max(pixmap.width, pixmap.height) * 72 / DPI)
    scale = longest / max(pixmap.width, pixmap.height)
    for variant in variants:
        single = pymupdf.open()
        page = single.new_page(width=pixmap.width * scale, height=pixmap.height * scale)
        page.insert_image(page.rect, pixmap=variant)
        yield single


def find_in_page(page: pymupdf.Page, matcher: Matcher) -> list[OcrHit]:
    """All matches in the rendered page and in each of its images."""
    hits = list(_find(page, matcher))
    done = set()
    for image in page.get_image_info(xrefs=True):
        # Inline images have no xref and are covered by the rendered page.
        key = (image["xref"], tuple(image["transform"]))
        if not image["xref"] or not _is_readable_size(image) or key in done:
            continue
        done.add(key)
        for single in _image_pages(page.parent, image):
            alone = single[0]
            to_page = pymupdf.Matrix(
                1 / alone.rect.width, 1 / alone.rect.height
            ) * pymupdf.Matrix(image["transform"])
            for hit in _find(alone, matcher):
                boxes = tuple((box.quad * to_page).rect for box in hit.boxes)
                hits.append(OcrHit(hit.label, boxes))
    return hits


def count(hits: list[OcrHit]) -> list[str]:
    """Labels of distinct matches; one place is often read more than once."""
    places: list[tuple[str, pymupdf.Rect]] = []
    for hit in hits:
        area = pymupdf.Rect(hit.boxes[0])
        for box in hit.boxes[1:]:
            area |= box
        if not any(label == hit.label and area.intersects(r) for label, r in places):
            places.append((hit.label, area))
    return [label for label, _ in places]
