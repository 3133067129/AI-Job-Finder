"""BOSS Zhipin API-mode scraper — uses httpx + cookies, no Playwright per page.

Key insight: the /wapi/zpgeek/search/joblist.json endpoint works with a
simple GET request if you have valid cookies.  The anti-bot challenges
(code-37, about:blank destruction, behavioral scoring) all happen at the
browser / service-worker layer.  By making API calls directly from Python
we bypass all of that.

Playwright is used ONLY for the initial login to obtain valid cookies.
Once cookies are cached, subsequent searches avoid the browser entirely.
"""

from __future__ import annotations

import json
import time
import random
import shutil
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

from src.config import get_config, get_profiles_dir
from src.scraper.behavior import BehavioralMimicry
from src.scraper.boss_zhipin import (
    BossZhipinScraper,
    _lookup_city_code,
    _make_init_script,
    _build_api_url,
    _auth_cookie_changed,
    CITY_CODES,
)
from src.scraper.cooldown import CooldownState
from src.scraper.proxy import make_proxy_config
from src.storage.models import Job


# ---------------------------------------------------------------------------
# Cookie file path helper
# ---------------------------------------------------------------------------
def _cookie_file_path() -> Path:
    return get_profiles_dir() / "boss_zhipin_api_cookies.json"


# ---------------------------------------------------------------------------
# API Scraper
# ---------------------------------------------------------------------------
class BossZhipinAPIScraper(BossZhipinScraper):
    """BOSS Zhipin via direct HTTP API calls (no per-page browser).

    Inherits all parsing utilities (_extract_job_list_from_json,
    _parse_api_item, _build_search_url, _lookup_city_code, etc.)
    from BossZhipinScraper and overrides only the search / network layer.
    """

    platform_name = "boss_zhipin_api"

    # ── Header variants rotated per page to break request-fingerprint
    #     consistency (mirrors _SEC_CH_UA_POOL in boss_zhipin.py). ────
    _HEADER_POOL: list[dict[str, str]] = [
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            "sec-ch-ua": (
                '"Chromium";v="124", "Google Chrome";v="124", '
                '"Not-A.Brand";v="99"'
            ),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        },
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36 Edg/124.0.0.0"
            ),
            "sec-ch-ua": (
                '"Microsoft Edge";v="124", "Chromium";v="124", '
                '"Not-A.Brand";v="99"'
            ),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        },
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            "sec-ch-ua": (
                '"Chromium";v="126", "Google Chrome";v="126", '
                '"Not-A.Brand";v="99"'
            ),
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        },
    ]

    def __init__(self) -> None:
        super().__init__()
        self._session: httpx.Client | None = None
        self._proxy_url: str | None = None
        self._current_proxy_cfg: dict | None = None
        # Separate profile dir from the web scraper: this class DELETES its
        # profile before every login (clean slate), which would otherwise
        # destroy the web mode's persisted logged-in state.
        self._profile_dir = get_profiles_dir() / "boss_zhipin_api"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def search(
        self,
        keyword: str,
        city: str = "",
        pages: int = 3,
        max_new: int = 5,
        existing_keys: set[tuple[str, str]] | None = None,
        crawl_all: bool = False,
    ) -> list[Job]:
        """Search via direct HTTP API calls.

        Flow:
          1. Ensure we have valid cookies (load cache or Playwright login).
          2. For each page, GET the joblist API and parse results.
          3. On code-37 (cookie expired), re-login and retry.

        When *crawl_all* is True, page / max_new limits are ignored —
        crawls until hasMore=false (hard safety cap: 50 pages / 1500 jobs).
        """
        if crawl_all:
            max_pages = 50  # hard safety cap
            max_new = 9999  # effectively unlimited
        else:
            max_pages = min(pages, self._scraper_cfg.max_pages)
        city_code = _lookup_city_code(city)
        self._current_keyword = keyword  # for Job.search_keyword
        results: list[Job] = []

        cooldown = CooldownState(
            base_sec=self._scraper_cfg.cooldown_base,
            cap_sec=self._scraper_cfg.cooldown_cap,
            max_failures=self._scraper_cfg.cooldown_max_retries,
        )

        if existing_keys is None:
            existing_keys = set()

        # ── Proxy for httpx (MUST be set BEFORE _ensure_cookies
        #     creates the httpx.Client — httpx only accepts proxy at
        #     client-init time) ──────────────────────────────────
        proxy_config = self._get_proxy_config()
        self._current_proxy_cfg = proxy_config
        self._proxy_url = None
        if proxy_config:
            self._proxy_url = self._build_proxy_url(proxy_config)
            print(f"  [API] Proxy: {proxy_config.get('server', '')}")

        # ── Ensure cookies (must happen AFTER proxy setup so
        #     _make_session() picks up self._proxy_url) ─────────
        if not self._ensure_cookies(keyword=keyword, city_code=city_code):
            print("  [API] ❌ Could not obtain valid cookies. Aborting.")
            self._close_session()
            return results

        # ── Iterate pages ──────────────────────────────────────
        for page_num in range(1, max_pages + 1):
            if len(results) >= max_new:
                break
            if page_num > 1:
                # --all crawls many pages in one burst — pace them
                # SLOWER or the burst itself triggers code-37.
                _dmin = self._scraper_cfg.delay_min
                _dmax = self._scraper_cfg.delay_max
                if crawl_all:
                    _dmin, _dmax = _dmin * 2.0, _dmax * 2.0
                BehavioralMimicry.inter_page_delay(
                    page_num,
                    delay_min=_dmin,
                    delay_max=_dmax,
                )

            url = self._build_search_url(keyword, city_code, page_num)
            api_url = _build_api_url(keyword, city_code, page_num)
            print(f"  [API] Page {page_num}: {api_url[:120]}...")

            page_data = self._call_api(api_url, url, page_num)

            # ── Adaptive cooldown on code-37 ────────────────────
            # code-37 is IP-level rate-limiting, NOT cookie expiry.
            # Short retries (8-20s) never beat a window that cools
            # over MINUTES — use exponential backoff instead.
            if page_data is None:
                # ① Proxy rotation first (if a pool is configured):
                #    a NEW IP exits the rate window immediately.
                if self._proxy_manager and self._proxy_manager.proxy_count > 1:
                    print(f"  [API] Page {page_num} code-37 — "
                          f"rotating proxy...")
                    self._proxy_manager.mark_failure()
                    next_cfg = self._get_proxy_config()
                    if next_cfg:
                        self._current_proxy_cfg = next_cfg
                        self._close_session()
                        self._proxy_url = self._build_proxy_url(next_cfg)
                        self._session = self._make_session()
                        self._load_cached_cookies()
                        print(f"  [API] Switched proxy → {next_cfg.get('server', '')}")
                        time.sleep(random.uniform(3, 6))
                        page_data = self._call_api(api_url, url, page_num)
                        if page_data and self._proxy_manager:
                            self._proxy_manager.mark_success()
                        else:
                            cooldown.reset()  # fresh IP — retry the backoff

                # ② Exponential cooldown retries (45s → … → cap)
                while page_data is None:
                    wait = cooldown.on_failure()
                    if cooldown.maxed_out:
                        break
                    print(f"  [API] Page {page_num} code-37 — "
                          f"冷却 {wait:.0f}s 后重试"
                          f"（第 {cooldown.failures}/"
                          f"{cooldown.max_failures} 次）...")
                    time.sleep(wait)
                    page_data = self._call_api(api_url, url, page_num)

                # ③ Last resort — fresh login (session cookies may
                #    have been invalidated server-side).
                if page_data is None:
                    print(f"  [API] Page {page_num} code-37 persists — "
                          f"re-login and retry...")
                    if self._login_and_cache_cookies(
                        keyword=keyword, city_code=city_code
                    ):
                        # Give the rate window a moment AFTER login too
                        # (login success ≠ window cooled).
                        time.sleep(random.uniform(10, 15))
                        page_data = self._call_api(api_url, url, page_num)
                        if page_data and self._proxy_manager:
                            self._proxy_manager.mark_success()

            if page_data is None:
                print(f"  [API] Page {page_num} failed after all "
                      f"retries, stopping.")
                print(f"  [API] 💡 code-37 is IP-level rate limiting. "
                      f"Suggestions:\n"
                      f"       • wait a few minutes and re-run\n"
                      f"       • raise scraper.delay_min/delay_max "
                      f"in config.yaml\n"
                      f"       • configure a residential proxy "
                      f"(config.yaml)")
                break

            # Page fetched successfully — reset the backoff streak
            cooldown.on_success()

            if not page_data:
                print(f"  [API] Page {page_num} has no results (hasMore=false), stopping.")
                break

            for item in page_data:
                job = self._parse_api_item(item)
                if job:
                    # In-memory dedup key mirrors the DB rule: URL-less jobs
                    # dedup by (title, company_name), not title alone
                    key = (job.platform_url, job.title) if job.platform_url else (job.title, job.company_name)
                    if key not in existing_keys:
                        results.append(job)
                        existing_keys.add(key)
                    if len(results) >= max_new:
                        break

            print(f"  [API] Page {page_num} done: {len(results)} new jobs "
                  f"(target {max_new}).")

        self._close_session()
        return results

    # ------------------------------------------------------------------
    # Cookie management
    # ------------------------------------------------------------------
    def _make_session(self) -> httpx.Client:
        """Create an httpx.Client with the stored proxy (if any).

        httpx requires proxy to be set at client-creation time, not
        per-request — hence this helper centralises client creation.
        """
        if self._proxy_url:
            return httpx.Client(proxy=self._proxy_url, timeout=30)
        return httpx.Client(timeout=30)

    def _close_session(self) -> None:
        """Close and drop the current httpx.Client (frees its connection pool).

        Old clients were never closed, leaking connection pools on every
        re-login / proxy rotation.
        """
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    @staticmethod
    def _build_proxy_url(proxy_config: dict) -> str | None:
        """Build an httpx proxy URL (with inline credentials) from a config."""
        server = proxy_config.get("server", "")
        if not server:
            return None
        user = proxy_config.get("username", "")
        pwd = proxy_config.get("password", "")
        auth = f"{user}:{pwd}@" if user else ""
        return server.replace("://", f"://{auth}")

    def _ensure_cookies(self, keyword: str = "", city_code: str = "") -> bool:
        """Load cached cookies if they're still valid, else login fresh.

        The cache was previously written but never read — every run forced
        a 60s manual QR scan, defeating the point of API mode. Cached
        cookies are validated with a real API call before being trusted
        (guest/anonymous tokens fail validation and trigger a fresh login).
        """
        self._close_session()
        self._session = self._make_session()

        if self._load_cached_cookies():
            test_url = _build_api_url(keyword or "test", city_code, 1)
            test_data = self._call_api(
                test_url, self._build_search_url(keyword, city_code, 1), 1
            )
            if test_data is not None:
                print("  [API] ✅ Using cached cookies (validated against API).")
                return True
            print("  [API] ⚠️ Cached cookies failed validation — fresh login.")
            self._close_session()
            self._session = self._make_session()

        print("  [API] Starting fresh browser login...")
        return self._login_and_cache_cookies(keyword=keyword, city_code=city_code)

    def _login_and_cache_cookies(
        self, keyword: str = "", city_code: str = ""
    ) -> bool:
        """Launch a fresh browser, navigate DIRECTLY to BOSS's login page,
        wait for QR-code scan, then extract cookies.

        Old strategy (start from a search URL, scroll / click a job card
        to trigger the login modal) no longer works — BOSS's current SPA
        does not pop a login modal for guest scrolling.  Navigating to
        /web/user/?ka=header-login surfaces the QR code reliably.
        """
        # URL of the official login page (shows QR + phone/password tabs)
        login_url = "https://www.zhipin.com/web/user/?ka=header-login"
        # Search URL we'd land on after login (used for API validation)
        search_url = self._build_search_url(keyword, city_code, 1)

        # ── Always start with a clean profile ───────────────────
        # (own profile dir, separate from the web scraper's — see __init__)
        if self._profile_dir.exists():
            shutil.rmtree(str(self._profile_dir), ignore_errors=True)

        try:
            with sync_playwright() as p:
                # Login MUST go through the same proxy as the API calls —
                # otherwise cookies are minted on the real IP and sent from
                # a proxy IP (IP mismatch = instant block).
                context = self._launch_browser(p, proxy=self._current_proxy_cfg)
                try:
                    page = context.new_page()
                    page.add_init_script(
                        _make_init_script(proactive_api=False)
                    )

                    # ── Navigate to the LOGIN URL directly ────
                    print(f"  [API] Navigating to login page: {login_url[:100]}")
                    try:
                        page.goto(login_url, wait_until="load",
                                  timeout=60_000)
                    except Exception as exc:
                        print(f"  [API] Goto interrupted: {exc}")
                        page = self._resolve_live_page(
                            context, page, login_url
                        )

                    self._random_delay(8.0, 12.0)
                    current = page.url
                    print(f"  [API] After SPA settle: {current[:120]}")

                    # ── Check if BOSS is asking for login ──────
                    on_login = self._is_on_login_page(page)

                    # ── If login UI visible, make sure the QR tab
                    #    is active (page may default to phone login) ─
                    if on_login:
                        self._try_qr_login_tab(page)

                    # ── If guest view, scroll to trigger login ─
                    #    (kept as fallback for UI variations)
                    if not on_login:
                        on_login = self._scroll_to_trigger_login(page)

                    # ── If still guest, click a job card ───────
                    if not on_login:
                        on_login = self._click_job_card_to_trigger_login(
                            page
                        )

                    # ── Wait for QR-code scan (60 s timeout) ──
                    if not on_login:
                        print(
                            "  [API] ⚠️  Could not trigger login modal. "
                            "Waiting on current page anyway..."
                        )

                    print(
                        "  [API] ⚠️  Please scan the QR code in the "
                        "browser window."
                    )
                    print("  [API] Waiting up to 60 seconds for login...")

                    # Snapshot cookies present before scan — record
                    # NAME → VALUE so login can be detected by VALUE
                    # change (BOSS rewrites wt2 etc. in place on login;
                    # the old name-only check missed this entirely).
                    try:
                        pre_cookies = context.cookies(
                            "https://www.zhipin.com"
                        )
                        initial_map = {
                            c["name"]: c["value"] for c in pre_cookies
                        }
                    except Exception:
                        initial_map = {}

                    deadline = time.time() + 60
                    logged_in = False
                    while time.time() < deadline:
                        # ── Detection A: URL-based ──────────
                        for p in context.pages:
                            try:
                                u = p.url
                                if ("/web/geek/" in u
                                        and "/web/user/" not in u
                                        and "/web/common/login" not in u):
                                    try:
                                        has_modal = p.query_selector(
                                            ".login-register-modal, "
                                            ".qr-code-login, "
                                            ".login-panel, "
                                            ".register-login"
                                        ) is not None
                                    except Exception:
                                        has_modal = True
                                    if not has_modal:
                                        page = p
                                        logged_in = True
                                        break
                            except Exception:
                                continue
                        if logged_in:
                            break

                        # ── Detection B: auth-cookie VALUE changed ──
                        # Works even when BOSS destroys the page after
                        # login (white screen) — context.cookies() is
                        # page-independent.
                        try:
                            cur = context.cookies(
                                "https://www.zhipin.com"
                            )
                            if _auth_cookie_changed(initial_map, cur):
                                print(
                                    "  [API] Auth cookie value changed "
                                    "— login complete."
                                )
                                logged_in = True
                                break
                        except Exception:
                            pass

                        time.sleep(2)

                    if not logged_in:
                        print("  [API] ⚠️  Login timed out (60s).")
                        return False

                    print("  [API] ✅ Login detected!")
                    self._random_delay(2.0, 3.0)

                    # ── Extract cookies ──────────────────────────
                    all_cookies: list[dict] = []
                    for pg in context.pages:
                        try:
                            all_cookies.extend(context.cookies(pg.url))
                        except Exception:
                            pass
                    if not all_cookies:
                        all_cookies = context.cookies(
                            "https://www.zhipin.com"
                        )

                    if not all_cookies:
                        print("  [API] ⚠️ No cookies extracted.")
                        return False

                    self._save_cookies_to_cache(all_cookies)
                    self._close_session()
                    self._session = self._make_session()
                    for c in all_cookies:
                        self._session.cookies.set(
                            name=c.get("name", ""),
                            value=c.get("value", ""),
                            domain=c.get("domain", ""),
                            path=c.get("path", "/"),
                        )

                    # ── Validate with a test API call ────────────
                    # Cooldown BEFORE the validation call: a fresh login
                    # often happens right after a code-37 window, and the
                    # window hasn't cooled yet — validating instantly just
                    # re-triggers code-37 and throws the new cookies away
                    # (observed: "login complete" → 179-byte code-37).
                    print("  [API] Cooling 8-12s before cookie validation...")
                    time.sleep(random.uniform(8, 12))
                    test_url = _build_api_url(
                        keyword or "test", city_code, 1
                    )
                    test_data = self._call_api(test_url, search_url, 1)
                    if test_data is not None:
                        print(
                            f"  [API] ✅ {len(all_cookies)} cookies "
                            f"extracted & validated."
                        )
                        return True

                    print(
                        "  [API] ⚠️ Cookies extracted but failed "
                        "API validation."
                    )
                    return False
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
        except Exception as exc:
            print(f"  [API] ⚠️ Login error: {exc}")
            return False

    # ------------------------------------------------------------------
    # Login-page detection & trigger helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _is_on_login_page(page) -> bool:
        """Return True if the current page shows a BOSS login UI."""
        try:
            u = page.url
        except Exception:
            return False
        if "/web/user/" in u or "/web/common/login" in u:
            return True
        try:
            return page.query_selector(
                ".login-register-modal, .qr-code-login, "
                ".login-panel, .register-login, "
                ".code-login-wrapper"
            ) is not None
        except Exception:
            return False

    @staticmethod
    def _scroll_to_trigger_login(page) -> bool:
        """Scroll down the jobs page to trigger BOSS's login prompt.

        BOSS直聘 often shows a login modal when unauthenticated users
        scroll past the first few job listings.  Returns True if a
        login UI appeared after scrolling.
        """
        print("  [API] Guest session — scrolling to trigger login...")
        for i in range(3):
            try:
                page.evaluate("window.scrollBy(0, 800)")
            except Exception:
                pass
            time.sleep(random.uniform(2.0, 3.0))
            try:
                has_login = page.query_selector(
                    ".login-register-modal, .qr-code-login, "
                    ".login-panel, .register-login"
                ) is not None
            except Exception:
                has_login = False
            if has_login:
                print(f"  [API] Login modal appeared after scroll #{i + 1}.")
                return True
        return False

    @staticmethod
    def _click_job_card_to_trigger_login(page) -> bool:
        """Click the first visible job card on the page.

        BOSS requires login to view job details or contact the
        recruiter — clicking a card should trigger the login modal.
        Returns True if a login UI appeared.
        """
        print("  [API] Scrolling didn't trigger login — "
              "clicking first job card...")
        selectors = [
            ".job-card-wrapper",
            ".job-card",
            "[class*='job-card']",
            ".search-job-result .job-list-box li",
            ".job-primary",
        ]
        for sel in selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=3_000):
                    el.click(timeout=5_000)
                    time.sleep(random.uniform(2.0, 3.0))
                    try:
                        has_login = page.query_selector(
                            ".login-register-modal, .qr-code-login, "
                            ".login-panel, .register-login"
                        ) is not None
                    except Exception:
                        has_login = False
                    if has_login:
                        print(f"  [API] Login modal appeared after "
                              f"clicking '{sel}'.")
                        return True
                    # Also check URL redirect
                    try:
                        u = page.url
                        if "/web/user/" in u or "/web/common/login" in u:
                            print(f"  [API] Redirected to login after "
                                  f"clicking '{sel}'.")
                            return True
                    except Exception:
                        pass
            except Exception:
                continue
        return False

    @staticmethod
    def _try_qr_login_tab(page) -> bool:
        """Ensure the QR-code tab is active on BOSS's login page.

        The login page may default to phone-number login; click the
        "扫码登录" tab if present so a QR code actually shows.  Returns
        True if a QR login UI is visible afterwards.
        """
        print("  [API] Ensuring QR-code login tab is active...")
        selectors = [
            "text=扫码登录",
            ".login-type li:has-text('扫码')",
            "[class*='qr-login']",
            ".code-login-wrapper",
        ]
        for sel in selectors:
            try:
                el = page.locator(sel).first
                if el.is_visible(timeout=2_000):
                    try:
                        el.click(timeout=3_000)
                    except Exception:
                        pass
                    time.sleep(random.uniform(1.0, 2.0))
                    # QR visible now?
                    if page.query_selector(
                        ".qr-code-login, .code-login-wrapper"
                    ) is not None:
                        print("  [API] QR-code tab active.")
                        return True
            except Exception:
                continue
        # Even if no tab was found, the page might already show a QR
        try:
            if page.query_selector(
                ".qr-code-login, .code-login-wrapper"
            ) is not None:
                return True
        except Exception:
            pass
        return False

    # ------------------------------------------------------------------
    # Cookie persistence
    # ------------------------------------------------------------------
    def _save_cookies_to_cache(self, cookies: list[dict]) -> None:
        """Write cookies to disk as JSON."""
        cookie_file = _cookie_file_path()
        cookie_file.parent.mkdir(parents=True, exist_ok=True)
        with open(cookie_file, "w", encoding="utf-8") as f:
            json.dump(cookies, f, ensure_ascii=False, indent=2)

    def _load_cached_cookies(self) -> bool:
        """Load cookies from disk into self._session.  Returns False if
        the cache is missing or all cookies are expired."""
        cookie_file = _cookie_file_path()
        if not cookie_file.exists():
            return False

        try:
            with open(cookie_file, "r", encoding="utf-8") as f:
                cookies = json.load(f)
        except Exception:
            return False

        if not cookies:
            return False

        # Check if any cookie is still valid
        now = time.time()
        valid = [c for c in cookies if c.get("expires", -1) == -1
                 or c.get("expires", 0) > now]
        if not valid:
            print("  [API] Cached cookies have expired.")
            return False

        self._load_cookies_into_session(cookies)
        return True

    def _load_cookies_into_session(self, cookies: list[dict]) -> None:
        """Populate the httpx session with Playwright-format cookies."""
        if self._session is None:
            self._session = self._make_session()
        for c in cookies:
            self._session.cookies.set(
                name=c.get("name", ""),
                value=c.get("value", ""),
                domain=c.get("domain", ""),
                path=c.get("path", "/"),
            )

    # ------------------------------------------------------------------
    # API call
    # ------------------------------------------------------------------
    def _call_api(
        self,
        api_url: str,
        referer_url: str,
        page_num: int = 1,
    ) -> list[dict] | None:
        """Make a GET request to the joblist API.

        Rotates User-Agent + sec-ch-ua headers per call (seeded by
        page_num) to break request-fingerprint consistency — a static
        header set across pages is a strong bot signal.

        Returns:
            list[dict] — job items extracted from the response
            []        — empty jobList (hasMore=false), no more results
            None      — code-37 or network error, needs retry
        """
        if self._session is None:
            return None

        # Pick a random header variant to avoid fingerprint matching
        chosen = random.choice(self._HEADER_POOL)

        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": referer_url,
            "User-Agent": chosen["User-Agent"],
            "X-Requested-With": "XMLHttpRequest",
            "sec-ch-ua": chosen["sec-ch-ua"],
            "sec-ch-ua-mobile": chosen["sec-ch-ua-mobile"],
            "sec-ch-ua-platform": chosen["sec-ch-ua-platform"],
        }

        try:
            resp = self._session.get(
                api_url,
                headers=headers,
            )
        except httpx.RequestError as exc:
            print(f"  [API] Request failed: {exc}")
            return None

        if resp.status_code != 200:
            print(f"  [API] HTTP {resp.status_code}: {resp.text[:200]}")
            return None

        try:
            data = resp.json()
        except json.JSONDecodeError:
            print(f"  [API] Invalid JSON: {resp.text[:200]}")
            return None

        body_len = len(resp.text)
        print(f"  [API] Response: {body_len} bytes")

        code = data.get("code")
        if code == 37 or code == "37":
            print(f"  [API] ⚠️ code-37 — cookies expired or blocked.")
            return None

        if body_len < 400 and not data.get("zpData", {}).get("jobList"):
            # hasMore=false means a genuinely empty result page — NOT a block.
            # Treating it as a block forced re-logins when a keyword simply
            # has no results.
            _has_more = data.get("zpData", {}).get("hasMore")
            if _has_more is False:
                print(f"  [API] Empty result page (hasMore=false).")
                return []
            print(f"  [API] ⚠️ Small response ({body_len}B) + empty jobList "
                  f"— potential block.")
            return None

        items = self._extract_job_list_from_json(data)
        if items:
            print(f"  [API] Extracted {len(items)} jobs.")
            return items
        if items is not None:
            has_more = data.get("zpData", {}).get("hasMore")
            print(f"  [API] Job list empty (hasMore={has_more}).")
            return []
        return None
