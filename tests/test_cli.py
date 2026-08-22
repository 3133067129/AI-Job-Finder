"""CLI smoke tests — every command runs and exits with a sane code.

These are the regression net for the crash-level bugs that had zero test
coverage before: the `edit` TypeError crash, silent exit-code-0 failures,
the --api config override, and the CWD-relative export path.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from click.testing import CliRunner

from src.cli import commands
from src.main import cli
from src.storage.database import Database
from src.storage.models import Job


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """Point DB + export dirs at a temp location, isolate the CLI."""
    db_path = tmp_path / "test.db"
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    monkeypatch.setattr("src.storage.database.get_db_path", lambda: db_path)
    monkeypatch.setattr("src.config.get_db_path", lambda: db_path)
    monkeypatch.setattr(commands, "PROJECT_ROOT", tmp_path)
    return db_path


def _insert_job(db_path: Path, title: str = "测试岗位", company: str = "测试公司") -> int:
    with Database(db_path) as db:
        db.init_schema()
        return db.insert_job(Job(title=title, company_name=company))


class TestSmoke:
    def test_list_empty_db_exits_1(self, isolated):
        result = CliRunner().invoke(cli, ["list"])
        assert result.exit_code == 1

    def test_list_with_job_exits_0(self, isolated):
        _insert_job(isolated)
        result = CliRunner().invoke(cli, ["list"])
        assert result.exit_code == 0
        assert "测试岗位" in result.output

    def test_analyze_nonexistent_job_exits_1(self, isolated):
        result = CliRunner().invoke(cli, ["analyze", "999"])
        assert result.exit_code == 1

    def test_stats_exits_0(self, isolated):
        result = CliRunner().invoke(cli, ["stats"])
        assert result.exit_code == 0

    def test_apply_nonexistent_job_exits_1(self, isolated):
        result = CliRunner().invoke(cli, ["apply", "999"])
        assert result.exit_code == 1

    def test_status_invalid_value_rejected(self, isolated):
        """Unknown status values must be rejected by click (exit 2),
        not silently accepted with exit 0."""
        result = CliRunner().invoke(cli, ["status", "1", "not_a_status"])
        assert result.exit_code == 2  # usage error

    def test_status_valid_transition(self, isolated):
        jid = _insert_job(isolated)
        result = CliRunner().invoke(cli, ["status", str(jid), "applied"])
        assert result.exit_code == 0
        assert "已投递" in result.output or "applied" in result.output

    def test_edit_does_not_crash(self, isolated):
        """Regression: render_job_detail crashed on match_score='-'."""
        jid = _insert_job(isolated)
        result = CliRunner().invoke(
            cli, ["edit", str(jid)],
            input="\n\n\n\n\n",  # skip all interactive fields
        )
        assert result.exit_code == 0
        assert "Traceback" not in result.output

    def test_delete_nonexistent_job_exits_1(self, isolated):
        result = CliRunner().invoke(cli, ["delete", "999", "--force"])
        assert result.exit_code == 1

    def test_delete_job_force(self, isolated):
        jid = _insert_job(isolated)
        result = CliRunner().invoke(cli, ["delete", str(jid), "--force"])
        assert result.exit_code == 0
        assert "已删除" in result.output

    def test_logs_empty_exits_1(self, isolated):
        result = CliRunner().invoke(cli, ["logs"])
        assert result.exit_code == 1

    def test_export_csv_writes_to_project_data(self, isolated):
        _insert_job(isolated, title="导出测试")
        result = CliRunner().invoke(cli, ["export", "--format", "csv"])
        assert result.exit_code == 0
        out_file = isolated.parent / "data" / "jobs_export.csv"
        assert out_file.exists()
        content = out_file.read_text(encoding="utf-8-sig")
        assert "title" in content
        assert "search_keyword" in content  # round-trip columns present
        assert "导出测试" in content

    def test_export_json(self, isolated):
        _insert_job(isolated)
        result = CliRunner().invoke(cli, ["export", "--format", "json"])
        assert result.exit_code == 0
        assert (isolated.parent / "data" / "jobs_export.json").exists()

    def test_import_missing_file_nonzero_exit(self, isolated):
        # click's Path(exists=True) validation rejects it (exit 2) —
        # the key assertion is that it does NOT exit 0
        result = CliRunner().invoke(cli, ["import", "/nonexistent.csv"])
        assert result.exit_code != 0

    def test_import_resume_missing_file_nonzero_exit(self, isolated):
        result = CliRunner().invoke(cli, ["import-resume", "/nonexistent.pdf"])
        assert result.exit_code != 0


class TestSearchApiOverride:
    """--api flag semantics: explicit choice wins, config is the default."""

    def test_config_api_mode_applied_when_flag_omitted(self, isolated, monkeypatch):
        class FakeCfg:
            class scraper:
                api_mode = "api"

        monkeypatch.setattr("src.config.get_config", lambda: FakeCfg())
        # main.py imports cmd_search at module load — patch main's binding
        captured = {}

        def fake_search(*args, **kwargs):
            captured["api_mode"] = kwargs.get("api_mode")
            return []

        monkeypatch.setattr("src.main.cmd_search", fake_search)
        result = CliRunner().invoke(cli, ["search", "python"])
        assert result.exit_code == 1  # empty result → failure (exit 1)
        assert captured["api_mode"] == "api"

    def test_explicit_api_web_wins_over_config(self, isolated, monkeypatch):
        class FakeCfg:
            class scraper:
                api_mode = "api"

        monkeypatch.setattr("src.config.get_config", lambda: FakeCfg())
        captured = {}

        def fake_search(*args, **kwargs):
            captured["api_mode"] = kwargs.get("api_mode")
            return []

        monkeypatch.setattr("src.main.cmd_search", fake_search)
        result = CliRunner().invoke(cli, ["search", "python", "--api", "web"])
        assert captured["api_mode"] == "web"
