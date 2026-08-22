"""Behavioral mimicry engine — injects human-like interaction patterns.

BOSS直聘's warlockdata service worker scores sessions on behavioral
telemetry: mouse movements, scrolls, hover events, visibility changes,
and inter-action timing.  Zero events across multiple page loads is a
strong automation signal that triggers code-37 on page 2+.

This module provides:
  - Bezier-curve mouse movement (natural, non-linear)
  - Random scroll/hover/pause action sequences
  - Log-normal inter-action delays (human reaction times are log-normal)
  - Fatigued inter-page delays (longer pauses for later pages)
"""

from __future__ import annotations

import math
import random
import time

from playwright.sync_api import Page


class BehavioralMimicry:
    """Injects human-like behavior patterns into Playwright pages.

    All methods are static and designed to be called inline during
    the scraping flow.  Each method degrades gracefully — if the
    page has been destroyed by the SPA, exceptions are swallowed.
    """

    # ------------------------------------------------------------------
    # Mouse movement
    # ------------------------------------------------------------------
    @staticmethod
    def simulate_mouse_movement(
        page: Page,
        target_x: int | None = None,
        target_y: int | None = None,
    ) -> None:
        """Move the mouse along a random Bezier-curve path.

        Default target is a random point in the central 50% of the
        viewport (where job cards typically appear).
        """
        try:
            vw = page.evaluate("() => window.innerWidth")
            vh = page.evaluate("() => window.innerHeight")
        except Exception:
            return  # page destroyed, nothing to do

        if target_x is None:
            target_x = random.randint(vw // 4, vw * 3 // 4)
        if target_y is None:
            target_y = random.randint(vh // 4, vh * 3 // 4)

        start_x = random.randint(0, vw)
        start_y = random.randint(0, vh)

        steps = random.randint(4, 8)
        path = BehavioralMimicry._bezier_path(
            (start_x, start_y), (target_x, target_y), steps
        )

        for px, py in path:
            try:
                page.mouse.move(px, py)
            except Exception:
                return
            # Tiny jitter per step — real hands don't move at
            # perfectly uniform speed
            time.sleep(random.uniform(0.015, 0.06))

    @staticmethod
    def _bezier_path(
        start: tuple[int, int],
        end: tuple[int, int],
        steps: int = 6,
    ) -> list[tuple[int, int]]:
        """Generate a cubic Bezier path from *start* to *end*.

        Control points are randomly offset so the curve looks
        different on every call — even between identical start/end
        pairs.
        """
        sx, sy = start
        ex, ey = end
        dx = abs(ex - sx)
        dy = abs(ey - sy)
        jitter = max(dx, dy, 60)

        cp1 = (
            sx + random.randint(-jitter // 2, jitter // 2),
            sy + random.randint(-jitter // 3, jitter // 3),
        )
        cp2 = (
            ex + random.randint(-jitter // 2, jitter // 2),
            ey + random.randint(-jitter // 3, jitter // 3),
        )

        points: list[tuple[int, int]] = []
        for i in range(steps + 1):
            t = i / steps
            x = (
                (1 - t) ** 3 * sx
                + 3 * (1 - t) ** 2 * t * cp1[0]
                + 3 * (1 - t) * t**2 * cp2[0]
                + t**3 * ex
            )
            y = (
                (1 - t) ** 3 * sy
                + 3 * (1 - t) ** 2 * t * cp1[1]
                + 3 * (1 - t) * t**2 * cp2[1]
                + t**3 * ey
            )
            points.append((int(x), int(y)))
        return points

    # ------------------------------------------------------------------
    # Scroll / hover / pause sequences
    # ------------------------------------------------------------------
    @staticmethod
    def simulate_human_actions(page: Page, duration_sec: float = 2.5) -> None:
        """Perform a random sequence of scrolls, hovers, and reading pauses.

        Designed to be called AFTER the sync XHR completes and the
        SPA has loaded — this gives warlockdata something to observe
        so the session looks human.
        """
        actions: list[tuple[str, int | None, float]] = []

        # 1-2 scrolls with varying distances
        num_scrolls = random.randint(1, 2)
        for _ in range(num_scrolls):
            scroll_by = random.randint(200, 600)
            actions.append(("scroll", scroll_by, random.uniform(0.3, 0.7)))

        # ~50% chance of a hover
        if random.random() < 0.5:
            actions.append(("hover", None, random.uniform(0.2, 0.5)))

        # Shuffle so the pattern isn't always scroll-first
        random.shuffle(actions)

        # Execute, respecting the total time budget
        elapsed = 0.0
        for action_type, value, pause in actions:
            if elapsed + pause > duration_sec:
                break

            # Pre-action micro-pause (humans think before acting)
            time.sleep(random.uniform(0.05, 0.15))

            try:
                if action_type == "scroll":
                    page.evaluate(f"window.scrollBy(0, {value})")
                elif action_type == "hover":
                    try:
                        vw = page.evaluate("() => window.innerWidth")
                        vh = page.evaluate("() => window.innerHeight")
                    except Exception:
                        vw, vh = 1440, 900
                    hx = random.randint(vw // 4, vw * 3 // 4)
                    hy = random.randint(vh // 3, vh * 2 // 3)
                    page.mouse.move(hx, hy)
            except Exception:
                pass  # page may have been destroyed

            time.sleep(pause)
            elapsed += pause

        # Remaining budget = reading time (human scanning results)
        remaining = duration_sec - elapsed
        if remaining > 0.2:
            time.sleep(remaining)

    # ------------------------------------------------------------------
    # Timing helpers  (log-normal → human-like intervals)
    # ------------------------------------------------------------------
    @staticmethod
    def lognormal_delay(median: float = 3.0, sigma: float = 0.5) -> None:
        """Sleep for a log-normally distributed duration.

        Human reaction times and inter-action intervals follow a
        log-normal distribution, not uniform.  This makes the
        timing fingerprint much harder to model.

        Args:
            median: Median delay in seconds (peak of distribution).
            sigma: Spread parameter (0.3=tight, 0.7=wide).
        """
        delay = random.lognormvariate(math.log(max(median, 0.01)), sigma)
        delay = max(0.3, min(delay, 15.0))
        time.sleep(delay)

    @staticmethod
    def inter_page_delay(page_num: int, delay_min: float = 2.0, delay_max: float = 20.0) -> None:
        """Sleep before navigating to *page_num*.

        Later pages get longer delays (simulated fatigue) with
        higher variance.  This breaks the fixed-interval pattern
        that BOSS直聘's detection looks for.

        Args:
            delay_min/delay_max: Config-driven clamp bounds for the delay
                (scraper.delay_min / scraper.delay_max). Previously the
                config fields existed but were never consumed.
        """
        # Base median grows with page number: 2s → 6s across pages 2-5
        base = 2.0 + (page_num - 1) * 1.0
        # Variance also grows (more erratic behavior later in session)
        sigma = 0.35 + (page_num - 1) * 0.08
        delay = random.lognormvariate(math.log(base), sigma)
        delay = max(delay_min, min(delay, delay_max))
        time.sleep(delay)
