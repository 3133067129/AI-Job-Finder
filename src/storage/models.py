"""Pydantic data models and SQLite schema definitions."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Status enum
# ---------------------------------------------------------------------------
class ApplicationStatus(str, Enum):
    """Possible application statuses."""

    NOT_APPLIED = "not_applied"
    APPLIED = "applied"
    INTERVIEW = "interview"
    OFFER = "offer"
    ACCEPTED = "accepted"
    REJECTED = "rejected"

    @classmethod
    def choices(cls) -> list[str]:
        return [s.value for s in cls]

    @classmethod
    def valid_transitions(cls) -> dict[str, list[str]]:
        """Allowed transitions from one status to another."""
        return {
            cls.NOT_APPLIED.value: [cls.APPLIED.value],
            cls.APPLIED.value: [cls.INTERVIEW.value, cls.REJECTED.value],
            cls.INTERVIEW.value: [cls.OFFER.value, cls.REJECTED.value],
            cls.OFFER.value: [cls.ACCEPTED.value, cls.REJECTED.value],
            cls.ACCEPTED.value: [],
            cls.REJECTED.value: [],
        }


# ---------------------------------------------------------------------------
# Data models (in-memory representation)
# ---------------------------------------------------------------------------
class Job(BaseModel):
    """A job listing."""

    id: int | None = None
    seq: int | None = None  # user-facing sequential number, auto-compacted
    title: str
    company_name: str
    salary: str = ""
    location: str = ""
    experience: str = ""
    education: str = ""
    description: str = ""
    boss_name: str = ""
    platform_url: str = ""
    source: str = "manual"
    search_keyword: str = ""  # search term used to find this job
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Company(BaseModel):
    """Company information."""

    id: int | None = None
    name: str
    industry: str = ""
    scale: str = ""
    financing: str = ""
    ai_summary: str = ""
    researched_at: datetime | None = None  # when ai_summary was last refreshed


class JobAnalysis(BaseModel):
    """AI-generated analysis of a job."""

    id: int | None = None
    job_id: int
    match_score: int = Field(default=0, ge=0, le=100)
    pros: str = ""
    cons: str = ""
    keywords: str = "[]"  # JSON array string
    fit_reason: str = ""
    # ---- 6-dimension deep analysis ----
    company_analysis: str = ""   # 公司分析
    job_analysis: str = ""       # 岗位分析
    match_detail: str = ""       # 匹配度详细分析
    comparison: str = ""         # 与其他岗位对比
    action_advice: str = ""      # 行动建议
    summary: str = ""            # 总结
    # ----
    raw_response: str = ""
    analyzed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Application(BaseModel):
    """Tracking record for a job application."""

    id: int | None = None
    job_id: int
    status: str = ApplicationStatus.NOT_APPLIED.value
    applied_at: datetime | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    resume_version: str = ""
    notes: str = ""


class StatusLog(BaseModel):
    """A single status-change log entry."""

    id: int | None = None
    job_id: int
    old_status: str = ""
    new_status: str = ""
    changed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source: str = "manual"  # "manual" | "auto"


# ---------------------------------------------------------------------------
# SQL schema (raw DDL strings)
# ---------------------------------------------------------------------------
SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    seq             INTEGER,
    title           TEXT    NOT NULL,
    company_name    TEXT    NOT NULL,
    salary          TEXT    DEFAULT '',
    location        TEXT    DEFAULT '',
    experience      TEXT    DEFAULT '',
    education       TEXT    DEFAULT '',
    description     TEXT    DEFAULT '',
    boss_name       TEXT    DEFAULT '',
    platform_url    TEXT    DEFAULT '',
    source          TEXT    DEFAULT 'manual',
    search_keyword  TEXT    DEFAULT '',
    fetched_at      TEXT    DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS companies (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    UNIQUE NOT NULL,
    industry        TEXT    DEFAULT '',
    scale           TEXT    DEFAULT '',
    financing       TEXT    DEFAULT '',
    ai_summary      TEXT    DEFAULT ''
);

CREATE TABLE IF NOT EXISTS job_analyses (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          INTEGER NOT NULL UNIQUE,
    match_score     INTEGER DEFAULT 0,
    pros            TEXT    DEFAULT '',
    cons            TEXT    DEFAULT '',
    keywords        TEXT    DEFAULT '[]',
    fit_reason      TEXT    DEFAULT '',
    raw_response    TEXT    DEFAULT '',
    analyzed_at     TEXT    DEFAULT (datetime('now')),
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS applications (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          INTEGER NOT NULL UNIQUE,
    status          TEXT    DEFAULT 'not_applied',
    applied_at      TEXT,
    updated_at      TEXT    DEFAULT (datetime('now')),
    resume_version  TEXT    DEFAULT '',
    notes           TEXT    DEFAULT '',
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS status_logs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id          INTEGER NOT NULL,
    old_status      TEXT    DEFAULT '',
    new_status      TEXT    DEFAULT '',
    changed_at      TEXT    DEFAULT (datetime('now')),
    source          TEXT    DEFAULT 'manual',
    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_jobs_company    ON jobs(company_name);
CREATE INDEX IF NOT EXISTS idx_jobs_source     ON jobs(source);
CREATE INDEX IF NOT EXISTS idx_jobs_fetched    ON jobs(fetched_at);
CREATE INDEX IF NOT EXISTS idx_jobs_url        ON jobs(platform_url);
CREATE INDEX IF NOT EXISTS idx_jobs_title      ON jobs(title);
CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_status_logs_job ON status_logs(job_id);
CREATE INDEX IF NOT EXISTS idx_status_logs_time ON status_logs(changed_at);
"""

