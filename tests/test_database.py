"""Tests for database operations and models."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from src.storage.database import Database
from src.storage.models import (
    Application,
    ApplicationStatus,
    Company,
    Job,
    JobAnalysis,
    application_from_row,
    company_from_row,
    job_from_row,
    analysis_from_row,
)

# Use an in-memory database for tests
TEST_DB_PATH = None  # Will use a temp file


@pytest.fixture
def db():
    """Create a fresh test database."""
    import tempfile
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp_path = Path(tmp.name)
    tmp.close()

    with Database(tmp_path) as database:
        database.init_schema()
        yield database

    # Cleanup
    try:
        tmp_path.unlink()
    except OSError:
        pass


class TestJobOperations:
    def test_insert_and_get_job(self, db):
        job = Job(
            title="Test Engineer",
            company_name="Test Corp",
            salary="20k-30k",
            location="Shanghai",
            platform_url="https://example.com/job/1",
            source="test",
        )
        jid = db.insert_job(job)
        assert jid > 0

        retrieved = db.get_job(jid)
        assert retrieved is not None
        assert retrieved.title == "Test Engineer"
        assert retrieved.company_name == "Test Corp"

    def test_duplicate_prevention(self, db):
        job = Job(title="Dup", company_name="Co", platform_url="http://x.com/1")
        jid1 = db.insert_job(job)
        # Contract (since the dedup fix): duplicates return None, not the id
        assert db.insert_job(job) is None
        # Same URL + same title = duplicate
        other = Job(title="Dup", company_name="OtherCo", platform_url="http://x.com/1")
        assert db.insert_job(other) is None
        # Different URL + same title = NOT a duplicate
        other2 = Job(title="Dup", company_name="OtherCo", platform_url="http://x.com/2")
        assert db.insert_job(other2) is not None
        # No URL: dedup key is (title, company_name) — same title, different
        # company must NOT be treated as duplicate
        url_less_1 = Job(title="无链接岗位", company_name="A公司")
        url_less_2 = Job(title="无链接岗位", company_name="B公司")
        assert db.insert_job(url_less_1) is not None
        assert db.insert_job(url_less_1) is None
        assert db.insert_job(url_less_2) is not None

    def test_list_jobs(self, db):
        for i in range(3):
            db.insert_job(Job(
                title=f"Job {i}", company_name=f"Co {i}",
                platform_url=f"http://x.com/{i}",
            ))
        rows = db.list_jobs(limit=10)
        assert len(rows) == 3

    def test_update_job(self, db):
        jid = db.insert_job(Job(title="Old Title", company_name="Co", platform_url="http://x.com"))
        db.update_job(jid, title="New Title", salary="50k")
        job = db.get_job(jid)
        assert job.title == "New Title"
        assert job.salary == "50k"


class TestCompanyOperations:
    def test_upsert_company(self, db):
        cid = db.upsert_company(Company(name="ACME", industry="Tech", scale="100-499"))
        assert cid > 0

        # Update
        cid2 = db.upsert_company(Company(name="ACME", industry="Finance", scale="500+"))
        assert cid == cid2

        company = db.get_company("ACME")
        assert company is not None
        assert company.industry == "Finance"

    def test_get_nonexistent_company(self, db):
        assert db.get_company("Nonexistent") is None


class TestApplicationOperations:
    def test_ensure_application(self, db):
        jid = db.insert_job(Job(title="J", company_name="C", platform_url="http://x.com"))
        app = db.ensure_application(jid)
        assert app.status == ApplicationStatus.NOT_APPLIED.value

    def test_update_application(self, db):
        jid = db.insert_job(Job(title="J", company_name="C", platform_url="http://x.com"))
        app = db.update_application(jid, ApplicationStatus.APPLIED.value)
        assert app.status == ApplicationStatus.APPLIED.value

    def test_status_log_created_on_change(self, db):
        jid = db.insert_job(Job(title="J", company_name="C", platform_url="http://x.com"))
        db.update_application(jid, ApplicationStatus.APPLIED.value)
        db.update_application(jid, ApplicationStatus.INTERVIEW.value)

        logs = db.get_status_logs(job_id=jid, days=1)
        assert len(logs) == 2
        assert logs[0].new_status == ApplicationStatus.INTERVIEW.value

    def test_status_log_source_threaded(self, db):
        """source must reach status_logs (previously hardcoded to 'manual')."""
        jid = db.insert_job(Job(title="J", company_name="C", platform_url="http://x.com"))
        db.update_application(jid, ApplicationStatus.APPLIED.value, source="auto")

        logs = db.get_status_logs(job_id=jid, days=1)
        assert len(logs) == 1
        assert logs[0].source == "auto"

    def test_log_days_filter_with_iso_timestamps(self, db):
        """ISO ('T'-separated) timestamps must satisfy the days filter
        correctly — the old comparison dragged in the whole cutoff day."""
        from datetime import datetime, timedelta, timezone

        jid = db.insert_job(Job(title="J", company_name="C", platform_url="http://x.com"))
        now = datetime.now(timezone.utc)
        db._insert_status_log(jid, "", "applied", "manual")
        db.conn.execute(
            "UPDATE status_logs SET changed_at = ? WHERE new_status = 'applied'",
            ((now - timedelta(days=3)).isoformat(),),
        )
        db._insert_status_log(jid, "applied", "interview", "manual")
        db.conn.execute(
            "UPDATE status_logs SET changed_at = ? WHERE new_status = 'interview'",
            ((now - timedelta(days=10)).isoformat(),),
        )
        db.conn.commit()

        recent = db.get_status_logs(job_id=jid, days=7)
        statuses = [l.new_status for l in recent]
        assert "applied" in statuses   # 3 days ago → included
        assert "interview" not in statuses  # 10 days ago → excluded


class TestAnalysisOperations:
    def test_upsert_analysis(self, db):
        jid = db.insert_job(Job(title="J", company_name="C", platform_url="http://x.com"))
        analysis = JobAnalysis(
            job_id=jid, match_score=85,
            pros="Good tech stack", cons="Far commute",
            keywords='["Python"]',
        )
        aid = db.upsert_analysis(analysis)
        assert aid > 0

        # Update
        analysis.match_score = 90
        aid2 = db.upsert_analysis(analysis)
        assert aid == aid2

        retrieved = db.get_analysis(jid)
        assert retrieved is not None
        assert retrieved.match_score == 90

    def test_unanalyzed_jobs(self, db):
        jid1 = db.insert_job(Job(title="J1", company_name="C", platform_url="http://x.com/1"))
        jid2 = db.insert_job(Job(title="J2", company_name="C", platform_url="http://x.com/2"))
        db.upsert_analysis(JobAnalysis(job_id=jid1, match_score=50))

        unanalyzed = db.get_unanalyzed_job_ids()
        assert unanalyzed == [jid2]


class TestStatsOperations:
    def test_stats(self, db):
        jid1 = db.insert_job(Job(title="J1", company_name="C", platform_url="http://x.com/1"))
        jid2 = db.insert_job(Job(title="J2", company_name="C", platform_url="http://x.com/2"))
        db.update_application(jid1, ApplicationStatus.APPLIED.value)

        stats = db.get_stats()
        assert stats["total_jobs"] == 2


class TestSeqIntegrity:
    def test_seq_unique_index_created(self, db):
        """init_schema must create the UNIQUE seq index (after dedup)."""
        indexes = db.conn.execute(
            "PRAGMA index_list(jobs)"
        ).fetchall()
        names = [i["name"] for i in indexes]
        assert "idx_jobs_seq_unique" in names

    def test_duplicate_seq_renumbered_on_init(self, tmp_path):
        """Legacy DBs with duplicate seq values must be repaired by
        init_schema instead of crashing on the UNIQUE index."""
        from src.storage.database import Database

        db_path = tmp_path / "legacy.db"
        with Database(db_path) as db:
            # Minimal legacy table with the ORIGINAL full column set
            # (SCHEMA_DDL creates indexes referencing these columns)
            db.conn.executescript(
                """CREATE TABLE jobs (
                     id INTEGER PRIMARY KEY AUTOINCREMENT,
                     seq INTEGER,
                     title TEXT NOT NULL,
                     company_name TEXT NOT NULL,
                     salary TEXT DEFAULT '',
                     location TEXT DEFAULT '',
                     experience TEXT DEFAULT '',
                     education TEXT DEFAULT '',
                     description TEXT DEFAULT '',
                     boss_name TEXT DEFAULT '',
                     platform_url TEXT DEFAULT '',
                     source TEXT DEFAULT 'manual',
                     fetched_at TEXT DEFAULT (datetime('now'))
                   )"""
            )
            db.conn.execute("INSERT INTO jobs (seq, title, company_name) VALUES (1, 'A', 'Co')")
            db.conn.execute("INSERT INTO jobs (seq, title, company_name) VALUES (1, 'B', 'Co')")
            db.conn.commit()

        with Database(db_path) as db:
            db.init_schema()  # must NOT raise
            seqs = [r[0] for r in db.conn.execute("SELECT seq FROM jobs ORDER BY id")]
            assert seqs == [1, 2]  # renumbered to be unique


class TestModels:
    def test_application_status_choices(self):
        choices = ApplicationStatus.choices()
        assert "not_applied" in choices
        assert "applied" in choices

    def test_valid_transitions(self):
        transitions = ApplicationStatus.valid_transitions()
        assert "applied" in transitions["not_applied"]
        assert "interview" in transitions["applied"]

    def test_job_from_row(self):
        row = {"id": 1, "title": "T", "company_name": "C", "salary": "10k",
               "location": "", "experience": "", "education": "",
               "description": "", "boss_name": "", "platform_url": "",
               "source": "test", "fetched_at": "2026-01-01T00:00:00"}
        job = job_from_row(row)
        assert job.id == 1
        assert job.title == "T"

    def test_company_from_row(self):
        row = {"id": 1, "name": "ACME", "industry": "Tech", "scale": "100",
               "financing": "B", "ai_summary": ""}
        company = company_from_row(row)
        assert company.name == "ACME"
