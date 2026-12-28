"""End to end through the real command, with a leak check on every run."""

import fcntl
import hashlib
import json
import os
import pty
import signal
import subprocess
import sys
import termios
import time

import pymupdf
import pytest
from helpers import ADDRESS, LINES, NAME, SSN, assert_clean, mupdf_text, scan, text_pdf

from pdf_redact.cli import _write_report

SECRETS_TEXT = f"SSN = {SSN}\nNAME = {NAME}\nADDRESS = {ADDRESS}\n"
COMMAND = [sys.executable, "-m", "pdf_redact.cli"]


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "docs"
    path.mkdir()
    return path


@pytest.fixture
def cli(tmp_path, root):
    secrets_file = tmp_path / "secrets.txt"
    secrets_file.write_text(SECRETS_TEXT)
    secrets_file.chmod(0o600)

    def run(*options, code=0, file=str(secrets_file), text=None):
        command = [*COMMAND, str(root), "--secrets-file", file, *options]
        done = subprocess.run(command, capture_output=True, text=True, input=text)
        assert_clean(done.stdout)
        assert_clean(done.stderr)
        assert "Traceback" not in done.stderr
        assert done.returncode == code, done.stdout + done.stderr
        return done

    run.secrets_file = secrets_file
    return run


def tree(root):
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def hashes(root):
    return {
        p: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file() and "redacted" not in p.parts
    }


def add(root, name, *lines):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text_pdf(*lines).save(path)
    return path


def test_nested_tree(root, cli, tmp_path):
    add(root, "a.pdf", f"SSN {SSN}")
    add(root, "taxes/2024/return.PDF", NAME, "Keep me")
    add(root, "taxes/plain.pdf", "Nothing")
    (root / "notes.txt").write_text("not a pdf")
    before = hashes(root)
    done = cli("--report", str(tmp_path / "r.json"))
    assert tree(root) == [
        "a.pdf",
        "notes.txt",
        "redacted/a.redacted.pdf",
        "taxes/2024/redacted/return.redacted.pdf",
        "taxes/2024/return.PDF",
        "taxes/plain.pdf",
    ]
    assert hashes(root) == before
    assert "NO MATCHES" in done.stdout and "taxes/plain.pdf" in done.stdout
    output = root / "taxes/2024/redacted/return.redacted.pdf"
    assert "Keep me" in mupdf_text(output.read_bytes())
    report = (tmp_path / "r.json").read_text()
    assert_clean(report)
    statuses = {f["file"]: f["status"] for f in json.loads(report)["files"]}
    assert statuses == {
        "a.pdf": "redacted",
        "taxes/2024/return.PDF": "redacted",
        "taxes/plain.pdf": "no-matches",
    }


def test_bad_files_do_not_stop_the_run(root, cli):
    (root / "a_corrupt.pdf").write_bytes(f"%PDF-1.7 {SSN}".encode())
    options = {"user_pw": "u", "owner_pw": "o"}
    text_pdf(SSN).save(
        root / "b_locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, **options
    )
    add(root, "c_good.pdf", SSN)
    done = cli(code=1)
    assert "needs a password" in done.stdout and "damaged" in done.stdout
    assert (root / "redacted/c_good.redacted.pdf").exists()
    assert os.listdir(root / "redacted") == ["c_good.redacted.pdf"]


def test_dry_run(root, cli):
    add(root, "a.pdf", SSN, SSN)
    done = cli("--dry-run")
    assert "would-redact" in done.stdout and "SSN x2" in done.stdout
    assert tree(root) == ["a.pdf"]


def test_rerun_skips_and_force_replaces(root, cli):
    add(root, "a.pdf", SSN)
    cli()
    output = root / "redacted/a.redacted.pdf"
    first = output.stat().st_ino
    done = cli()
    assert "SKIPPED, NOT RE-VERIFIED" in done.stdout
    assert output.stat().st_ino == first
    cli("--force")
    assert output.stat().st_ino != first
    assert tree(root) == ["a.pdf", "redacted/a.redacted.pdf"]


def test_symlinks_are_not_followed(root, cli, tmp_path):
    outside = tmp_path / "outside"
    target = add(outside, "x.pdf", SSN)
    (root / "link.pdf").symlink_to(target)
    (root / "linkdir").symlink_to(outside)
    done = cli()
    assert "2 symbolic link(s) not followed" in done.stdout
    assert not (outside / "redacted").exists() and not (root / "redacted").exists()


def test_secrets_in_names(root, cli, tmp_path):
    add(root, f"{SSN}.pdf", SSN)
    add(root, "123456789.pdf", SSN)  # collides once masked
    add(root, "SSN.pdf", SSN)
    add(root, f"Zebulon_Quackenbush/{NAME} 1040.pdf", NAME)
    done = cli("--report", str(tmp_path / "r.json"))
    assert_clean((tmp_path / "r.json").read_text())
    assert "directory name contains a secret" in done.stderr
    assert sorted(os.listdir(root / "redacted")) == [
        "SSN-2.redacted.pdf",
        "SSN-3.redacted.pdf",
        "SSN.redacted.pdf",
    ]
    assert os.listdir(root / "Zebulon_Quackenbush/redacted") == [
        "NAME 1040.redacted.pdf"
    ]


