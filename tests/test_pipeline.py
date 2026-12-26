import os

import pytest
from helpers import SECRETS, SSN, assert_clean, mupdf_text, text_pdf

from pdf_redact import pipeline
from pdf_redact.errors import RedactError
from pdf_redact.pipeline import redact_file


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "return.pdf"
    text_pdf(f"SSN {SSN}", "Keep me").save(path)
    return path


@pytest.fixture
def output(tmp_path):
    return tmp_path / "redacted" / "return.redacted.pdf"


def files(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_writes_a_private_verified_copy(source, output):
    original = source.read_bytes()
    result = redact_file(source, output, SECRETS)
    assert (result.status, result.counts) == ("redacted", {"SSN": 1})
    assert_clean(mupdf_text(output.read_bytes()))
    assert source.read_bytes() == original
    assert output.stat().st_mode & 0o777 == 0o600
    assert os.listdir(output.parent) == ["return.redacted.pdf"]


def test_dry_run_writes_nothing(source, output, tmp_path):
    result = redact_file(source, output, SECRETS, dry_run=True)
    assert (result.status, result.counts) == ("would-redact", {"SSN": 1})
    assert files(tmp_path) == ["return.pdf"]


def test_no_matches_writes_nothing(tmp_path, output):
    path = tmp_path / "plain.pdf"
    text_pdf("Nothing here").save(path)
    assert redact_file(path, output, SECRETS).status == "no-matches"
    assert files(tmp_path) == ["plain.pdf"]


def test_failed_verification_leaves_nothing_behind(
    source, output, tmp_path, monkeypatch
):
    seen = []

    def fail(data, *_):
        (temp,) = output.parent.iterdir()
        seen.append(temp.stat().st_mode & 0o777)
        raise RedactError("verify-text")

    monkeypatch.setattr(pipeline, "verify", fail)
    result = redact_file(source, output, SECRETS, isolate=False)
    assert (result.status, result.reason) == ("failed", "verify-text")
    assert seen == [0o600]
    assert files(tmp_path) == ["return.pdf"]


def test_unexpected_error_is_reported_without_its_message(
    source, output, tmp_path, monkeypatch
):
    def explode(*_):
        raise RuntimeError(SSN)

    monkeypatch.setattr(pipeline, "verify", explode)
    result = redact_file(source, output, SECRETS, isolate=False)
    assert (result.status, result.reason) == ("failed", "internal-error")
    assert_clean(repr(result))
    assert files(tmp_path) == ["return.pdf"]


def test_crashed_worker_fails_the_file(source, output, tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "_worker", _die)
    result = redact_file(source, output, SECRETS)
    assert (result.status, result.reason) == ("failed", "crashed")
    assert files(tmp_path) == ["return.pdf"]


def _die(connection, *_):
    os._exit(11)


def test_existing_output_is_skipped_unless_forced(source, output):
    output.parent.mkdir()
    output.write_bytes(b"old")
    assert redact_file(source, output, SECRETS).status == "skipped"
    assert output.read_bytes() == b"old"
    assert redact_file(source, output, SECRETS, force=True).status == "redacted"
    assert output.read_bytes().startswith(b"%PDF")


def test_failure_with_force_keeps_the_old_output(source, output, monkeypatch):
    output.parent.mkdir()
    output.write_bytes(b"old")

    def fail(*_):
        raise RedactError("verify-text")

    monkeypatch.setattr(pipeline, "verify", fail)
    result = redact_file(source, output, SECRETS, force=True, isolate=False)
    assert result.status == "failed"
    assert output.read_bytes() == b"old"


def test_symlinked_output_directory_is_refused(source, output, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    output.parent.symlink_to(elsewhere)
    assert redact_file(source, output, SECRETS).reason == "output-dir"
    assert list(elsewhere.iterdir()) == []


def test_missing_source(tmp_path, output):
    result = redact_file(tmp_path / "gone.pdf", output, SECRETS)
    assert (result.status, result.reason) == ("failed", "unreadable")