# ---------------------------------------------------------------------------
# Migration helpers — safe column additions for schema evolution
# ---------------------------------------------------------------------------
SCHEMA_MIGRATIONS = [
    # 6-dimension analysis columns
    "ALTER TABLE job_analyses ADD COLUMN company_analysis TEXT DEFAULT ''",
    "ALTER TABLE job_analyses ADD COLUMN job_analysis TEXT DEFAULT ''",
    "ALTER TABLE job_analyses ADD COLUMN match_detail TEXT DEFAULT ''",
    "ALTER TABLE job_analyses ADD COLUMN comparison TEXT DEFAULT ''",
    "ALTER TABLE job_analyses ADD COLUMN action_advice TEXT DEFAULT ''",
    "ALTER TABLE job_analyses ADD COLUMN summary TEXT DEFAULT ''",
    # Sequential job numbering
    "ALTER TABLE jobs ADD COLUMN seq INTEGER",
    "CREATE INDEX IF NOT EXISTS idx_jobs_seq ON jobs(seq)",
    # Search keyword for grouping analysis exports
    "ALTER TABLE jobs ADD COLUMN search_keyword TEXT DEFAULT ''",
    # Company research freshness tracking (time-based cache)
    "ALTER TABLE companies ADD COLUMN researched_at TEXT",
]

# Populated once after seq column exists — sets seq for existing rows
POPULATE_SEQ_SQL = (
    "UPDATE jobs SET seq = ("
    "  SELECT new_seq FROM ("
    "    SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS new_seq FROM jobs"
    "  ) AS ranked WHERE ranked.id = jobs.id"
    ") WHERE seq IS NULL"
)


# ---------------------------------------------------------------------------
# Helper: model ↔ row dict conversion
# ---------------------------------------------------------------------------
def _row_to_model(model_cls: type[BaseModel], row: dict[str, Any]) -> BaseModel:
    """Convert a sqlite3.Row dict to a Pydantic model, handling timestamps.

    Covers plain ``datetime`` AND ``datetime | None`` fields (the old check
    `annotation == datetime` skipped optional fields entirely). Unparseable
    values become None instead of silently fabricating ``datetime.now()`` —
    fabricated timestamps corrupt time-based analysis and are undiagnosable.
    """
    from typing import get_args

    data = dict(row)
    for field_name, field_info in model_cls.model_fields.items():
        ann = field_info.annotation
        # PEP 604 unions (datetime | None) have get_origin == types.UnionType,
        # NOT typing.Union — get_args() alone is reliable for both forms.
        args = get_args(ann)
        is_dt = ann is datetime or (args and datetime in args)
        if not is_dt or field_name not in data:
            continue
        val = data[field_name]
        if isinstance(val, str) and val:
            try:
                data[field_name] = datetime.fromisoformat(val)
            except ValueError:
                print(
                    f"  [DB] ⚠️ 无效时间戳 {val!r}（{model_cls.__name__}.{field_name}），置为 None"
                )
                data[field_name] = None
        elif val is None:
            data[field_name] = None
    return model_cls(**data)


def job_from_row(row: dict[str, Any]) -> Job:
    return _row_to_model(Job, row)  # type: ignore[return-type]


def company_from_row(row: dict[str, Any]) -> Company:
    return _row_to_model(Company, row)  # type: ignore[return-type]


def analysis_from_row(row: dict[str, Any]) -> JobAnalysis:
    return _row_to_model(JobAnalysis, row)  # type: ignore[return-type]


def application_from_row(row: dict[str, Any]) -> Application:
    return _row_to_model(Application, row)  # type: ignore[return-type]


def status_log_from_row(row: dict[str, Any]) -> StatusLog:
    return _row_to_model(StatusLog, row)  # type: ignore[return-type]
