import io
import traceback

import pytest

from pdf_redact import secrets
from pdf_redact.errors import ConfigError
from pdf_redact.secrets import Secret


def test_parse():
    text = "\ufeff# comment\n\nSSN = 123-45-6789\nPIN=a=b\n"
    parsed = secrets.parse(text)
    assert [(s.label, s.value) for s in parsed] == [
        ("SSN", "123-45-6789"),
        ("PIN", "a=b"),
    ]


@pytest.mark.parametrize("line", ["123-45-6789", "= 123-45-6789", "SSN ="])
def test_bad_line_names_only_the_line_number(line):
    with pytest.raises(ConfigError) as error:
        secrets.parse("# ok\n" + line)
    assert "line 2" in str(error.value)
    assert "6789" not in str(error.value)


def test_value_is_not_in_repr():
    assert "6789" not in repr(Secret("SSN", "123-45-6789"))


def test_group_readable_file_warns(tmp_path):
    path = tmp_path / "s"
    path.write_text("SSN = 123-45-6789")
    path.chmod(0o644)
    assert any("chmod 600" in w for w in secrets.load(str(path))[1])
    path.chmod(0o600)
    assert secrets.load(str(path))[1] == []


def test_short_secret_warns_without_showing_it():
    (warning,) = secrets.check([Secret("PIN", "7-31")])
    assert "under 4" in warning and "31" not in warning


@pytest.mark.parametrize(
    "bad", [[], [Secret("A", "--")], [Secret("acct 1234", "1234")]]
)
def test_unusable_secrets(bad):
    with pytest.raises(ConfigError) as error:
        secrets.check(bad)
    assert "1234" not in str(error.value)


def test_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("SSN = 123-45-6789\n"))
    assert secrets.load("-")[0][0].label == "SSN"


def test_no_terminal_to_prompt_on(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(ConfigError):
        secrets.load(None)


def test_undecodable_file_does_not_chain_its_content(tmp_path):
    path = tmp_path / "s"
    path.write_bytes(b"SSN = 123-45-6789 \xff")
    with pytest.raises(ConfigError) as error:
        secrets.load(str(path))
    assert "6789" not in "".join(traceback.format_exception(error.value))
