"""Command line interface. Prints labels and masked names, never secrets."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import tempfile
from pathlib import Path

from . import secrets
from .errors import REASONS, ConfigError
from .matching import Matcher
from .pipeline import FileResult, redact_file
from .scan import OUTPUT_DIR, Job, Scan, scan

OK, FAILED, USAGE = 0, 1, 2


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        # argparse quotes the bad argument, which could be a mistyped secret.
        self.print_usage(sys.stderr)
        self.exit(USAGE, "error: invalid arguments (details withheld); see --help\n")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="pdf-redact",
        allow_abbrev=False,
        description="Permanently remove secrets from every PDF under a directory. "
        "Verified copies go to redacted/ beside each original.",
        epilog="Exit codes: 0 all fine, 1 any file failed, 2 usage or configuration "
        "error. Secrets are never accepted as arguments.",
    )
    parser.add_argument("directory", metavar="DIR", help="directory to scan")
    parser.add_argument(
        "--secrets-file",
        metavar="FILE",
        help="lines of 'label = value'; '-' reads stdin; omit to be prompted",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="report matches; write no PDFs"
    )
    parser.add_argument(
        "--no-ocr", action="store_true", help="fail files with pages that need OCR"
    )
    parser.add_argument(
        "--force", action="store_true", help="replace existing redacted output"
    )
    parser.add_argument("--report", metavar="FILE", help="write a JSON report")
    return parser


def _say(message: str) -> None:
    print(message, flush=True)


def _warn(message: str) -> None:
    print(f"warning: {message}", file=sys.stderr, flush=True)


def _counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{label} x{n}" for label, n in sorted(counts.items()))


def _describe(name: str, result: FileResult) -> str:
    parts = []
    if result.reason:
        parts.append(REASONS.get(result.reason, result.reason))
    if result.counts:
        parts.append(_counts(result.counts))
    if result.other:
        parts.append(f"hidden or metadata: {_counts(result.other)}")
    if result.ocr_pages:
        parts.append("OCR used, review manually")
    return f"{result.status:<12} {name}" + (f"  ({'; '.join(parts)})" if parts else "")


def _summary(results: list[tuple[str, FileResult]], found: Scan) -> None:
    def names(test) -> list[str]:
        return [name for name, result in results if test(result)]

    def section(title: str, items: list[str]) -> None:
        if items:
            _say(f"\n{title}")
            for item in items:
                _say(f"  {item}")

    section(
        "NO MATCHES - check these; a miss can mean a typo or bad OCR:",
        names(lambda r: r.status == "no-matches"),
    )
    section(
        "SKIPPED, NOT RE-VERIFIED - output already exists; --force replaces it:",
        names(lambda r: r.status == "skipped"),
    )
    section(
        "REVIEW MANUALLY - these depended on OCR, which can misread:",
        names(lambda r: r.ocr_pages),
    )
    section(
        "FAILED - no redacted copy was written:",
        [
            f"{name}: {REASONS[result.reason]}"
            for name, result in results
            if result.status == "failed"
        ],
    )
    totals: dict[str, int] = {}
    for _, result in results:
        totals[result.status] = totals.get(result.status, 0) + 1
    tally = ", ".join(f"{n} {status}" for status, n in sorted(totals.items()))
    _say(f"\n{tally or 'no PDF files found'}")
    if found.symlinks:
        _say(f"{found.symlinks} symbolic link(s) not followed")


def _write_report(path: Path, results, warnings: list[str], dry_run: bool) -> None:
    report = {
        "dry_run": dry_run,
        "warnings": warnings,
        "files": [
            {
                "file": name,
                "status": result.status,
                "reason": result.reason,
                "matches": result.counts,
                "hidden_or_metadata_matches": result.other,
                "ocr_pages": result.ocr_pages,
                "manual_review": bool(result.ocr_pages),
            }
            for name, result in results
        ],
    }
    # mkstemp makes the file private; the rename keeps a half-written one away.
    # Its name has no leading dot: snaps cannot write dotfiles directly in $HOME.
    handle, temp = tempfile.mkstemp(".tmp", "pdf-redact-report-", path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(report, out, indent=2)
            out.write("\n")
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _check_paths(args) -> tuple[Path, Path | None]:
    root = Path(args.directory)
    if not root.is_dir():
        raise ConfigError("DIR is not a directory")
    root = root.resolve()
    if root.name.casefold() == OUTPUT_DIR:
        raise ConfigError("DIR is itself an output directory")
    if args.report is None:
        return root, None
    report = Path(args.report)
    if not report.parent.is_dir() or report.is_dir() or report.is_symlink():
        raise ConfigError("the report path is not usable")
    if report.suffix.lower() == ".pdf" or (
        args.secrets_file not in (None, "-")
        and report.resolve() == Path(args.secrets_file).resolve()
    ):
        raise ConfigError("the report would overwrite a PDF or the secrets file")
    return root, report


def _run(args) -> int:
    root, report = _check_paths(args)
    supplied, warnings = secrets.load(args.secrets_file)
    found = scan(root, Matcher(supplied))
    warnings += found.warnings
    for warning in warnings:
        _warn(warning)

    results = [(name, FileResult("failed", "unreadable")) for name in found.unreadable]
    for name, result in results:
        _say(_describe(name, result))
    for job in found.jobs:
        result = _redact(job, supplied, args)
        results.append((job.name, result))
        _say(_describe(job.name, result))
    _summary(results, found)
    if report is not None:
        try:
            _write_report(report, results, warnings, args.dry_run)
        except OSError:
            raise ConfigError("the report could not be written") from None
    return FAILED if any(r.status == "failed" for _, r in results) else OK


def _redact(job: Job, supplied: list[secrets.Secret], args) -> FileResult:
    return redact_file(
        job.source,
        job.output,
        supplied,
        use_ocr=not args.no_ocr,
        force=args.force,
        dry_run=args.dry_run,
    )


def _stop(*_) -> None:
    raise KeyboardInterrupt  # unwinds normally, so temp files are deleted


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    signal.signal(signal.SIGTERM, _stop)
    try:
        return _run(args)
    except ConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        return USAGE
    except (KeyboardInterrupt, EOFError):
        print("stopped", file=sys.stderr)
        return 130
    except Exception:
        # A traceback could show document text or a secret.
        print("error: unexpected internal error (details withheld)", file=sys.stderr)
        return FAILED


if __name__ == "__main__":
    sys.exit(main())
