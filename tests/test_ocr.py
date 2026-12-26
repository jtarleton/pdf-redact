"""Scanned pages. Every check here reads pixels, not PDF text."""

import pymupdf
import pytest
from helpers import LINES, SSN, mupdf_text, picture, run_ocr, scan, seen


@pytest.mark.parametrize("colorspace", [pymupdf.csGRAY, pymupdf.csRGB, pymupdf.csCMYK])
def test_scan(colorspace):
    result = run_ocr(scan(*LINES, colorspace=colorspace))
    assert result.counts == {"SSN": 1, "NAME": 1}
    assert result.ocr_pages == [0]
    text = seen(result.data)
    assert "6789" not in text and "Quackenbush" not in text
    for kept in ("Opening balance", "Closing balance", "Social security", "1999"):
        assert kept in text


@pytest.mark.parametrize("page_rotation", [90, 180, 270])
def test_rotated_page_that_reads_upright(page_rotation):
    # The image is turned so that the rotated page shows it upright.
    result = run_ocr(scan(*LINES, rotate=page_rotation, page_rotation=page_rotation))
    assert result.counts == {"SSN": 1, "NAME": 1}
    text = seen(result.data)
    assert "Opening balance" in text and "6789" not in text


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_sideways_scan(rotate):
    result = run_ocr(scan(*LINES, rotate=rotate))
    assert result.counts == {"SSN": 1, "NAME": 1}


def test_mixed_page():
    doc = scan(*LINES)
    doc[0].insert_text((60, 400), f"Typed {SSN} here")
    result = run_ocr(doc)
    assert result.counts == {"SSN": 2, "NAME": 1}
    text = mupdf_text(result.data)
    assert "Typed" in text and "here" in text


def test_scan_with_hidden_text_layer():
    doc = scan(*LINES)
    doc[0].insert_text((70, 130), f"Social {SSN}", render_mode=3)
    result = run_ocr(doc)
    assert result.counts["SSN"] == 1
    assert mupdf_text(result.data).strip() == ""


def test_scan_cut_into_strips():
    whole = picture(*LINES)
    doc = pymupdf.open()
    page = doc.new_page()
    rows, points = 15, 72 / 200
    for top in range(0, whole.height - rows, rows):
        samples = whole.samples[top * whole.stride : (top + rows) * whole.stride]
        strip = pymupdf.Pixmap(whole.colorspace, whole.width, rows, samples, False)
        y = 60 + top * points
        area = (60, y, 60 + whole.width * points, y + rows * points)
        page.insert_image(area, pixmap=strip)
    assert run_ocr(doc).counts == {"SSN": 1, "NAME": 1}
