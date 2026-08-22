"""Parse resume files (PDF, TXT, MD) into plain text for AI analysis."""

from __future__ import annotations

from pathlib import Path

# ---------------------------------------------------------------------------
# Maximum characters to extract (avoid bloating AI prompts)
# ---------------------------------------------------------------------------
MAX_CHARS = 6000


# ---------------------------------------------------------------------------
# PDF extraction
# ---------------------------------------------------------------------------
def extract_pdf_text(path: Path) -> str:
    """Extract all text from a PDF file using pypdf.

    Args:
        path: Path to a .pdf file.

    Returns:
        Extracted plain text (all pages concatenated).
    """
    from pypdf import PdfReader

    pages: list[str] = []
    with open(path, "rb") as fh:
        reader = PdfReader(fh)
        for page in reader.pages:
            text = page.extract_text()
            if text:
                pages.append(text)

    if not pages:
        return ""

    raw = "\n".join(pages)
    return _clean_text(raw)


# ---------------------------------------------------------------------------
# Plain-text extraction
# ---------------------------------------------------------------------------
def extract_text_file(path: Path) -> str:
    """Read a plain-text file (.txt or .md).

    Tries utf-8 first, then falls back to gb18030 (covers GBK/GB2312) for
    Chinese text files produced by Windows tools, then latin-1 (never fails).
    """
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return _clean_text(path.read_text(encoding=encoding))
        except UnicodeDecodeError:
            continue
    return _clean_text(path.read_text(encoding="latin-1"))


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def parse_resume(path: str) -> str:
    """Extract text from a resume file.

    Supported formats: .pdf, .txt, .md

    Args:
        path: Absolute or relative path to the resume file.

    Returns:
        Cleaned plain text, truncated to MAX_CHARS if necessary.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the file format is unsupported.
    """
    file_path = Path(path).resolve()
    if not file_path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")
    if not file_path.is_file():
        raise FileNotFoundError(f"Not a file: {file_path}")

    suffix = file_path.suffix.lower()

    if suffix == ".pdf":
        text = extract_pdf_text(file_path)
        print(f"  [Resume] Extracted {len(text)} chars from PDF ({file_path.name})")
    elif suffix in (".txt", ".md"):
        text = extract_text_file(file_path)
        print(f"  [Resume] Read {len(text)} chars from {file_path.name}")
    else:
        raise ValueError(
            f"Unsupported format '{suffix}'. Supported: .pdf, .txt, .md"
        )

    if not text.strip():
        print("  [Resume] ⚠️  No text extracted — file may be empty or image-based.")

    return text


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _clean_text(raw: str) -> str:
    """Remove excess whitespace while preserving paragraph breaks.

    - Collapses 3+ consecutive newlines into double newlines.
    - Strips leading/trailing whitespace from each line.
    - Truncates to MAX_CHARS.
    """
    lines = [line.strip() for line in raw.splitlines()]
    # Collapse runs of empty lines into single empty lines
    cleaned: list[str] = []
    prev_empty = False
    for line in lines:
        if not line:
            if not prev_empty:
                cleaned.append("")
                prev_empty = True
        else:
            cleaned.append(line)
            prev_empty = False

    text = "\n".join(cleaned).strip()
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS]
        # Try to break at the last complete line
        last_newline = text.rfind("\n")
        if last_newline > MAX_CHARS * 0.8:
            text = text[:last_newline]
    return text
