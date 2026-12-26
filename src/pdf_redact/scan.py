"""Find PDFs under a directory and choose safe output names."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .matching import Matcher

OUTPUT_DIR = "redacted"


@dataclass(frozen=True)
class Job:
    source: Path
    output: Path
    name: str  # path relative to the scanned directory, with secrets masked


@dataclass
class Scan:
    jobs: list[Job] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)  # masked directory names
    symlinks: int = 0
    warnings: list[str] = field(default_factory=list)


def printable(name: str) -> str:
    """Escape control characters and undecodable bytes for terminals and logs."""
    return "".join(
        c if c.isprintable() else c.encode("unicode_escape", "replace").decode()
        if not 0xD800 <= ord(c) <= 0xDFFF
        else "?"
        for c in name
    )


def _masked(path: Path, matcher: Matcher) -> str:
    # Joined text is checked too, in case a secret spans directory levels.
    masked = "/".join(matcher.mask(part) for part in path.parts) or "."
    return printable(matcher.mask(masked))


def _file_label(label: str) -> str:
    return re.sub(r"[^\w-]+", "_", label).strip("_") or "secret"


def _output_names(names: list[str], matcher: Matcher) -> dict[str, str]:
    """Map source names in one directory to distinct output names."""
    taken: set[str] = set()
    result = {}
    # Names without secrets go first, so masking never changes theirs.
    for name in sorted(names, key=lambda n: (matcher.mask(n) != n, n)):
        stem = matcher.mask(name[: -len(".pdf")], _file_label)
        candidate, number = f"{stem}.redacted.pdf", 1
        while candidate.casefold() in taken:
            number += 1
            candidate = f"{stem}-{number}.redacted.pdf"
        taken.add(candidate.casefold())
        result[name] = candidate
    return result


def scan(root: Path, matcher: Matcher) -> Scan:
    found = Scan()

    def unreadable(error: OSError) -> None:
        directory = Path(error.filename).relative_to(root)
        found.unreadable.append(_masked(directory, matcher))

    for current, directories, files in os.walk(root, onerror=unreadable):
        here = Path(current)
        for name in directories:
            found.symlinks += (here / name).is_symlink()
        # os.walk lists linked directories but does not enter them.
        directories[:] = sorted(d for d in directories if d.casefold() != OUTPUT_DIR)
        names = []
        for name in files:
            if not name.lower().endswith(".pdf"):
                continue
            if (here / name).is_symlink():
                found.symlinks += 1
            elif (here / name).is_file():
                names.append(name)
        if not names:
            continue
        relative = here.relative_to(root)
        if _masked(relative, matcher) != printable(relative.as_posix()):
            found.warnings.append(
                f"a directory name contains a secret: {_masked(relative, matcher)}"
            )
        outputs = _output_names(names, matcher)
        for name in sorted(names):
            found.jobs.append(
                Job(
                    here / name,
                    here / OUTPUT_DIR / outputs[name],
                    _masked(relative / name, matcher),
                )
            )
    if any(matcher.contains(part.replace("_", " ")) for part in root.parts):
        found.warnings.append("the path of the scanned directory contains a secret")
    found.jobs.sort(key=lambda job: job.source)
    return found