def test_names_differing_only_in_case_do_not_collide():
    from pdf_redact.matching import Matcher
    from pdf_redact.scan import _output_names

    names = _output_names(["A.pdf", "a.PDF", "a.pdf"], Matcher([]))
    assert len({n.casefold() for n in names.values()}) == 3


def test_stdin_secrets(root, cli):
    add(root, "a.pdf", SSN)
    assert "SSN x1" in cli(file="-", text=SECRETS_TEXT).stdout


def test_group_readable_secrets_file_warns(root, cli):
    cli.secrets_file.chmod(0o640)
    assert "chmod 600" in cli().stderr


@pytest.mark.parametrize(
    "arguments",
    [["--secret", SSN], [f"--ssn={SSN}"], [f"--force={SSN}"], [SSN]],
)
def test_secret_typed_as_an_argument_is_not_echoed(root, cli, arguments):
    cli(*arguments, code=2)


def test_usage_errors(root, cli, tmp_path):
    cli(code=2, file=str(tmp_path / "missing"))
    cli(code=2, file="-", text=f"{SSN}\n")
    cli(code=2, file="-", text="")
    cli("--report", str(tmp_path / "no/such/dir.json"), code=2)
    cli("--report", str(root / "x.pdf"), code=2)
    cli("--report", str(cli.secrets_file), code=2)
    assert cli.secrets_file.read_text() == SECRETS_TEXT


def test_missing_directory(cli, root):
    root.rmdir()
    cli(code=2)


def test_empty_directory(cli):
    assert "no PDF files found" in cli().stdout


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_directory_and_file(root, cli):
    add(root, "locked/a.pdf", SSN)
    add(root, "b.pdf", SSN).chmod(0)
    (root / "locked").chmod(0)
    try:
        done = cli(code=1)
        assert done.stdout.count("could not be read") == 4  # listed and summarized
    finally:
        (root / "locked").chmod(0o700)


def test_termination_leaves_no_temp_file(root, cli):
    doc = text_pdf(SSN)
    for _ in range(300):
        doc.new_page().insert_text((72, 72), f"{SSN} filler text " * 5)
    doc.save(root / "big.pdf")
    command = [*COMMAND, str(root), "--secrets-file", str(cli.secrets_file)]
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    deadline = time.monotonic() + 20
    while not (root / "redacted").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    process.send_signal(signal.SIGTERM)
    _, errors = process.communicate(timeout=20)
    assert process.returncode == 130 and errors.strip() == "stopped"
    assert tree(root) == ["big.pdf"] and not (root / "redacted").exists()


def test_scans(root, cli, tmp_path):
    scan(*LINES).save(root / "scan.pdf")
    add(root, "text.pdf", SSN)
    done = cli("--no-ocr", code=1)
    assert "OCR is off" in done.stdout
    assert tree(root / "redacted") == ["text.redacted.pdf"]
    done = cli("--report", str(tmp_path / "r.json"))
    assert "REVIEW MANUALLY" in done.stdout
    files = json.loads((tmp_path / "r.json").read_text())["files"]
    assert files[0]["ocr_pages"] == [1] and files[0]["manual_review"]


def test_hidden_prompt(root):
    add(root, "a.pdf", SSN)
    try:
        master, slave = pty.openpty()
    except OSError:
        pytest.skip("no pseudo-terminals here (sandboxed); runs in Dockerfile.test")
    process = subprocess.Popen(
        [*COMMAND, str(root)],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        start_new_session=True,
        preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
    )
    os.close(slave)
    screen = b""
    for prompt, answer in [(b"Label: ", "SSN"), (b"(hidden): ", SSN), (b"Label: ", "")]:
        while prompt not in screen:
            screen += os.read(master, 1024)
        shown, screen = screen, b""
        assert_clean(shown)
        os.write(master, answer.encode() + b"\n")
    try:
        while chunk := os.read(master, 1024):
            screen += chunk
    except OSError:
        pass  # Linux reports the closed terminal this way
    assert process.wait(timeout=30) == 0
    assert_clean(screen)
    assert b"SSN x1" in screen


def test_report_temp_file_is_not_hidden(tmp_path, monkeypatch):
    """A strictly confined snap cannot create dotfiles directly in $HOME."""
    names = []
    replace = os.replace

    def spy(source, target):
        names.append(os.path.basename(source))
        replace(source, target)

    monkeypatch.setattr(os, "replace", spy)
    _write_report(tmp_path / "r.json", [], [], False)
    assert len(names) == 1 and not names[0].startswith(".")
    assert os.listdir(tmp_path) == ["r.json"]
