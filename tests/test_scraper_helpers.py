"""Tests for scraper helper functions (anti-bot / login flow).

These cover the pure functions extracted from the BOSS直聘 scrapers —
no browser is launched in these tests.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure project root in path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.scraper.boss_zhipin import (
    _auth_cookie_changed,
    _build_api_url,
    _is_browser_closed_error,
    _is_page_destroyed_error,
    _lookup_city_code,
)
from src.scraper.api_scraper import BossZhipinAPIScraper


class TestAuthCookieChanged:
    """Login detection by cookie VALUE change (survives white screens)."""

    def test_no_change_is_not_login(self):
        initial = {"wt2": "aaa", "lastCity": "101220100"}
        current = [
            {"name": "wt2", "value": "aaa"},
            {"name": "lastCity", "value": "101220100"},
        ]
        assert _auth_cookie_changed(initial, current) is False

    def test_value_change_is_login(self):
        """Login rewrites wt2 in place (same name, new value) — the old
        name-only check missed this entirely."""
        initial = {"wt2": "guest-token-abc"}
        current = [{"name": "wt2", "value": "user-token-xyz-very-long-value"}]
        assert _auth_cookie_changed(initial, current) is True

    def test_new_cookie_is_login(self):
        initial = {}
        current = [{"name": "wt2", "value": "brand-new-session-token"}]
        assert _auth_cookie_changed(initial, current) is True

    def test_short_value_change_is_not_login(self):
        """e.g. lastCity flips on navigation — not an auth signal."""
        initial = {"lastCity": "101220100"}
        current = [{"name": "lastCity", "value": "101280100"}]
        assert _auth_cookie_changed(initial, current) is False


class TestBuildApiUrl:
    def test_params(self):
        url = _build_api_url("Python后端", "101220100", 2)
        assert url.startswith("https://www.zhipin.com/wapi/zpgeek/search/joblist.json?")
        assert "scene=1" in url
        assert "query=Python%E5%90%8E%E7%AB%AF" in url  # URL-encoded keyword
        assert "city=101220100" in url
        assert "page=2" in url
        assert "pageSize=30" in url

    def test_api_scraper_has_no_own_copy(self):
        """The API scraper must NOT define its own _build_api_url — a
        duplicated copy could drift from the shared module-level builder."""
        assert not hasattr(BossZhipinAPIScraper, "_build_api_url")


class TestLookupCityCode:
    def test_known_city(self):
        assert _lookup_city_code("北京") == "101010100"

    def test_unknown_city_warns_and_returns_empty(self, capsys):
        code = _lookup_city_code("火星市")
        assert code == ""
        assert "未收录" in capsys.readouterr().out


class TestBrowserClosedDetection:
    """Recognising BOSS anti-bot browser/page destruction so the search
    loop can auto-recover instead of crashing with a bare traceback."""

    def test_playwright_closed_messages(self):
        for msg in (
            "Target page, context or browser has been closed",
            "Target closed",
            "browser has been closed",
            "Execution context was destroyed, most likely because of a navigation",
            "The page has been closed",
        ):
            assert _is_browser_closed_error(RuntimeError(msg)), msg

    def test_unrelated_messages_are_not_browser_closed(self):
        for msg in (
            "Timeout 30000ms exceeded",
            "net::ERR_NAME_NOT_RESOLVED",
            "code-37 — cookies expired or blocked",
            "BOSS直聘登录超时（60 秒内未扫码），已中止搜索",
        ):
            assert _is_browser_closed_error(RuntimeError(msg)) is False, msg

    def test_page_destroyed_runtime_error(self):
        exc = RuntimeError(
            "浏览器被 BOSS 反爬检测到后强制关闭（页面销毁）。"
            "机房/云服务器 IP 极易被风控，请换家庭网络或配置住宅代理后重试。"
        )
        assert _is_page_destroyed_error(exc) is True

    def test_login_timeout_is_not_page_destroyed(self):
        exc = RuntimeError("BOSS直聘登录超时（60 秒内未扫码），已中止搜索")
        assert _is_page_destroyed_error(exc) is False
