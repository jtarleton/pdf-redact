# pdf-redact

Finds every PDF under a directory, permanently removes the strings you supply,
and writes a verified, redacted copy near each original. Originals are never
changed. If a copy cannot be fully checked, it is not written.

## Install (Ubuntu 24.04)

Needs Python 3.11 or later.

    sudo apt install python3-venv tesseract-ocr tesseract-ocr-eng
    python3 -m venv ~/.venvs/pdf-redact
    ~/.venvs/pdf-redact/bin/pip install /path/to/pdf-redactor
    ~/.venvs/pdf-redact/bin/pdf-redact --help

After installation the tool makes no network calls.

## Secrets file

One `label = value` per line. `#` starts a comment line.

    # secrets.txt
    SSN = 123-45-6789
    SSN last 4 = 6789
    Name = Jane Q. Example
    Address = 1 Example Street, Sampletown, IL 60000

Keep it private with `chmod 600 secrets.txt`, and delete it when you are done.
Labels are printed and used in file names, so they must not contain a secret.

- Case, accents, spacing and line breaks are ignored.
- Numbers match with any mix of spaces, hyphens, dots or parentheses, but not
  inside a longer run of digits.
- Variants are not guessed. List each one: the last 4 digits, `Jane Example`
  without the initial, a maiden name, `St` as well as `Street`.
- Values under 4 characters cause a warning, because they can match widely.

## Usage

    pdf-redact DIR --secrets-file secrets.txt --dry-run   # look first
    pdf-redact DIR --secrets-file secrets.txt

| Option | Effect |
|---|---|
| `--secrets-file FILE` | Read secrets from `FILE`, or from stdin with `-`. Without it, you are prompted with hidden input |
| `--dry-run` | Report matches and write no PDFs |
| `--no-ocr` | Skip OCR. Files with pages that need it fail |
| `--force` | Replace existing redacted copies |
| `--report FILE` | Write a JSON report |

`taxes/2024/return.pdf` becomes `taxes/2024/redacted/return.redacted.pdf`. A
secret in a file name is replaced by its label. Directories named `redacted` and
symbolic links are not scanned.

| Status | Meaning |
|---|---|
| `redacted` | A copy was written and passed every check |
| `no-matches` | Nothing was found and no copy was written. Check for typos or bad OCR |
| `skipped` | A copy already exists. It was not checked again |
| `failed` | No copy was written; the reason is shown |

A dry run shows `would-redact` instead of `redacted`. It does not run the final
verification, so a file can still fail in the real run.

Exit codes: 0 all fine, 1 any file failed, 2 usage or configuration error, 130
interrupted. `no-matches` and `skipped` count as fine, so read the summary.

## What a redacted copy loses

Form fields and annotations become plain page content. Metadata, bookmarks,
links, attachments, scripts, accessibility tags and all invisible text are
removed, so scans are no longer searchable and digital signatures are gone.

## Known limits

**Look through every copy before you share it**, above all those listed under
"REVIEW MANUALLY".

- **OCR can miss a secret**, and the second OCR pass can miss it the same way.
  Handwriting, poor scans, unusual fonts and low contrast are the main risks.
  OCR reads English only.
- **Many statements need OCR** because a logo is an image. They are flagged for
  review, and they fail with `--no-ocr`.
- **Encrypted PDFs fail**, including those that open without a password but
  restrict editing or copying. Damaged PDFs fail too.
- A secret split across two pages is not found.
- Text drawn as shapes can be missed on a page that also has normal text, if
  there are only a few shapes.
- Only the strings you list are removed. Other identifying details, such as
  barcodes, photos and signatures, stay.
- A black box shows roughly how long the removed text was.
- Secrets in directory names cause a warning; directories are not renamed.

## Use from Python

    from pathlib import Path
    from pdf_redact.pipeline import redact_file
    from pdf_redact.secrets import Secret

    if __name__ == "__main__":  # needed: each file runs in its own process
        result = redact_file(
            Path("in.pdf"), Path("redacted/in.redacted.pdf"), [Secret("SSN", "...")]
        )
        print(result.status, result.reason)

## Tests

All fixtures are generated from fake data.

    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
    ./run-tests.sh .venv/bin/python

    # or on Ubuntu, without network access
    docker build -f Dockerfile.test -t pdf-redact-test .
    docker run --rm --network none pdf-redact-test
