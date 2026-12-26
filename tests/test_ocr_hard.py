"""Pages where text hides from extraction, from rendering, or from both."""

import pymupdf
import pytest
from helpers import (
    LINES,
    NAME,
    SSN,
    matcher,
    mupdf_text,
    picture,
    run_ocr,
    scan,
    seen,
    text_pdf,
)

from pdf_redact import ocr
from pdf_redact import redact as redact_module
from pdf_redact.errors import RedactError
from pdf_redact.redact import Redacted, redact
from pdf_redact.verify import verify


def test_image_already_covered_by_a_black_box():
    doc = scan(*LINES)
    doc[0].draw_rect((60, 60, 500, 260), fill=(0, 0, 0))
    assert run_ocr(doc).counts == {"SSN": 1, "NAME": 1}


def test_image_shared_by_two_pages():
    doc = scan(*LINES)
    xref = doc[0].get_images()[0][0]
    doc.new_page().insert_image((60, 60, 480, 228), xref=xref)
    result = run_ocr(doc)
    assert result.counts == {"SSN": 2, "NAME": 2}
    assert result.ocr_pages == [0, 1]


def test_text_drawn_as_outlines():
    svg = text_pdf(*LINES)[0].get_svg_image(text_as_path=True)
    outlines = pymupdf.open("pdf", pymupdf.open("svg", svg.encode()).convert_to_pdf())
    assert mupdf_text(outlines.tobytes()).strip() == ""
    result = run_ocr(outlines)
    assert result.counts == {"SSN": 1, "NAME": 1}
    assert "6789" not in seen(result.data)


def test_text_page_does_not_need_ocr():
    doc = text_pdf(*LINES)
    doc[0].draw_rect((50, 50, 400, 300))
    assert run_ocr(doc).ocr_pages == []


def test_blank_page_does_not_need_ocr():
    doc = text_pdf(SSN)
    doc.new_page()
    assert run_ocr(doc).ocr_pages == []


def test_no_ocr_fails_the_file():
    with pytest.raises(RedactError) as error:
        redact(scan(*LINES).tobytes(), matcher(), use_ocr=False)
    assert error.value.code == "needs-ocr"


def test_missing_tesseract_data_fails_the_file(monkeypatch, tmp_path):
    monkeypatch.setattr(ocr.pymupdf, "get_tessdata", lambda: str(tmp_path))
    with pytest.raises(RedactError) as error:
        redact(scan(*LINES).tobytes(), matcher())
    assert error.value.code == "ocr-unavailable"


def test_huge_page_fails_the_file():
    doc = pymupdf.open()
    page = doc.new_page(width=5000, height=5000)
    page.insert_image((0, 0, 400, 100), pixmap=picture("hello"))
    with pytest.raises(RedactError) as error:
        redact(doc.tobytes(), matcher())
    assert error.value.code == "ocr-page-too-large"


def test_verifier_looks_under_the_black_boxes():
    """A box painted over intact pixels must fail, even as our own overlay."""
    doc = scan(*LINES)
    painted = redact_module._paint(doc[0], [pymupdf.Rect(60, 60, 500, 260)])
    result = Redacted(b"", ocr_pages=[0], overlays={0: painted})
    with pytest.raises(RedactError) as error:
        verify(doc.tobytes(garbage=4, deflate=True), matcher(), result)
    assert error.value.code == "verify-ocr"


def test_verifier_catches_an_untouched_scan():
    with pytest.raises(RedactError) as error:
        verify(scan(*LINES).tobytes(), matcher(), Redacted(b""))
    assert error.value.code == "verify-ocr"


def outlined(*lines):
    svg = text_pdf(*lines)[0].get_svg_image(text_as_path=True)
    return pymupdf.open("pdf", pymupdf.open("svg", svg.encode()).convert_to_pdf())


def test_outlines_on_a_page_with_normal_text():
    doc = text_pdf("Ordinary text at the top of this page")
    doc[0].show_pdf_page(doc[0].rect + (0, 100, 0, 100), outlined(*LINES), 0)
    result = run_ocr(doc)
    assert result.counts == {"SSN": 1, "NAME": 1}
    assert "Ordinary text" in mupdf_text(result.data)


def test_stencil_image():
    pixmap = picture(*LINES)
    width, height = pixmap.width, pixmap.height
    bits = bytearray()
    for y in range(height):
        row = pixmap.samples[y * pixmap.stride : y * pixmap.stride + width]
        for x in range(0, width, 8):
            byte = row[x : x + 8]
            bits.append(sum((v > 128) << (7 - i) for i, v in enumerate(byte)))
    doc = scan(*LINES)
    xref = doc[0].get_images()[0][0]
    doc.update_object(
        xref,
        f"<</Type/XObject/Subtype/Image/Width {width}/Height {height}"
        "/ImageMask true/BitsPerComponent 1>>",
    )
    doc.update_stream(xref, bytes(bits), new=True)
    result = run_ocr(doc)
    assert result.counts == {"SSN": 1, "NAME": 1}
    assert "Opening balance" in seen(result.data)


def test_text_that_exists_only_in_a_soft_mask():
    shape = picture(*LINES)
    shape.invert_irect()
    black = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, shape.width, shape.height))
    black.clear_with(0)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image((60, 60, 480, 228), pixmap=pymupdf.Pixmap(black, shape))
    assert run_ocr(doc).counts == {"SSN": 1, "NAME": 1}


def test_scan_in_a_hidden_layer():
    doc = text_pdf("Ordinary text")
    layer = doc.add_ocg("scan", on=False)
    doc[0].insert_image((60, 200, 480, 368), pixmap=picture(*LINES), oc=layer)
    result = run_ocr(doc)
    assert result.counts == {"SSN": 1, "NAME": 1}
    assert "Opening" not in seen(result.data)  # the layer is still hidden


def test_image_cropped_by_the_page_edge():
    doc = scan(*LINES)
    doc[0].set_cropbox(pymupdf.Rect(0, 0, 595, 70))  # hides nearly all of it
    assert run_ocr(doc).counts == {"SSN": 1, "NAME": 1}


@pytest.mark.parametrize("mapped", ["", "beginbfrange <20> <7e> <0041> endbfrange"])
def test_font_that_extracts_as_something_else(mapped):
    """The page shows a secret, but its text extracts as other characters."""
    doc = text_pdf(f"Social security number {SSN} shown")
    cmap = doc.get_new_xref()
    doc.update_object(cmap, "<<>>")
    body = mapped.replace("beginbfrange", "1 beginbfrange")
    if not mapped:
        body = "1 beginbfrange <20> <7e> <fffd> endbfrange"
    doc.update_stream(
        cmap,
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        "1 begincodespacerange <00> <ff> endcodespacerange "
        f"{body} endcmap end end".encode(),
        new=True,
    )
    doc.xref_set_key(doc[0].get_fonts()[0][0], "ToUnicode", f"{cmap} 0 R")
    doc = pymupdf.open("pdf", doc.tobytes())
    assert SSN not in mupdf_text(doc.tobytes())
    try:
        result = redact(doc.tobytes(), matcher())
        verify(result.data, matcher(), result)
    except RedactError:
        return  # refusing the file is safe
    assert result.counts and SSN not in seen(result.data)
