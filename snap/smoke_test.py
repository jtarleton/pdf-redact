"""Check an installed pdf-redact snap. Needs reportlab, pillow and pypdf.

Uses fake data, and works in the home directory because the snap is confined.
"""

import json
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader
from reportlab.pdfgen import canvas

TEXT = "SSN 123-45-6789 public line"

# The report goes directly in the home directory, where dotfiles are blocked.
with (
    tempfile.TemporaryDirectory(prefix="pdf-redact-smoke-", dir=Path.home()) as name,
    tempfile.NamedTemporaryFile(
        prefix="pdf-redact-smoke-", suffix=".json", dir=Path.home()
    ) as report,
):
    root = Path(name)
    page = canvas.Canvas(str(root / "text.pdf"))
    page.drawString(72, 700, TEXT)
    page.save()
    scan = Image.new("RGB", (1700, 2200), "white")
    ImageDraw.Draw(scan).text(
        (200, 300), TEXT, fill="black", font=ImageFont.load_default(48)
    )
    scan.save(root / "scan.pdf", resolution=200)

    subprocess.run(
        ["snap", "run", "pdf-redact", name, "--secrets-file", "-"]
        + ["--report", report.name],
        input="SSN = 123-45-6789\n",
        text=True,
        check=True,
    )
    files = json.loads(Path(report.name).read_text())["files"]
    results = {f["file"]: (f["status"], f["manual_review"]) for f in files}
    assert results == {
        "text.pdf": ("redacted", False),
        "scan.pdf": ("redacted", True),
    }, results
    text = PdfReader(root / "redacted/text.redacted.pdf").pages[0].extract_text()
    assert "6789" not in text and "public line" in text, "wrong text left behind"
    assert (root / "redacted/scan.redacted.pdf").is_file()
print("snap smoke test passed")
