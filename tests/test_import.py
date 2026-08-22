"""Tests for CSV import functionality."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tempfile
import pytest

from src.scraper.import_csv import import_csv


class TestCsvImport:
    def test_basic_import(self):
        content = (
            "title,company_name,salary,location,experience,education,description,platform_url\n"
            "Software Engineer,Google,40k-60k,Beijing,3-5y,Bachelor,Great job,https://example.com/1\n"
            "Data Scientist,MS,35k-55k,Shanghai,1-3y,Master,ML work,https://example.com/2\n"
        )
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".csv", encoding="utf-8-sig", delete=False
        ) as f:
            f.write(content)
            tmp_path = Path(f.name)

        try:
            jobs = import_csv(tmp_path)
            assert len(jobs) == 2
            assert jobs[0].title == "Software Engineer"
            assert jobs[0].company_name == "Google"
            assert jobs[1].salary == "35k-55k"
            assert all(j.source == "csv_import" for j in jobs)
        finally:
            tmp_path.unlink()

    def test_skip_rows_missing_fields(self):
        content = (
            "title,company_name,salary\n"
            "Valid Job,Good Co,20k\n"
            ",,,\n"
            "Another,Another Co,30k\n"
        )
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".csv", encoding="utf-8-sig", delete=False
        ) as f:
            f.write(content)
            tmp_path = Path(f.name)

        try:
            jobs = import_csv(tmp_path)
            assert len(jobs) == 2
        finally:
            tmp_path.unlink()

    def test_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            import_csv("/nonexistent/path.csv")

    def test_gbk_encoded_csv(self):
        """Chinese Excel exports are usually GBK — must not crash."""
        content = (
            "title,company_name,salary\n"
            "外贸跟单员,苏州贸易公司,6k-8k\n"
            "数据分析师,上海科技公司,15k-25k\n"
        )
        with tempfile.NamedTemporaryFile(
            mode="wb", suffix=".csv", delete=False
        ) as f:
            f.write(content.encode("gbk"))
            tmp_path = Path(f.name)

        try:
            jobs = import_csv(tmp_path)
            assert len(jobs) == 2
            assert jobs[0].title == "外贸跟单员"
            assert jobs[1].company_name == "上海科技公司"
        finally:
            tmp_path.unlink()
