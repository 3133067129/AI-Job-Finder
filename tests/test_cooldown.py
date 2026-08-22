"""Tests for the CooldownState exponential-backoff state machine."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.scraper.cooldown import CooldownState


class TestWaitSequence:
    def test_default_sequence(self):
        """on_failure() waits: 45 → 90 → 180 → 360 → 600 (720 capped)."""
        cd = CooldownState()
        waits = [cd.on_failure() for _ in range(5)]
        assert waits == [45.0, 90.0, 180.0, 360.0, 600.0]

    def test_custom_base_and_cap(self):
        cd = CooldownState(base_sec=100.0, cap_sec=250.0)
        assert cd.on_failure() == 100.0
        assert cd.on_failure() == 200.0
        assert cd.on_failure() == 250.0  # 400 → capped
        assert cd.on_failure() == 250.0

    def test_failures_counted(self):
        cd = CooldownState()
        assert cd.failures == 0
        cd.on_failure()
        cd.on_failure()
        assert cd.failures == 2

    def test_maxed_out_at_limit(self):
        cd = CooldownState(max_failures=3)
        for _ in range(3):
            cd.on_failure()
        assert cd.maxed_out is True

    def test_not_maxed_out_below_limit(self):
        cd = CooldownState(max_failures=6)
        cd.on_failure()
        cd.on_failure()
        assert cd.maxed_out is False


class TestSuccessReset:
    def test_any_success_resets_backoff(self):
        """A success right after failures resets the wait to base —
        the cooldown wait already passed, so the window is gone."""
        cd = CooldownState()
        cd.on_failure()                       # 45
        cd.on_failure()                       # 90
        cd.on_success()
        assert cd.failures == 0
        assert cd.on_failure() == 45.0        # back to base, not 180

    def test_fail_retry_succeed_alternation_never_maxes_out(self):
        """Alternating fail-then-retry-succeeds (common under light
        risk-control) must NOT accumulate to maxed_out."""
        cd = CooldownState(max_failures=6)
        for _ in range(20):
            cd.on_failure()   # wait & retry...
            cd.on_success()   # ...succeeded
        assert cd.maxed_out is False

    def test_consecutive_failures_still_max_out(self):
        """Genuinely blocked pages still exhaust the backoff."""
        cd = CooldownState(max_failures=4)
        for _ in range(4):
            cd.on_failure()
        assert cd.maxed_out is True

    def test_reset_clears_all(self):
        cd = CooldownState()
        cd.on_failure()
        cd.on_failure()
        cd.reset()
        assert cd.failures == 0
        assert cd.on_failure() == 45.0
