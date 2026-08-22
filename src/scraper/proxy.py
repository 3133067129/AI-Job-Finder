"""Proxy rotation manager — IP-level anti-blocking (P3).

BOSS直聘 applies IP-level rate limiting and blocking.  After
multiple scraping sessions from the same IP, all requests get
code-37 regardless of client-side anti-bot measures.

This module provides:
  - Proxy URL parsing (HTTP/HTTPS/SOCKS5)
  - Round-robin proxy rotation
  - Playwright-compatible proxy config generation
  - Per-proxy health tracking (consecutive failures → auto-skip)

Configuration via config.yaml:
  scraper:
    proxy: "http://user:pass@proxy1:8080"        # single proxy
    proxy_list:                                    # rotation pool
      - "http://user:pass@proxy1:8080"
      - "socks5://proxy2:1080"
"""

from __future__ import annotations

import random
import time
import urllib.parse
from dataclasses import dataclass, field


@dataclass
class ProxyState:
    """Track health of a single proxy endpoint."""

    url: str
    server: str
    username: str | None = None
    password: str | None = None
    consecutive_failures: int = 0
    last_used: float = 0.0
    last_failure: float = 0.0  # when the last failure happened
    total_uses: int = 0

    MAX_FAILURES = 3       # skip proxy after this many consecutive failures
    COOLDOWN_SEC = 120.0   # wait before re-enabling after MAX_FAILURES


class ProxyManager:
    """Round-robin proxy rotator with health tracking.

    Usage:
        mgr = ProxyManager(["http://a:8080", "socks5://b:1080"])
        proxy_config = mgr.next_proxy()   # {"server": "http://a:8080", ...}
        # ... use proxy ...
        mgr.mark_success()                # or mgr.mark_failure()
    """

    def __init__(self, proxy_urls: list[str]) -> None:
        if not proxy_urls:
            raise ValueError("proxy_urls must not be empty")
        self._proxies: list[ProxyState] = []
        for url in proxy_urls:
            parsed = self._parse_url(url)
            self._proxies.append(ProxyState(url=url, **parsed))
        self._cursor = random.randint(0, len(self._proxies) - 1)
        self._active_index: int | None = None  # currently handed-out proxy

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def next_proxy(self) -> dict[str, str] | None:
        """Return the next healthy proxy as a Playwright config dict.

        Returns None when ALL proxies are in cooldown.
        """
        healthy = self._healthy_indices()
        if not healthy:
            # All dead — revive the one whose cooldown elapsed first, but
            # ONLY if its cooldown has actually passed. Reviving instantly
            # ("oldest last_used") reused proxies that were just blocked.
            now = time.time()
            oldest = min(
                range(len(self._proxies)),
                key=lambda i: self._proxies[i].last_failure or self._proxies[i].last_used,
            )
            p_oldest = self._proxies[oldest]
            since_failure = now - (p_oldest.last_failure or p_oldest.last_used)
            if since_failure > p_oldest.COOLDOWN_SEC:
                p_oldest.consecutive_failures = 0
                self._active_index = oldest
            else:
                # All proxies still cooling down — nothing usable right now
                print(
                    f"  [Proxy] ⚠️ All {len(self._proxies)} proxies in cooldown "
                    f"(earliest ready in {max(0, p_oldest.COOLDOWN_SEC - since_failure):.0f}s)."
                )
                return None
        else:
            # Advance cursor to next healthy proxy
            self._cursor = (self._cursor + 1) % len(self._proxies)
            while self._cursor not in healthy:
                self._cursor = (self._cursor + 1) % len(self._proxies)
            self._active_index = self._cursor

        p = self._proxies[self._active_index]
        p.last_used = time.time()
        p.total_uses += 1
        return self._to_playwright_config(p)

    def mark_success(self) -> None:
        """Call after a successful request through the current proxy."""
        if self._active_index is not None:
            p = self._proxies[self._active_index]
            p.consecutive_failures = 0
            p.last_failure = 0.0

    def mark_failure(self) -> None:
        """Call after a failed/blocked request through the current proxy."""
        if self._active_index is not None:
            p = self._proxies[self._active_index]
            p.consecutive_failures += 1
            p.last_failure = time.time()

    @property
    def proxy_count(self) -> int:
        return len(self._proxies)

    @property
    def healthy_count(self) -> int:
        return len(self._healthy_indices())

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------
    def _healthy_indices(self) -> list[int]:
        now = time.time()
        healthy: list[int] = []
        for i, p in enumerate(self._proxies):
            if p.consecutive_failures < p.MAX_FAILURES:
                healthy.append(i)
                continue
            # In cooldown — re-enable only after COOLDOWN_SEC has passed
            # since the LAST FAILURE (last_used is "when handed out", which
            # is the wrong reference — it let blocked proxies revive early).
            since_failure = now - (p.last_failure or p.last_used)
            if since_failure > p.COOLDOWN_SEC:
                p.consecutive_failures = 0  # re-enable
                healthy.append(i)
        return healthy

    @staticmethod
    def _parse_url(url: str) -> dict:
        """Parse a proxy URL into server / username / password components.

        Accepts:
          - http://host:port
          - http://user:pass@host:port
          - socks5://host:port
          - socks5://user:pass@host:port
        """
        # urllib.parse.urlparse doesn't handle socks5 well, but extracts
        # enough for our needs
        parsed = urllib.parse.urlparse(url)
        # Reconstruct scheme+host+port as Playwright expects it
        scheme = parsed.scheme or "http"
        host = parsed.hostname or ""
        port = parsed.port or ""
        server = f"{scheme}://{host}"
        if port:
            server += f":{port}"

        result: dict = {"server": server}
        # urlparse keeps percent-encoding — "%40" in a password would be
        # sent literally and authentication would fail. Decode it.
        if parsed.username:
            result["username"] = urllib.parse.unquote(parsed.username)
        if parsed.password:
            result["password"] = urllib.parse.unquote(parsed.password)
        return result

    @staticmethod
    def _to_playwright_config(state: ProxyState) -> dict[str, str]:
        cfg: dict[str, str] = {"server": state.server}
        if state.username:
            cfg["username"] = state.username
        if state.password:
            cfg["password"] = state.password
        return cfg


# ------------------------------------------------------------------
# Convenience: single-proxy config from a string
# ------------------------------------------------------------------
def make_proxy_config(proxy_url: str) -> dict[str, str] | None:
    """Parse a single proxy URL into a Playwright proxy dict.

    Returns None if *proxy_url* is empty.
    """
    if not proxy_url or not proxy_url.strip():
        return None
    parsed = ProxyManager._parse_url(proxy_url.strip())
    return ProxyManager._to_playwright_config(
        ProxyState(url=proxy_url, **parsed)
    )
