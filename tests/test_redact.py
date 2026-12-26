"""Text redaction and verification, checked by independent extraction."""

import pymupdf
import pytest
from helpers import (
    NAME,
    SSN,
    all_streams,
    assert_clean,
    matcher,
    mupdf_text,
    pypdf_text,
    text_pdf,
)

from pdf_redact.errors import RedactError
from pdf_redact.redact import Redacted, redact
from pdf_redact.secrets import Secret
from pdf_redact.verify import verify


def run(doc, *secrets, **save):
    """Redact, verify, and search every byte again."""
    match = matcher(*secrets)
    result = redact(doc.tobytes(**save), match)
    verify(result.data, match, result)
    if not secrets:
        assert_clean(mupdf_text(result.data))
        assert_clean(pypdf_text(result.data))
        assert_clean(all_streams(result.data))
    return result


@pytest.mark.parametrize("ssn", ["123-45-6789", "123 45 6789", "123456789", "123.45.6789"])
def test_number_formats(ssn):
    result = run(text_pdf(f"Before {ssn} after", "Another line"))
    assert result.counts == {"SSN": 1}
    text = mupdf_text(result.data)
    assert "Before" in text and "after" in text and "Another line" in text


def test_longer_digit_run_is_left_alone():
    # Naming the secret skips run()'s canary search, which this number contains.
    result = run(text_pdf("Ref 91234567890"), Secret("SSN", SSN))
    assert not result.counts and not result.other
    assert "91234567890" in mupdf_text(result.data)


def test_box_is_painted_where_the_text_was():
    result = run(text_pdf(SSN))
    page = pymupdf.open("pdf", result.data)[0]
    assert page.get_pixmap().pixel(100, 69) == (0, 0, 0)


def test_address_over_two_lines():
    doc = text_pdf("742 Evergreen Terrace", "Springfield, IL 62704", "Keep me", step=13)
    result = run(doc)
    assert result.counts == {"ADDRESS": 1}
    assert "Keep me" in mupdf_text(result.data)


def test_address_beside_another_column():
    doc = pymupdf.open()
    page = doc.new_page()
    for y, left, right in [
        (72, "742 Evergreen Terrace", "First National"),
        (86, "Springfield, IL 62704", "PO Box 9"),
    ]:
        page.insert_text((72, y), left)
        page.insert_text((330, y), right)
    result = run(doc)
    assert result.counts == {"ADDRESS": 1}
    assert "First National" in mupdf_text(result.data)


def test_one_digit_per_box():
    doc = pymupdf.open()
    page = doc.new_page()
    for i, digit in enumerate("123456789"):
        page.draw_rect((72 + 18 * i, 60, 90 + 18 * i, 78))
        page.insert_text((78 + 18 * i, 73), digit)
    page.insert_text((72, 100), "Keep me")
    result = run(doc)
    assert result.counts == {"SSN": 1}
    assert mupdf_text(result.data).split() == ["Keep", "me"]


def test_digits_drawn_out_of_order():
    doc = pymupdf.open()
    page = doc.new_page()
    for i in (4, 0, 8, 2, 6, 1, 7, 3, 5):
        page.insert_text((72 + 6.2 * i, 73), "123456789"[i])
    assert run(doc).counts == {"SSN": 1}


def test_tightly_spaced_neighbours_survive():
    lines = ["Line above 111", f"left {SSN} right", "Line below 222"]
    text = mupdf_text(run(text_pdf(*lines, step=10, size=11)).data)
    for kept in ("Line above 111", "left", "right", "Line below 222"):
        assert kept in text


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_text_and_rotated_page(angle):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((300, 400), f"Name {NAME} end", rotate=angle)
    page.insert_text((72, 72), "Keep me")
    page.set_rotation(angle)
    result = run(doc)
    assert result.counts == {"NAME": 1}
    text = mupdf_text(result.data)
    assert "Keep me" in text and "end" in text


def test_every_occurrence_on_every_page():
    doc = text_pdf(SSN, NAME, SSN)
    doc.new_page().insert_text((72, 72), SSN)
    assert run(doc).counts == {"SSN": 3, "NAME": 1}


def test_text_outside_the_visible_page():
    doc = text_pdf("Visible")
    doc[0].insert_text((900, 900), SSN)
    assert run(doc).counts == {"SSN": 1}


def test_white_text_and_covered_text():
    doc = text_pdf("Visible")
    doc[0].insert_text((72, 200), SSN, color=(1, 1, 1))
    doc[0].insert_text((72, 300), NAME)
    doc[0].draw_rect((60, 280, 400, 310), fill=(0, 0, 0))  # a fake redaction
    assert run(doc).counts == {"SSN": 1, "NAME": 1}


