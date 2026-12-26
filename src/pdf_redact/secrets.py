"""Load secrets from a file, stdin or a hidden prompt."""

from __future__ import annotations

import getpass
import os
import stat
import sys
from dataclasses import dataclass, field

from .errors import ConfigError


@dataclass(frozen=True)
class Secret:
    label: str
    value: str = field(repr=False)  # keep the value out of reprs and tracebacks


def parse(text: str) -> list[Secret]:
    """Parse `label = value` lines. Errors name the line number only."""
    secrets = []
    for number, line in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        label, equals, value = line.partition("=")
        label, value = label.strip(), value.strip()
        if not equals or not label or not value:
            raise ConfigError(f"secrets line {number}: expected 'label = value'")
        secrets.append(Secret(label, value))
    return secrets


def check(secrets: list[Secret]) -> list[str]:
    """Reject unusable secrets and return warnings."""
    from .matching import Matcher, significant

    if not secrets:
        raise ConfigError("no secrets were supplied")
    warnings = []
    for number, secret in enumerate(secrets, 1):
        size = len(significant(secret.value))
        if size == 0:
            raise ConfigError(f"secret number {number} has no letters or digits")
        if size < 4:
            warnings.append(
                f"secret number {number} has under 4 characters and may match widely"
            )
    matcher = Matcher(secrets)
    for number, secret in enumerate(secrets, 1):
        if matcher.contains(secret.label):  # labels are printed, so must be safe
            raise ConfigError(f"the label of secret number {number} contains a secret")
    return warnings


def load(path: str | None) -> tuple[list[Secret], list[str]]:
    """Return (secrets, warnings). None prompts; '-' reads stdin."""
    warnings = []
    if path is None:
        secrets = _prompt()
    else:
        try:
            if path == "-":
                text = sys.stdin.read()
            else:
                with open(path, encoding="utf-8") as handle:
                    mode = os.fstat(handle.fileno()).st_mode
                    text = handle.read()
                if mode & (stat.S_IRWXG | stat.S_IRWXO):
                    warnings.append(
                        "the secrets file is accessible by group or others; "
                        "run chmod 600 on it"
                    )
        except (OSError, UnicodeDecodeError):
            raise ConfigError("the secrets file could not be read as UTF-8") from None
        secrets = parse(text)
    return secrets, warnings + check(secrets)


def _prompt() -> list[Secret]:
    if not sys.stdin.isatty():
        raise ConfigError("no terminal to prompt on; use --secrets-file FILE or -")
    print("Enter secrets. Leave the label empty to finish.", file=sys.stderr)
    secrets = []
    while label := input("Label: ").strip():
        value = getpass.getpass("Value (hidden): ").strip()
        if value:
            secrets.append(Secret(label, value))
    return secrets
