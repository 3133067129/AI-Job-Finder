"""Tests for AI response parsing — failure handling and defensive parsing."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from src.analyzer.ai_client import _is_retryable, _parse_analysis


class TestParseAnalysis:
    def test_valid_json(self):
        analysis = _parse_analysis(1, '{"match_score": 65, "keywords": ["a"], "pros": "p", "cons": "c", "fit_reason": "f"}')
        assert analysis is not None
        assert analysis.match_score == 65
        assert analysis.job_id == 1

    def test_json_in_fence(self):
        raw = 'Some text\n```json\n{"match_score": 70, "pros": "x"}\n```\nmore'
        analysis = _parse_analysis(2, raw)
        assert analysis is not None
        assert analysis.match_score == 70

    def test_invalid_json_returns_none(self):
        """Failed parses must return None — NOT a fake analysis with
        match_score=0 that would be cached as a successful result."""
        assert _parse_analysis(3, "not json at all") is None
        assert _parse_analysis(3, '{"match_score": 65') is None
        assert _parse_analysis(3, "") is None

    @pytest.mark.parametrize("value,expected", [
        ("85分", 0),     # non-numeric → warning + 0 (not a crash)
        (65.5, 65),      # float → truncated
        (130, 100),      # out of range → clamped
        (-10, 0),        # negative → clamped
        (None, 0),       # literal null → 0
        ("", 0),         # empty string → 0
        (50, 50),        # normal
    ])
    def test_match_score_defensive(self, value, expected):
        import json
        body = json.dumps({"match_score": value, "pros": "p"})
        analysis = _parse_analysis(4, body)
        assert analysis is not None
        assert analysis.match_score == expected


class TestRetryable:
    def test_validation_error_not_retryable(self):
        """Real pydantic ValidationError must not be retried (deterministic)."""
        from pydantic import BaseModel, Field

        class M(BaseModel):
            x: int = Field(ge=0)

        try:
            M(x=-1)
            pytest.fail("expected ValidationError")
        except Exception as exc:
            assert _is_retryable(exc) is False

    def test_db_locked_not_retryable(self):
        import sqlite3
        assert _is_retryable(
            sqlite3.OperationalError("database is locked")
        ) is False

    def test_4xx_not_retryable_except_429(self):
        class FakeApiError(Exception):
            def __init__(self, status):
                super().__init__(f"err {status}")
                self.status_code = status

        assert _is_retryable(FakeApiError(400)) is False
        assert _is_retryable(FakeApiError(401)) is False
        assert _is_retryable(FakeApiError(429)) is True  # rate limit
        assert _is_retryable(FakeApiError(408)) is True  # timeout

    def test_5xx_and_plain_errors_retryable(self):
        class FakeApiError(Exception):
            def __init__(self, status):
                super().__init__(f"err {status}")
                self.status_code = status

        assert _is_retryable(FakeApiError(500)) is True
        assert _is_retryable(TimeoutError("hung")) is True
