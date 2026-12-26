"""Failures that are safe to show: fixed codes only, never document text."""

REASONS = {
    "encrypted": "needs a password to open",
    "permission-restricted": "encrypted with owner restrictions",
    "corrupt": "not a readable PDF, or damaged and needing repair",
    "unreadable": "the file or directory could not be read",
    "needs-ocr": "has pages that need OCR, and OCR is off",
    "ocr-unavailable": "has pages that need OCR, but Tesseract data was not found",
    "ocr-page-too-large": "has a page too large to OCR",
    "output-dir": "the redacted/ directory could not be used",
    "output-exists": "an output file appeared during the run",
    "write-failed": "the output could not be written",
    "verify-text": "verification: a secret is still in the page text (PyMuPDF)",
    "verify-pypdf": "verification: a secret is still in the page text (pypdf)",
    "verify-objects": "verification: a secret is still in the PDF's internal data",
    "verify-structure": "verification: content that should be gone is still present",
    "verify-ocr": "verification: a secret is still readable in an image or drawing",
    "verify-unchecked": "verification: part of the file could not be checked",
    "crashed": "the worker process crashed",
    "internal-error": "unexpected internal error",
}


class RedactError(Exception):
    """Carries a reason code. Raise with `from None` to drop the original."""

    def __init__(self, code: str):
        assert code in REASONS
        super().__init__(code)
        self.code = code


class ConfigError(Exception):
    """Bad usage or configuration. The message must never contain a secret."""
