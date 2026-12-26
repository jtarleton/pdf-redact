"""Search a PDF's internal objects with pypdf, independently of PyMuPDF.

This covers whatever page text extraction does not: metadata, form values,
annotations, bookmarks, links, attachments, scripts and raw streams.
"""

from __future__ import annotations

import io
from collections import Counter
from collections.abc import Iterator

import pypdf
from pypdf.generic import (
    ArrayObject,
    ByteStringObject,
    ContentStream,
    DictionaryObject,
    IndirectObject,
    NameObject,
    NullObject,
    StreamObject,
    TextStringObject,
)

from .matching import Matcher

_SHOW_TEXT = (b"Tj", b"TJ", b"'", b'"')


def _decode(value) -> str:
    if isinstance(value, bytes):
        if value.startswith((b"\xfe\xff", b"\xff\xfe")):
            return value.decode("utf-16", "replace")
        return value.replace(b"\0", b"").decode("latin-1")
    return str(value).replace("\0", "")


def _strings(value) -> Iterator[str]:
    """Every string, name and key inside one object, not following references."""
    if isinstance(value, NameObject):
        yield value[1:]
    elif isinstance(value, (TextStringObject, ByteStringObject)):
        yield _decode(value)
    elif isinstance(value, DictionaryObject):
        for key, item in value.items():
            if key != "/ID":  # random bytes
                yield key[1:]
                yield from _strings(item)
    elif isinstance(value, ArrayObject):
        for item in value:
            yield from _strings(item)


def _content_text(stream: StreamObject, reader: pypdf.PdfReader) -> Iterator[str]:
    """The strings a content stream draws or carries, without its numbers.

    Matching the raw text instead would find short secrets in coordinates.
    """
    shown = []
    for operands, operator in ContentStream(stream, reader).operations:
        if operator in _SHOW_TEXT:
            parts = operands[0] if operator == b"TJ" else operands[-1:]
            shown.append(
                "".join(
                    _decode(getattr(p, "original_bytes", p))
                    for p in parts
                    if isinstance(p, (str, bytes))
                )
            )
        elif isinstance(operands, list):
            for operand in operands:
                yield from _strings(operand)
    yield " ".join(shown)


def find_in_objects(data: bytes, matcher: Matcher, content: bool) -> Counter[str]:
    """Count matches by label in all objects.

    `content` also searches the streams that draw pages. Leave it off to count
    only what lies outside the page text.
    """
    reader = pypdf.PdfReader(io.BytesIO(data))
    found: Counter[str] = Counter()

    ids = {n for table in reader.xref.values() for n in table}
    ids |= set(reader.xref_objStm)
    objects = [reader.trailer]
    drawing = set()  # object numbers of page content streams
    for page in reader.pages:
        contents = page.get("/Contents")
        if contents is None:
            continue
        raw = page.raw_get("/Contents")
        parts = contents if isinstance(contents, ArrayObject) else [raw]
        for part in [raw, *parts]:
            if isinstance(part, IndirectObject):
                drawing.add(part.idnum)

    for number in sorted(ids - {0}):
        value = reader.get_object(number)
        if value is not None:
            objects.append(value)
        if not isinstance(value, StreamObject):
            continue
        kind = value.get("/Subtype")
        is_content = (
            number in drawing or kind == "/Form" or value.get("/PatternType") == 1
        )
        if is_content and not content:
            continue
        # Images are searched still compressed: enough to find embedded EXIF text.
        raw_data = value._data if kind == "/Image" else value.get_data()
        found.update(matcher.raw_labels(raw_data))
        if is_content:
            for text in _content_text(value, reader):
                found.update(matcher.labels(text))
        elif b"\0" not in raw_data[:1000] and kind == "/XML":
            found.update(matcher.labels(raw_data.decode("utf-8", "replace")))

    for value in objects:
        for text in _strings(value):
            found.update(matcher.labels(text))
    return found


def page_texts(data: bytes) -> Iterator[str]:
    for page in pypdf.PdfReader(io.BytesIO(data)).pages:
        yield page.extract_text()


_DOCUMENT_EXTRAS = {
    "/Names", "/Outlines", "/AcroForm", "/Metadata", "/OpenAction", "/AA",
    "/StructTreeRoot", "/AF", "/Collection",
}  # fmt: skip
_PAGE_EXTRAS = {"/Annots", "/AA", "/Metadata", "/Thumb", "/PieceInfo"}


def _present(dictionary: DictionaryObject, keys: set[str]) -> set[str]:
    """Keys with a value. PDF defines a null value as an absent key."""
    return {k for k in keys if not isinstance(dictionary.get(k), (NullObject, type(None)))}


def leftovers(data: bytes) -> set[str]:
    """Names of structures that a sanitized file must not contain."""
    reader = pypdf.PdfReader(io.BytesIO(data))
    # /Prev means that an earlier revision survives.
    found = _present(reader.trailer, {"/Prev", "/Encrypt"})
    found |= _present(reader.trailer["/Root"], _DOCUMENT_EXTRAS)
    for page in reader.pages:
        found |= _present(page, _PAGE_EXTRAS)
    return found
