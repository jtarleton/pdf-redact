# Build `pdf-redact`: a recursive PDF redaction CLI

## Goal
Build a Python command-line tool for Ubuntu. I point it at a directory. It
recursively finds every PDF, permanently removes the sensitive strings I supply,
and writes a redacted copy near each original. The documents are tax returns and
bank/credit card statements.

The worst outcome is a file that looks redacted but isn't. When in doubt, the
tool must fail loudly and not produce that file.

## Scope
- In: CLI, tests, README.
- Out: PDF viewer, website, web API, automatic PII detection. Keep the redaction
  logic in an importable module, separate from the CLI, so a website can call it
  later.

## Stack
- Python 3.11+, `pyproject.toml`, `src/` layout, `pdf-redact` entry point
- PyMuPDF for redaction, `pypdf` for independent verification
- Tesseract for OCR, `argparse` for the CLI, `pytest` for tests
- Ask before adding any other runtime dependency
- Check current PyMuPDF docs for API details instead of relying on memory

## CLI
    pdf-redact DIR --secrets-file FILE [options]

- `--secrets-file FILE`: one per line as `label = value`; `#` starts a comment.
  `-` reads stdin. Warn if the file is readable by group or others.
- With no secrets file, prompt with hidden input.
- Never accept secret values as arguments; they leak into `ps` and shell history.
- `--dry-run`: report match counts per file and label; write nothing
- `--no-ocr`: skip OCR; files with pages that need it are then reported as failed
- `--force`: replace existing redacted output
- `--report FILE`: JSON report

## Output
- `taxes/2024/return.pdf` becomes `taxes/2024/redacted/return.redacted.pdf`
- Never modify, move or delete an original.
- Skip `redacted/` directories when scanning. Don't follow symlinks. Match
  `.pdf` case-insensitively.
- Skip existing outputs unless `--force`, and list them as "skipped, not
  re-verified".
- Work in a private temp file (0600) in the destination directory. Rename it into
  place atomically only after verification passes. Delete it on any failure.
- If a filename contains a secret, replace that part in the output name with its
  label, and mask it in logs and reports. Handle name collisions. Warn when a
  parent directory name contains a secret.

## Matching
- Case-insensitive, Unicode-normalized, whitespace-tolerant.
- Numeric secrets such as SSNs, phones and accounts match with any mix of spaces,
  hyphens, dots or parentheses: `123-45-6789`, `123 45 6789` and `123456789` are
  the same.
- Don't match a numeric secret inside a longer run of digits.
- Match across line breaks (addresses) and text split over several spans, such as
  one digit per form box.
- Suggested approach: extract characters with bounding boxes, build normalized
  text with an index map back to those boxes, match, then redact the boxes.
  `page.search_for()` alone is not enough.
- Warn on secrets under 4 characters. Don't infer variants such as the last 4
  digits; I'll list those as separate secrets.

## Redaction
- Actually remove content with redaction annotations plus `apply_redactions()`,
  including overlapped image pixels. Never just draw a box on top.
- Limit removal of neighboring text; adjacent lines should survive.
- Flatten form fields and annotations into page content before matching.
- Remove metadata, XMP, attachments, JavaScript, thumbnails, bookmarks and link
  targets. Handle hidden text and hidden layers too.
- Do a full, garbage-collected save. Never an incremental save, which can retain
  the old content.
- OCR image-only pages and image regions on mixed pages, then blank the matching
  pixels.

## Verification (required for every output)
1. Reopen the saved file and rerun the full matcher with PyMuPDF.
2. Extract the text with pypdf and run the same normalized match.
3. Check metadata, form values, annotations, bookmarks, links, attachments and
   decompressed streams.
4. Render the pages where OCR was used, OCR them again, and match again.

Any hit means failure and no output file. If a page can't be checked, that file
fails too.

## Results
Give each file one status: `redacted`, `no-matches`, `skipped`, or `failed` with
a reason. Don't write a copy for `no-matches`; list these files prominently, since
a miss may mean a typo or bad OCR. Flag OCR-dependent files for manual review.

One bad file must not stop the run. Encrypted, corrupt or unreadable PDFs are
failures. Exit codes: 0 all fine, 1 any file failed, 2 usage or configuration
error.

Never print or log a secret or surrounding document text, including in exceptions
and tracebacks. Use labels only. Make no network calls.

## Tests
Generate all fixtures in code with fake data. **Do not open, search for or request
my real PDFs or secrets file.** Cover at least:
- plain text, each number format, longer digit runs that must not match
- an address over two lines, and one digit per box
- form fields, annotations, metadata, bookmarks, attachments
- scanned and mixed pages (rotated pages too)
- encrypted and corrupt files; nested directories; symlinks; reruns
- secrets in filenames, and secrets absent from all output and tracebacks
- a forced verification failure leaves no output or temp file behind
- originals are byte-identical after a run
- nearby non-secret text survives

## How to work
1. Give me a short plan with the module layout and any risks, then wait for my OK.
2. Build text redaction and verification first, with tests. Then add the
   directory walk and CLI, then OCR.
3. Run the full test suite after each stage and fix the causes of failures. Never
   weaken a test or a verification check to get it to pass.
4. Finish with a demo on a generated directory tree, showing the actual output.
5. Write a README covering install (including apt packages), usage and known
   limits. Add the secrets file, `*.pdf` and `redacted/` to `.gitignore`.

Prefer simple, readable code. If a requirement proves impractical, tell me rather
than quietly dropping it.


