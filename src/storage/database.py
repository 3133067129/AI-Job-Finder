"""SQLite database layer — connect, initialise, and CRUD operations."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.config import get_db_path
from src.storage.models import (
    POPULATE_SEQ_SQL,
    SCHEMA_DDL,
    SCHEMA_MIGRATIONS,
    Application,
    ApplicationStatus,
    Company,
    Job,
    JobAnalysis,
    StatusLog,
    application_from_row,
    analysis_from_row,
    company_from_row,
    job_from_row,
    status_log_from_row,
)


# ---------------------------------------------------------------------------
# Connection management
# ---------------------------------------------------------------------------
class Database:
    """Thin wrapper around a SQLite connection with app-specific helpers."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path or get_db_path()
        self._conn: sqlite3.Connection | None = None

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------
    def __enter__(self) -> "Database":
        self._conn = sqlite3.connect(str(self._db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        # Wait up to 30s for a concurrent writer instead of failing fast
        self._conn.execute("PRAGMA busy_timeout=30000")
        return self

    def __exit__(self, *args: Any) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("Database not connected. Use `with Database() as db:`")
        return self._conn

    # ------------------------------------------------------------------
    # Schema init
    # ------------------------------------------------------------------
    def init_schema(self) -> None:
        """Create all tables and indexes if they don't exist. Apply migrations."""
        self.conn.executescript(SCHEMA_DDL)
        # Run migrations. Only "duplicate column" errors are expected on
        # already-migrated DBs — any other OperationalError is a real
        # failure and must not be silently swallowed.
        for migration in SCHEMA_MIGRATIONS:
            try:
                self.conn.execute(migration)
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        self.conn.commit()
        # Populate seq for existing rows that don't have one yet
        try:
            self.conn.execute(POPULATE_SEQ_SQL)
            self.conn.commit()
        except sqlite3.OperationalError as exc:
            raise RuntimeError(f"seq 回填失败: {exc}") from exc

        # Guarantee seq uniqueness before creating the UNIQUE index.
        # Legacy DBs may hold duplicate seq values (old non-atomic
        # MAX(seq)+1 assignment under concurrent writers) — renumber by id.
        dupes = self.conn.execute(
            """SELECT COUNT(*) FROM (
                 SELECT seq FROM jobs WHERE seq IS NOT NULL
                 GROUP BY seq HAVING COUNT(*) > 1
               )"""
        ).fetchone()[0]
        if dupes:
            print(f"  [DB] ⚠️ 发现 {dupes} 个重复 seq，正在重新编号...")
            self.conn.execute(
                """UPDATE jobs SET seq = (
                     SELECT new_seq FROM (
                       SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS new_seq
                       FROM jobs
                     ) AS ranked WHERE ranked.id = jobs.id
                   )"""
            )
            self.conn.commit()
        try:
            self.conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_seq_unique ON jobs(seq)"
            )
            self.conn.commit()
        except sqlite3.OperationalError as exc:
            if "unique" not in str(exc).lower():
                raise
            print(f"  [DB] ⚠️ seq UNIQUE 索引创建失败: {exc}")

    # ==================================================================
    # Jobs
    # ==================================================================
    def _find_duplicate(self, job: Job) -> int | None:
        """Return the id of an existing duplicate job, or None.

        Dedup key: (platform_url, title) when a URL is present; otherwise
        (title, company_name). The old key treated every URL-less job with
        the same title as a duplicate — CSV imports without URLs silently
        dropped same-title jobs from different companies.
        """
        if job.platform_url:
            row = self.conn.execute(
                "SELECT id FROM jobs WHERE platform_url = ? AND title = ?",
                (job.platform_url, job.title),
            ).fetchone()
        else:
            row = self.conn.execute(
                """SELECT id FROM jobs
                   WHERE (platform_url = '' OR platform_url IS NULL)
                     AND title = ? AND company_name = ?""",
                (job.title, job.company_name),
            ).fetchone()
        return row["id"] if row else None

    def insert_job(self, job: Job) -> int | None:
        """Insert a job and return its new id (None if it was a duplicate).

        seq is assigned as MAX(seq)+1; on a concurrent collision (WAL allows
        multiple writers) the insert is retried with a fresh MAX after
        re-checking the dedup key.
        """
        existing_id = self._find_duplicate(job)
        if existing_id is not None:
            return None

        for _attempt in range(3):
            # Auto-assign next seq number
            max_seq = self.conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM jobs"
            ).fetchone()[0]

            try:
                cursor = self.conn.execute(
                    """INSERT INTO jobs (seq, title, company_name, salary, location,
                       experience, education, description, boss_name, platform_url,
                       source, search_keyword, fetched_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        max_seq,
                        job.title,
                        job.company_name,
                        job.salary,
                        job.location,
                        job.experience,
                        job.education,
                        job.description,
                        job.boss_name,
                        job.platform_url,
                        job.source,
                        job.search_keyword or "",
                        job.fetched_at.isoformat() if job.fetched_at else datetime.now(timezone.utc).isoformat(),
                    ),
                )
                self.conn.commit()
                return cursor.lastrowid
            except sqlite3.IntegrityError as exc:
                if "seq" not in str(exc).lower():
                    raise
                # Concurrent writer won the seq race — roll back and retry
                self.conn.rollback()
                # It may also have inserted the same job meanwhile
                if self._find_duplicate(job) is not None:
                    return None

        raise RuntimeError(f"无法插入岗位（seq 冲突重试耗尽）: {job.title}")

    def get_job(self, job_id: int) -> Job | None:
        row = self.conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return job_from_row(dict(row)) if row else None

    def list_jobs(
        self,
        status: str | None = None,
        sort_by: str = "fetched_at",
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List jobs, optionally filtered by application status, with analysis joined."""
        query = """
            SELECT j.*, a.status AS app_status, ja.match_score
            FROM jobs j
            LEFT JOIN applications a ON j.id = a.job_id
            LEFT JOIN job_analyses ja ON j.id = ja.job_id
        """
        params: list[Any] = []
        if status:
            query += " WHERE a.status = ?"
            params.append(status)

        order_cols = {
            "fetched_at": "j.fetched_at DESC",
            "match_score": "ja.match_score DESC",
            "title": "j.title ASC",
            "company": "j.company_name ASC",
        }
        order = order_cols.get(sort_by, "j.fetched_at DESC")
        query += f" ORDER BY {order} LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = self.conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def count_jobs(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

    def update_job(self, job_id: int, **fields: Any) -> None:
        """Update arbitrary fields on a job row."""
        allowed = {"title", "company_name", "salary", "location", "experience",
                   "education", "description", "boss_name", "platform_url"}
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        self.conn.execute(
            f"UPDATE jobs SET {set_clause} WHERE id = ?",
            (*updates.values(), job_id),
        )
        self.conn.commit()

    def delete_job(self, job_id: int) -> None:
        self.conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        self.conn.commit()
        # Compact seq numbers after deletion
        self._compact_job_seqs()

    # ------------------------------------------------------------------
    # Sequential job numbering
    # ------------------------------------------------------------------
    def resolve_job_id(self, num: int) -> int | None:
        """Resolve a user-facing number to a database job id.

        Tries seq first, then falls back to id. Returns the database id
        or None if no matching job exists.
        """
        row = self.conn.execute(
            "SELECT id FROM jobs WHERE seq = ?", (num,)
        ).fetchone()
        if row:
            return row["id"]
        # Fallback: try matching by id directly
        row = self.conn.execute(
            "SELECT id FROM jobs WHERE id = ?", (num,)
        ).fetchone()
        return row["id"] if row else None

    def get_job_by_seq(self, seq: int) -> Job | None:
        """Look up a job by its user-facing sequence number."""
        row = self.conn.execute(
            "SELECT * FROM jobs WHERE seq = ?", (seq,)
        ).fetchone()
        return job_from_row(dict(row)) if row else None

    def _compact_job_seqs(self) -> None:
        """Renumber all job seq values sequentially (1..N) ordered by seq, id."""
        self.conn.execute(
            """UPDATE jobs SET seq = (
                SELECT new_seq FROM (
                    SELECT id, ROW_NUMBER() OVER (ORDER BY seq, id) AS new_seq FROM jobs
                ) AS ranked WHERE ranked.id = jobs.id
            )"""
        )
        self.conn.commit()

    # ==================================================================
    # Companies
    # ==================================================================
    def upsert_company(self, company: Company) -> int:
        """Insert or update a company by name."""
        existing = self.conn.execute(
            "SELECT id FROM companies WHERE name = ?", (company.name,)
        ).fetchone()
        if existing:
            self.conn.execute(
                """UPDATE companies SET industry=?, scale=?, financing=?, ai_summary=?,
                   researched_at=? WHERE name=?""",
                (company.industry, company.scale, company.financing,
                 company.ai_summary,
                 company.researched_at.isoformat() if company.researched_at else None,
                 company.name),
            )
            self.conn.commit()
            return existing["id"]
        cursor = self.conn.execute(
            """INSERT INTO companies (name, industry, scale, financing, ai_summary, researched_at)
               VALUES (?,?,?,?,?,?)""",
            (company.name, company.industry, company.scale, company.financing,
             company.ai_summary,
             company.researched_at.isoformat() if company.researched_at else None),
        )
        self.conn.commit()
        return cursor.lastrowid

    def get_company(self, name: str) -> Company | None:
        row = self.conn.execute(
            "SELECT * FROM companies WHERE name = ?", (name,)
        ).fetchone()
        return company_from_row(dict(row)) if row else None

    # ==================================================================
    # Job Analyses
    # ==================================================================
    def upsert_analysis(self, analysis: JobAnalysis) -> int:
        """Insert or update a job analysis (one per job)."""
        existing = self.conn.execute(
            "SELECT id FROM job_analyses WHERE job_id = ?", (analysis.job_id,)
        ).fetchone()
        if existing:
            self.conn.execute(
                """UPDATE job_analyses
                   SET match_score=?, pros=?, cons=?, keywords=?, fit_reason=?,
                       company_analysis=?, job_analysis=?, match_detail=?,
                       comparison=?, action_advice=?, summary=?,
                       raw_response=?, analyzed_at=?
                   WHERE job_id=?""",
                (analysis.match_score, analysis.pros, analysis.cons,
                 analysis.keywords, analysis.fit_reason,
                 analysis.company_analysis, analysis.job_analysis,
                 analysis.match_detail, analysis.comparison,
                 analysis.action_advice, analysis.summary,
                 analysis.raw_response, analysis.analyzed_at.isoformat(),
                 analysis.job_id),
            )
            self.conn.commit()
            return existing["id"]
        cursor = self.conn.execute(
            """INSERT INTO job_analyses (job_id, match_score, pros, cons, keywords,
               fit_reason, company_analysis, job_analysis, match_detail,
               comparison, action_advice, summary,
               raw_response, analyzed_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (analysis.job_id, analysis.match_score, analysis.pros, analysis.cons,
             analysis.keywords, analysis.fit_reason,
             analysis.company_analysis, analysis.job_analysis,
             analysis.match_detail, analysis.comparison,
             analysis.action_advice, analysis.summary,
             analysis.raw_response, analysis.analyzed_at.isoformat()),
        )
        self.conn.commit()
        return cursor.lastrowid

    def get_analysis(self, job_id: int) -> JobAnalysis | None:
        row = self.conn.execute(
            "SELECT * FROM job_analyses WHERE job_id = ?", (job_id,)
        ).fetchone()
        return analysis_from_row(dict(row)) if row else None

    def get_unanalyzed_job_ids(self) -> list[int]:
        """Return job IDs that don't yet have an analysis."""
        rows = self.conn.execute(
            """SELECT j.id FROM jobs j
               LEFT JOIN job_analyses ja ON j.id = ja.job_id
               WHERE ja.id IS NULL"""
        ).fetchall()
        return [r["id"] for r in rows]

    def get_all_job_ids(self) -> list[int]:
        """Return all job IDs in the database."""
        rows = self.conn.execute("SELECT id FROM jobs ORDER BY seq, id").fetchall()
        return [r["id"] for r in rows]

    def clear_all_analyses(self) -> int:
        """Delete all cached analyses. Returns count of deleted rows."""
        cursor = self.conn.execute("DELETE FROM job_analyses")
        self.conn.commit()
        return cursor.rowcount

    def get_analyzed_jobs(self) -> list[dict[str, Any]]:
        """Return all jobs that have an analysis, with analysis data joined."""
        rows = self.conn.execute(
            """SELECT j.*, a.status AS app_status, ja.match_score
               FROM jobs j
               JOIN job_analyses ja ON j.id = ja.job_id
               LEFT JOIN applications a ON j.id = a.job_id
               ORDER BY ja.match_score DESC"""
        ).fetchall()
        return [dict(r) for r in rows]

    # ==================================================================
    # Applications
    # ==================================================================
    def get_application(self, job_id: int) -> Application | None:
        row = self.conn.execute(
            "SELECT * FROM applications WHERE job_id = ?", (job_id,)
        ).fetchone()
        return application_from_row(dict(row)) if row else None

    def ensure_application(self, job_id: int) -> Application:
        """Get or create an application record for a job (race-safe).

        Uses INSERT OR IGNORE so concurrent callers can't violate the
        applications.job_id UNIQUE constraint (WAL allows concurrent writers).
        """
        app = self.get_application(job_id)
        if app is None:
            self.conn.execute(
                "INSERT OR IGNORE INTO applications (job_id, status) VALUES (?, ?)",
                (job_id, ApplicationStatus.NOT_APPLIED.value),
            )
            self.conn.commit()
            app = self.get_application(job_id)
        return app  # type: ignore[return-value]

    def update_application(
        self, job_id: int, status: str, notes: str = "", resume_version: str = "",
        source: str = "manual",
    ) -> Application:
        """Update application status. Records a log entry for the change.

        Args:
            source: "manual" (user action) or "auto" (programmatic change) —
                recorded in status_logs.source. Previously hardcoded to
                "manual", making the audit trail untrustworthy.
        """
        self.ensure_application(job_id)
        old = self.conn.execute(
            "SELECT status FROM applications WHERE job_id = ?", (job_id,)
        ).fetchone()
        old_status = old["status"] if old else ApplicationStatus.NOT_APPLIED.value

        now_iso = datetime.now(timezone.utc).isoformat()
        applied_at = now_iso if status == ApplicationStatus.APPLIED.value else None

        if applied_at:
            self.conn.execute(
                """UPDATE applications SET status=?, updated_at=?, applied_at=?,
                   notes=?, resume_version=? WHERE job_id=?""",
                (status, now_iso, applied_at, notes, resume_version, job_id),
            )
        else:
            self.conn.execute(
                """UPDATE applications SET status=?, updated_at=?,
                   notes=?, resume_version=? WHERE job_id=?""",
                (status, now_iso, notes, resume_version, job_id),
            )

        # Record the change if status actually changed
        if old_status != status:
            self._insert_status_log(job_id, old_status, status, source)

        self.conn.commit()
        return self.get_application(job_id)  # type: ignore[return-value]

    # ==================================================================
    # Status logs
    # ==================================================================
    def _insert_status_log(
        self, job_id: int, old_status: str, new_status: str, source: str
    ) -> None:
        self.conn.execute(
            """INSERT INTO status_logs (job_id, old_status, new_status, changed_at, source)
               VALUES (?, ?, ?, ?, ?)""",
            (job_id, old_status, new_status,
             datetime.now(timezone.utc).isoformat(), source),
        )

    def get_status_logs(
        self, job_id: int | None = None, days: int = 30, limit: int = 100
    ) -> list[StatusLog]:
        """Retrieve status change logs, optionally filtered."""
        query = "SELECT * FROM status_logs WHERE 1=1"
        params: list[Any] = []
        if job_id:
            query += " AND job_id = ?"
            params.append(job_id)
        if days > 0:
            # Stored timestamps are ISO ("2026-08-03T12:34:56+00:00") while
            # datetime('now') yields "2026-08-03 12:34:56". 'T' > ' ' in
            # string order, so a naive comparison pulls in the whole cutoff
            # day. Normalise 'T'→' ' so lexicographic == chronological.
            query += " AND replace(changed_at, 'T', ' ') >= datetime('now', ?)"
            params.append(f"-{days} days")
        query += " ORDER BY changed_at DESC LIMIT ?"
        params.append(limit)

        rows = self.conn.execute(query, params).fetchall()
        return [status_log_from_row(dict(r)) for r in rows]

    def get_stats(self) -> dict[str, int]:
        """Return aggregate application statistics."""
        total = self.count_jobs()
        status_counts = self.conn.execute(
            """SELECT status, COUNT(*) as cnt
               FROM applications
               GROUP BY status"""
        ).fetchall()
        stats = {"total_jobs": total}
        accounted = 0
        for row in status_counts:
            stats[row["status"]] = row["cnt"]
            accounted += row["cnt"]
        # Ensure all known statuses have a key
        for s in ApplicationStatus.choices():
            stats.setdefault(s, 0)
        # Jobs without an application record are implicitly "not_applied"
        stats["not_applied"] = stats.get("not_applied", 0) + (total - accounted)
        stats["unanalyzed"] = len(self.get_unanalyzed_job_ids())
        return stats

    def get_recent_logs_summary(
        self, days: int = 7, job_id: int | None = None
    ) -> list[dict[str, Any]]:
        """Return recent status log entries with job title for display.

        job_id filtering happens in SQL BEFORE the LIMIT — filtering in
        Python after LIMIT 50 silently dropped logs for jobs outside the
        most recent 50 entries.
        """
        query = """
            SELECT sl.*, j.title, j.company_name
            FROM status_logs sl
            JOIN jobs j ON sl.job_id = j.id
            WHERE replace(sl.changed_at, 'T', ' ') >= datetime('now', ?)
        """
        params: list[Any] = [f"-{days} days"]
        if job_id:
            query += " AND sl.job_id = ?"
            params.append(job_id)
        query += " ORDER BY sl.changed_at DESC LIMIT 50"
        rows = self.conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]
