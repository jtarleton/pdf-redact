Act as world class Linux and Python engineer. I want to package my existing Python script `pdf_redact.py` into a standalone Unix CLI command (`pdf-redact`) and configure it to be built and distributed as a Snap package.

Current command is: .venv/bin/python -m pdf_redact.cli <absolute path to a target directory containing PDF files with trailing slash>

Please inspect the current directory and `pdf_redact.cli` first, then execute the following tasks:

1. **Refactor into a Standard Python Package:**
   - Restructure the project into a clean layout (e.g., `src/pdf_redact/` or `pdf_redact/` with `__init__.py` and `cli.py`).
   - Ensure there is a clean `main()` entry point function that handles CLI arguments (using `argparse` or whatever argument parser the script currently uses) and runs the redaction logic.
   - Preserve all existing functionality, imports, and error handling from `pdf-redactor.py`.

2. **Create `pyproject.toml`:**
   - Configure `setuptools` as the build backend.
   - Inspect `pdf-redactor.py` for any third-party imports (e.g., PyMuPDF/fitz, pypdf, pdfplumber, Pillow, etc.) and automatically add them to `[project.dependencies]`.
   - Define the console script entry point under `[project.scripts]`:
     `pdf-redactor = "pdf_redactor.cli:main"`

3. **Create Snap Packaging Configuration (`snap/snapcraft.yaml`):**
   - Use `base: core24`, `confinement: strict`, and `grade: stable`.
   - Configure the `python` plugin (`source: .`) to build the package and install all dependencies cleanly inside the snap.
   - Define the `apps.pdf-redactor` entry pointing to `bin/pdf-redactor`.
   - **Important for PDF tools:** Because `strict` confinement blocks access to user files by default, add the `home` and `removable-media` plugs to `apps.pdf-redactor.plugs` so users can actually read and write PDF files in their directories.
   - Check if any Python PDF libraries used in the script require underlying system libraries (like `libmupdf`, `poppler-utils`, `tesseract-ocr`, or `libgl1`) and include them in `stage-packages` if needed.

4. **Verification & Instructions:**
   - Run a quick local test or `pip install -e .` check (if in a virtual environment) to verify the entry point syntax is valid.
   - Provide the exact terminal commands I need to run next to build the `.snap` file (`snapcraft`), install it locally (`--dangerous`), and test `pdf-redactor` on a sample PDF.

Before making major file deletions, show me the proposed directory tree and confirm if any system-level dependencies are needed for the PDF libraries found in my code.




