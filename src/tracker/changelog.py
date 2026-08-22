"""Changelog — query and display status-change history."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.storage.database import Database
from src.storage.models import StatusLog


def get_logs(
    job_id: int | None = None,
    days: int = 30,
    limit: int = 100,
) -> list[StatusLog]:
    """Query status change logs with optional filters."""
    with Database() as db:
        return db.get_status_logs(job_id=job_id, days=days, limit=limit)


def get_logs_with_job_info(
    days: int = 7,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Return recent logs enriched with job title and company name."""
    with Database() as db:
        return db.get_recent_logs_summary(days=days)


def record_job_added(job_id: int, title: str) -> None:
    """Log a job-import event (convenience wrapper)."""
    with Database() as db:
        db._insert_status_log(
            job_id=job_id,
            old_status="",
            new_status="job_added",
            source="auto",
        )
