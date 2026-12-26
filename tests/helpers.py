"""Generated PDFs with fake data. No real document is ever read."""

from __future__ import annotations

import io

import pymupdf
import pypdf

from pdf_redact.matching import Matcher
from pdf_redact.redact import redact
from pdf_redact.secrets import Secret
from pdf_redact.verify import verify

SSN = "123-45-6789"
NAME = "Zebulon Quackenbush"
ADDRESS = "742 Evergreen Terrace, Springfield, IL 62704"
SECRETS = [Secret("SSN", SSN), Secret("NAME", NAME), Secret("ADDRESS", ADDRESS)]
# Every fragment that must never show up in any output.
CANARIES = [
    "123-45-6789", "123456789", "123 45 6789", "zebulon", "quackenbush",
    "evergreen", "62704",
]  # fmt: skip


def matcher(*secrets: Secret) -> Matcher:
    return Matcher(secrets or SECRETS)


def text_pdf(*lines: str, step: float = 20, size: float = 11) -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(lines):
        page.insert_text((72, 72 + i * step), line, fontsize=size)
    return doc


def mupdf_text(data: bytes) -> str:
    doc = pymupdf.open("pdf", data)
    return "\n".join(p.get_text(clip=pymupdf.INFINITE_RECT()) for p in doc)


def pypdf_text(data: bytes) -> str:
    return "\n".join(
        p.extract_text() for p in pypdf.PdfReader(io.BytesIO(data)).pages
    )


def assert_clean(text: str | bytes) -> None:
    if isinstance(text, bytes):
        text = text.decode("latin-1")
    # Report by position: a failing test should not print the text either.
    found = [i for i, canary in enumerate(CANARIES) if canary in text.lower()]
    assert not found, f"canaries {found} leaked"


def all_streams(data: bytes) -> bytes:
    """Every object and decompressed stream, for an independent byte search."""
    doc = pymupdf.open("pdf", data)
    parts = [data]
    for xref in range(1, doc.xref_length()):
        parts.append(doc.xref_object(xref).encode())
        if doc.xref_is_stream(xref):
            parts.append(doc.xref_stream(xref))
    return b"\n".join(parts)


# --- scanned pages ---------------------------------------------------------------

LINES = [
    "First National Bank statement of account",
    "Opening balance for the month of January",
    f"Social security number {SSN} on file",
    "Closing balance for the month of January",
    f"Account holder {NAME} since 1999",
    "Thank you for banking with us today",
]


def picture(*lines, dpi=200, colorspace=pymupdf.csGRAY, size=13, width=420):
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=24 * len(lines) + 24)
    for i, line in enumerate(lines):
        page.insert_text((20, 30 + 24 * i), line, fontsize=size)
    return page.get_pixmap(dpi=dpi, colorspace=colorspace)


def scan(*lines, rotate=0, page_rotation=0, **options):
    pixmap = picture(*lines, **options)
    doc = pymupdf.open()
    page = doc.new_page()
    width, height = pixmap.width * 72 / 200, pixmap.height * 72 / 200
    if rotate in (90, 270):
        width, height = height, width
    page.insert_image((60, 60, 60 + width, 60 + height), pixmap=pixmap, rotate=rotate)
    page.set_rotation(page_rotation)
    return doc


def run_ocr(doc):
    result = redact(doc.tobytes(), matcher())
    verify(result.data, matcher(), result)
    return result


def seen(data, angle=0):
    """Plain OCR of the first page, separate from the tool's own reading."""
    page = pymupdf.open("pdf", data)[0]
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(4, 4).prerotate(angle))
    return pymupdf.open("pdf", pixmap.pdfocr_tobytes())[0].get_text()
