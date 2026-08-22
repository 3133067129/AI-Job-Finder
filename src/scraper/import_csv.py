"""CSV import — manual fallback when scraping is blocked."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.storage.models import Job


# Expected CSV columns (header names we accept)
EXPECTED_COLUMNS = [
    "title", "company_name", "salary", "location",
    "experience", "education", "description", "boss_name",
    "platform_url",
]


def _read_csv_text(path: Path) -> str:
    """Read CSV bytes with encoding fallback (utf-8-sig → gb18030 → latin-1).

    Handles BOM files and GBK/GB2312 exports from Chinese Excel.
    """
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="latin-1")


def import_csv(file_path: str | Path) -> list[Job]:
    """Parse a CSV file and return a list of Job objects.

    The CSV must have a header row with at minimum ``title`` and ``company_name``.
    Extra columns are silently ignored.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {path}")

    jobs: list[Job] = []
    reader = csv.DictReader(io.StringIO(_read_csv_text(path)))
    if reader.fieldnames is None:
        raise ValueError("CSV has no header row.")

    for row_num, row in enumerate(reader, start=2):
        # Build a dict with known columns only
        data: dict[str, str] = {}
        for col, val in row.items():
            if col is None:
                continue
            key = col.lower().strip()
            if key in EXPECTED_COLUMNS:
                data[key] = val.strip() if val else ""

        title = data.get("title", "")
        company = data.get("company_name", "")
        if not title or not company:
            print(f"  [CSV] Skipping row {row_num}: missing title or company_name")
            continue

        jobs.append(
            Job(
                title=title,
                company_name=company,
                salary=data.get("salary", ""),
                location=data.get("location", ""),
                experience=data.get("experience", ""),
                education=data.get("education", ""),
                description=data.get("description", ""),
                boss_name=data.get("boss_name", ""),
                platform_url=data.get("platform_url", ""),
                source="csv_import",
                fetched_at=datetime.now(timezone.utc),
            )
        )

    return jobs
