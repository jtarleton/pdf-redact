import pytest

from pdf_redact.matching import Matcher
from pdf_redact.secrets import Secret


def found(value, text, ocr=False):
    return Matcher([Secret("X", value)]).contains(text, ocr)


@pytest.mark.parametrize(
    "text",
    [
        "123-45-6789", "123 45 6789", "123456789", "123.45.6789", "(123) 45-6789",
        "1 2 3 4 5 6 7 8 9", "123-45-\n6789", "SSN:123456789.",
        "123\u201345\u20136789", "123\u00a045\u00a06789",
        "\uff11\uff12\uff13-45-6789", "X123456789X",
    ],
)  # fmt: skip
def test_numeric_formats(text):
    assert found("123-45-6789", text)
    assert found("123456789", text)


@pytest.mark.parametrize(
    "text", ["0123456789", "1234567890", "9123-45-6789", "123-45-67890", "123/45/6789"]
)
def test_numeric_not_inside_longer_number(text):
    assert not found("123-45-6789", text)


def test_phone_with_country_code():
    assert found("+1 (555) 010-4477", "1-555-010-4477")


@pytest.mark.parametrize(
    "text",
    [
        "742 Evergreen Terrace, Springfield, IL 62704",
        "742 EVERGREEN TERRACE\nSPRINGFIELD IL  62704",
        "742 Evergreen Ter-\nrace, Springfield, IL 62704",
        "742EvergreenTerraceSpringfieldIL62704",
    ],
)
def test_address(text):
    assert found("742 Evergreen Terrace, Springfield, IL 62704", text)


def test_address_not_inside_longer_house_number():
    assert not found("42 Evergreen Terrace", "742 Evergreen Terrace")


def test_unicode():
    assert found("José Muñoz", "JOSE\u0301 MUN\u0303OZ")
    assert found("Griffin Office", "Gri\ufb03n O\ufb03ce")
    assert found("O'Hara-Smith", "O\u2019Hara\u2011Smith")
    assert found("Straße", "STRASSE")


def test_short_text_does_not_match_across_words():
    assert not found("Ann", "can now")
    assert found("Ann", "A n n")


def test_ocr_lookalikes_only_in_ocr_text():
    assert found("123-45-6789", "l23-4S-67B9", ocr=True)
    assert not found("123-45-6789", "l23-4S-67B9")
    assert not found("1015", "lois", ocr=True)


def test_mask():
    matcher = Matcher([Secret("SSN", "123-45-6789"), Secret("NAME", "Jo Doe")])
    assert matcher.mask("return_123-45-6789_x.pdf") == "return_[SSN]_x.pdf"
    assert matcher.mask("Jo_Doe-123456789.pdf") == "[NAME]-[SSN].pdf"
    assert matcher.mask("plain_name.pdf") == "plain_name.pdf"


def test_hits_point_back_to_characters():
    text = "id 12-34 end"
    (hit,) = Matcher([Secret("X", "1234")]).find((c, i) for i, c in enumerate(text))
    assert sorted(hit.indexes) == [3, 4, 5, 6, 7]
