"""Redact one file: private temp file, verification, then an atomic rename."""

from __future__ import annotations

import multiprocessing
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .errors import RedactError
from .matching import Matcher
from .redact import redact
from .secrets import Secret
from .verify import verify

TEMP_PREFIX = ".pdf-redact-"


@dataclass
class FileResult:
    status: str  # redacted, no-matches, skipped, failed; dry runs: would-redact
    reason: str | None = None
    counts: dict[str, int] = field(default_factory=dict)  # matches on pages
    other: dict[str, int] = field(default_factory=dict)  # metadata, hidden text...
    ocr_pages: list[int] = field(default_factory=list)  # numbered from 1


def _process(
    source: Path, temp: Path | None, secrets: list[Secret], use_ocr: bool
) -> FileResult:
    """Redact `source` into `temp` and verify it. No `temp` means a dry run."""
    try:
        data = source.read_bytes()
    except OSError:
        raise RedactError("unreadable") from None
    matcher = Matcher(secrets)
    redacted = redact(data, matcher, use_ocr)
    result = FileResult(
        "would-redact",
        counts=dict(redacted.counts),
        other=dict(redacted.other),
        ocr_pages=[n + 1 for n in redacted.ocr_pages],
    )
    if not redacted.counts and not redacted.other:
        result.status = "no-matches"
    elif temp is not None:
        try:
            with open(temp, "wb") as handle:
                handle.write(redacted.data)
                handle.flush()
                os.fsync(handle.fileno())
            saved = temp.read_bytes()  # check what is on disk, not in memory
        except OSError:
            raise RedactError("write-failed") from None
        verify(saved, matcher, redacted)
        result.status = "redacted"
    return result


def _safe_process(*args) -> FileResult:
    """Turn every exception into a fixed reason, dropping its message."""
    try:
        return _process(*args)
    except RedactError as error:
        return FileResult("failed", error.code)
    except Exception:
        return FileResult("failed", "internal-error")


def _worker(connection, *args) -> None:
    # Native libraries may print document text, so silence the whole process.
    null = os.open(os.devnull, os.O_RDWR)
    for descriptor in (0, 1, 2):
        os.dup2(null, descriptor)
    connection.send(_safe_process(*args))
    connection.close()


def _run_isolated(*args) -> FileResult:
    """Run in a separate process, so a crash in a PDF library fails one file."""
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_worker, args=(sender, *args))
    process.start()
    sender.close()
    try:
        return receiver.recv()
    except EOFError:
        return FileResult("failed", "crashed")
    finally:
        receiver.close()
        process.terminate()
        process.join()


def _publish(temp: Path, output: Path, force: bool) -> None:
    try:
        if force:
            os.replace(temp, output)
            return
        try:
            os.link(temp, output)  # atomic, and refuses to overwrite
        except FileExistsError:
            raise RedactError("output-exists") from None
        except OSError:  # this filesystem has no hard links
            if output.exists():
                raise RedactError("output-exists") from None
            os.replace(temp, output)
    except OSError:
        raise RedactError("write-failed") from None


def _prepare_directory(directory: Path) -> bool:
    """Make sure the output directory exists. Returns whether it was created."""
    try:
        directory.mkdir(mode=0o700)
        return True
    except FileExistsError:
        if directory.is_symlink() or not directory.is_dir():
            raise RedactError("output-dir") from None
        return False
    except OSError:
        raise RedactError("output-dir") from None


def redact_file(
    source: Path,
    output: Path,
    secrets: list[Secret],
    *,
    use_ocr: bool = True,
    force: bool = False,
    dry_run: bool = False,
    isolate: bool = True,
) -> FileResult:
    """Write a verified, redacted copy of `source` to `output`.

    Never raises for a bad file. `output` exists afterwards only if every check
    passed, or if it was there before.
    """
    run = _run_isolated if isolate else _safe_process
    if dry_run:
        return run(source, None, secrets, use_ocr)
    if os.path.lexists(output) and not force:
        return FileResult("skipped", "exists, not re-verified")

    temp, created = None, False
    try:
        created = _prepare_directory(output.parent)
        try:
            handle, name = tempfile.mkstemp(".tmp", TEMP_PREFIX, output.parent)
        except OSError:
            raise RedactError("output-dir") from None
        os.close(handle)
        temp = Path(name)
        result = run(source, temp, secrets, use_ocr)
        if result.status == "redacted":
            _publish(temp, output, force)
        return result
    except RedactError as error:
        return FileResult("failed", error.code)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
        if created:
            try:
                output.parent.rmdir()  # only succeeds if nothing was written
            except OSError:
                pass