def test_invisible_text_is_removed_and_counted():
    doc = text_pdf("Visible words")
    doc[0].insert_text((72, 72), SSN, render_mode=3)
    doc[0].insert_text((72, 300), "invisible but harmless", render_mode=3)
    result = run(doc)
    assert result.other == {"SSN": 1}
    text = mupdf_text(result.data)
    assert "Visible words" in text and "harmless" not in text


@pytest.mark.parametrize("on", [True, False])
def test_layers(on):
    doc = text_pdf("Base")
    layer = doc.add_ocg("extra", on=on)
    doc[0].insert_text((72, 200), f"{SSN} rest", oc=layer)
    result = run(doc)
    assert result.counts == {"SSN": 1}
    # The rest of the layer keeps its visibility.
    shown = pymupdf.open("pdf", result.data)[0].get_text()
    assert ("rest" in shown) == on


def test_form_fields():
    doc = text_pdf("Form")
    for i, (value, display) in enumerate([(SSN, 0), (NAME, 1), ("Keep me", 0)]):
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = f"field{i}"
        widget.field_value = value
        widget.field_display = display  # 1 is hidden
        widget.rect = pymupdf.Rect(72, 100 + 40 * i, 300, 120 + 40 * i)
        doc[0].add_widget(widget)
    result = run(doc)
    assert result.counts == {"SSN": 1}
    assert result.other["NAME"] >= 1
    assert "Keep me" in mupdf_text(result.data)


def test_no_view_annotation_does_not_become_visible():
    doc = text_pdf(SSN)
    annot = doc[0].add_freetext_annot((72, 200, 300, 230), "screen-hidden note")
    annot.set_flags(pymupdf.PDF_ANNOT_IS_NO_VIEW)
    assert "screen-hidden" not in mupdf_text(run(doc).data)


def test_annotations_links_bookmarks_metadata_attachments():
    doc = text_pdf("Body")
    page = doc[0]
    page.add_freetext_annot((72, 200, 400, 230), f"note {SSN}")
    page.add_text_annot((400, 400), f"comment {NAME}")
    page.insert_link(
        {
            "kind": pymupdf.LINK_URI,
            "from": pymupdf.Rect(72, 60, 100, 80),
            "uri": f"https://example.invalid/?id={SSN}",
        }
    )
    doc.set_toc([[1, f"Return for {NAME}", 1]])
    doc.set_metadata({"title": f"Return {SSN}", "author": NAME})
    doc.set_xml_metadata(f"<x:xmpmeta xmlns:x='adobe:ns:meta/'>{SSN}</x:xmpmeta>")
    doc.embfile_add("data.txt", f"{SSN} {NAME}".encode(), desc=NAME)
    result = run(doc)
    assert result.counts == {"SSN": 1}
    assert result.other["SSN"] >= 3 and result.other["NAME"] >= 3
    out = pymupdf.open("pdf", result.data)
    assert not out.get_toc() and not out.embfile_count()
    assert not list(out[0].annots()) and not out[0].get_links()


def test_secret_only_in_metadata_still_counts():
    doc = text_pdf("Body")
    doc.set_metadata({"author": NAME})
    result = run(doc)
    assert not result.counts and result.other["NAME"] >= 1


def test_javascript_is_removed():
    doc = text_pdf(SSN)
    root = doc.pdf_catalog()
    doc.xref_set_key(root, "OpenAction", f"<</S/JavaScript/JS(var x='{SSN}')>>")
    assert b"JavaScript" not in all_streams(run(doc).data)


def test_actual_text():
    doc = text_pdf("shown")
    page = doc[0]
    xref = page.get_contents()[0]
    body = doc.xref_stream(xref)
    marked = f"/Span <</ActualText ({SSN}) /MCID 0>> BDC ".encode() + body + b" EMC"
    doc.update_stream(xref, marked)
    assert "shown" in mupdf_text(run(doc).data)


def test_text_in_a_shared_form_xobject():
    source = text_pdf(f"Stamp {SSN}")
    doc = pymupdf.open()
    for _ in range(2):
        page = doc.new_page()
        page.show_pdf_page(page.rect, source, 0)
    assert run(doc).counts == {"SSN": 2}


