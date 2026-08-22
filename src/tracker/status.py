"""Application status management — update, validate transitions, and record logs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.storage.database import Database
from src.storage.models import Application, ApplicationStatus


def get_application(job_id: int) -> Application | None:
    """Retrieve the application record for a job."""
    with Database() as db:
        return db.get_application(job_id)


def get_or_create_application(job_id: int) -> Application:
    """Get or initialise an application record."""
    with Database() as db:
        return db.ensure_application(job_id)


def apply_to_job(
    job_id: int,
    resume_version: str = "",
    notes: str = "",
) -> Application:
    """Mark a job as applied."""
    with Database() as db:
        db.ensure_application(job_id)
        return db.update_application(
            job_id=job_id,
            status=ApplicationStatus.APPLIED.value,
            notes=notes,
            resume_version=resume_version,
        )


def update_status(
    job_id: int,
    new_status: str,
    notes: str = "",
    source: str = "manual",
) -> Application | None:
    """Update the application status for a job.

    Returns the updated Application, or None if *new_status* is not a valid
    status value.

    NOTE: Non-standard TRANSITIONS are warned about but still applied —
    that lenient behaviour is documented design (see CLAUDE.md), not a bug.
    The *source* argument is threaded through to status_logs.source so the
    audit trail distinguishes manual vs automatic changes.
    """
    # Validate status value
    valid_statuses = ApplicationStatus.choices()
    if new_status not in valid_statuses:
        print(f"  [Tracker] Invalid status '{new_status}'. Choices: {valid_statuses}")
        return None

    with Database() as db:
        current = db.get_application(job_id)
        if current is None:
            current = db.ensure_application(job_id)

        old_status = current.status

        # Validate transition
        transitions = ApplicationStatus.valid_transitions()
        allowed = transitions.get(old_status, [])
        if new_status not in allowed and old_status != new_status:
            print(
                f"  [Tracker] ⚠️  Transition '{old_status}' → '{new_status}' "
                f"is not standard. Proceeding anyway."
            )

        return db.update_application(
            job_id=job_id,
            status=new_status,
            notes=notes,
            source=source,
        )


def get_stats() -> dict[str, int]:
    """Return aggregate application statistics."""
    with Database() as db:
        return db.get_stats()


def get_recent_logs(days: int = 7, job_id: int | None = None) -> list[dict[str, Any]]:
    """Return recent status change logs, optionally for a single job.

    job_id is pushed into SQL so filtering happens before the LIMIT.
    """
    with Database() as db:
        return db.get_recent_logs_summary(days=days, job_id=job_id)