def test_old_revision_is_not_kept(tmp_path):
    path = tmp_path / "x.pdf"
    text_pdf(SSN).save(path)
    doc = pymupdf.open(path)
    doc[0].insert_text((72, 200), NAME)
    doc.saveIncr()
    result = run(pymupdf.open(path))
    assert result.data.count(b"%%EOF") == 1


def test_object_streams_in_the_original():
    assert run(text_pdf(SSN), use_objstms=1, deflate=True).counts == {"SSN": 1}


def test_short_secret_does_not_match_coordinates():
    doc = text_pdf("Card ending 6120")
    doc[0].draw_line((61.2, 0), (6120, 4477))
    result = run(doc, Secret("LAST4", "6120"))
    assert result.counts == {"LAST4": 1}


def test_unmatched_page_looks_the_same():
    doc = text_pdf(SSN)
    page = doc.new_page()
    page.insert_text((72, 72), "Balance 1,234.56")
    page.draw_rect((72, 100, 200, 200), fill=(0.5, 0.7, 0.9))
    before = page.get_pixmap().samples
    after = pymupdf.open("pdf", run(doc).data)[1].get_pixmap().samples
    assert before == after


# --- inputs that must be refused ------------------------------------------------


@pytest.mark.parametrize(
    "passwords, code",
    [
        ({"user_pw": "u", "owner_pw": "o"}, "encrypted"),
        ({"owner_pw": "o"}, "permission-restricted"),
    ],
)
def test_encrypted(passwords, code):
    data = text_pdf(SSN).tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, **passwords)
    with pytest.raises(RedactError) as error:
        redact(data, matcher())
    assert error.value.code == code


@pytest.mark.parametrize("data", [b"", b"not a pdf", b"%PDF-1.7\ngarbage"])
def test_corrupt(data):
    with pytest.raises(RedactError) as error:
        redact(data, matcher())
    assert error.value.code == "corrupt"


def test_truncated():
    data = text_pdf(SSN).tobytes()
    with pytest.raises(RedactError) as error:
        redact(data[: len(data) // 2], matcher())
    assert error.value.code == "corrupt"


# --- the verifier must catch bad output -----------------------------------------


def rejects(data, code):
    with pytest.raises(RedactError) as error:
        verify(data, matcher(), Redacted(b""))
    assert error.value.code == code


def test_verifier_catches_a_box_drawn_on_top():
    doc = text_pdf(SSN)
    doc[0].draw_rect((60, 50, 300, 90), fill=(0, 0, 0))
    rejects(doc.tobytes(), "verify-text")


def test_verifier_catches_a_hidden_layer():
    doc = text_pdf("Base")
    doc[0].insert_text((72, 200), SSN, oc=doc.add_ocg("x", on=False))
    rejects(doc.tobytes(), "verify-text")


def test_verifier_catches_an_incremental_save(tmp_path):
    path = tmp_path / "x.pdf"
    text_pdf(SSN, "keep").save(path)
    doc = pymupdf.open(path)
    doc[0].add_redact_annot((60, 50, 300, 80))
    doc[0].apply_redactions()
    doc.saveIncr()
    rejects(path.read_bytes(), "verify-structure")


def test_verifier_catches_metadata():
    doc = text_pdf("Body")
    doc.set_metadata({"title": SSN})
    rejects(doc.tobytes(), "verify-objects")


def test_verifier_catches_invisible_text():
    doc = text_pdf("Body")
    doc[0].insert_text((72, 200), "anything", render_mode=3)
    rejects(doc.tobytes(), "verify-structure")


def test_verifier_catches_leftover_structures():
    doc = text_pdf("Body")
    doc.set_toc([[1, "Harmless", 1]])
    rejects(doc.tobytes(), "verify-structure")


def test_verifier_catches_a_comment_in_a_content_stream():
    doc = text_pdf("Body")
    xref = doc[0].get_contents()[0]
    doc.update_stream(xref, f"% {SSN}\n".encode() + doc.xref_stream(xref))
    rejects(doc.tobytes(), "verify-objects")


def test_verifier_catches_what_only_pypdf_sees(monkeypatch):
    monkeypatch.setattr("pdf_redact.verify.find_hits", lambda *a: [])
    monkeypatch.setattr("pdf_redact.verify._check_text", lambda *a: None)
    rejects(text_pdf(SSN).tobytes(), "verify-pypdf")


def test_verifier_fails_when_a_check_cannot_run(monkeypatch):
    def broken(data):
        raise ValueError(SSN)

    monkeypatch.setattr("pdf_redact.verify.page_texts", broken)
    rejects(text_pdf("Body").tobytes(), "verify-unchecked")
