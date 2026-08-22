"""智联招聘 (zhaopin.com) scraper — API mode using fe-api.zhaopin.com.

智联招聘 uses 阿里云盾 (acw_tc) for anti-bot protection, NOT the
warlockdata Service Worker approach of BOSS直聘.  The anti-bot check
is cookie-based: without a valid acw_tc token, API calls return empty
results (numTotal: 0).

Strategy (same as BOSS直聘 API mode):
  1. Launch Playwright browser → navigate to 智联招聘 search page
  2. Detect login modal → wait for QR-code scan (60s timeout)
  3. Extract cookies → close browser
  4. Call fe-api.zhaopin.com/c/i/sou with httpx + cookies
"""

from __future__ import annotations

import json
import random
import shutil
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright, Page, BrowserContext
from playwright_stealth import Stealth

from src.config import get_config, get_profiles_dir
from src.scraper.base import BaseScraper
from src.scraper.behavior import BehavioralMimicry
from src.scraper.proxy import ProxyManager, make_proxy_config
from src.storage.models import Job


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
ZHILIAN_BASE = "https://www.zhaopin.com"
ZHILIAN_API = "https://fe-api.zhaopin.com/c/i/sou"

_VIEWPORT_POOL: list[dict[str, int]] = [
    {"width": 1920, "height": 1080},
    {"width": 1536, "height": 864},
    {"width": 1440, "height": 900},
    {"width": 1366, "height": 768},
]

_SEC_CH_UA_POOL: list[dict[str, str]] = [
    {
        "sec-ch-ua": (
            '"Chromium";v="124", "Google Chrome";v="124", '
            '"Not-A.Brand";v="99"'
        ),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    },
    {
        "sec-ch-ua": (
            '"Microsoft Edge";v="124", "Chromium";v="124", '
            '"Not-A.Brand";v="99"'
        ),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    },
    {
        "sec-ch-ua": (
            '"Chromium";v="126", "Google Chrome";v="126", '
            '"Not-A.Brand";v="99"'
        ),
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    },
]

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


# ---------------------------------------------------------------------------
# City name → fe-api jl code mapping
# ---------------------------------------------------------------------------
# fe-api accepts numeric jl codes (北京=530, 上海=538, ...). Widely-used
# values; the project research doc also reports Chinese names work, so
# unmapped cities fall back to the Chinese name.
ZHILIAN_CITY_CODES: dict[str, str] = {
    "北京": "530", "上海": "538", "天津": "531", "重庆": "551",
    "广州": "763", "深圳": "765", "珠海": "764", "东莞": "766", "佛山": "767", "中山": "769",
    "杭州": "653", "宁波": "654", "温州": "655", "南京": "635", "苏州": "639",
    "无锡": "636", "常州": "637", "合肥": "664",
    "武汉": "736", "长沙": "749", "郑州": "719", "济南": "703", "青岛": "704",
    "厦门": "742", "福州": "741", "南昌": "715", "南宁": "758", "海口": "755",
    "成都": "801", "贵阳": "774", "昆明": "777", "西安": "854", "兰州": "872",
    "石家庄": "536", "太原": "566", "沈阳": "601", "大连": "600", "长春": "604",
    "哈尔滨": "605",
}


def _resolve_city_param(city: str) -> str:
    """Map a Chinese city name to a fe-api jl value.

    Known cities → numeric code; unknown cities → the Chinese name
    (documented as working by the research doc) with a warning.
    """
    if not city:
        return ""
    if city in ZHILIAN_CITY_CODES:
        return ZHILIAN_CITY_CODES[city]
    for name, code in ZHILIAN_CITY_CODES.items():
        if city in name or name in city:
            return code
    print(f"  [Zhilian] ⚠️ 城市「{city}」未收录，直接传中文名（若无效请补充映射）")
    return city


# ---------------------------------------------------------------------------
# Cookie persistence
# ---------------------------------------------------------------------------
def _cookie_file_path() -> Path:
    return get_profiles_dir() / "zhilian_api_cookies.json"


# ---------------------------------------------------------------------------
# Scraper
# ---------------------------------------------------------------------------
class ZhilianScraper(BaseScraper):
    """智联招聘 scraper — API mode via fe-api.zhaopin.com.

    Uses Playwright ONLY for the initial QR-code login to obtain cookies.
    Once cookies are cached, all subsequent API calls use httpx directly.
    """

    platform_name = "zhilian_api"

    def __init__(self) -> None:
        super().__init__()
        cfg = get_config()
        self._scraper_cfg = cfg.scraper
        self._profile_dir = get_profiles_dir() / "zhilian"
        # ── P3: Proxy support ────────────────────────────────────
        self._single_proxy: dict | None = None
        self._proxy_manager: ProxyManager | None = None
        if cfg.scraper.proxy_list:
            self._proxy_manager = ProxyManager(cfg.scraper.proxy_list)
            print(f"  [Zhilian] {len(cfg.scraper.proxy_list)} proxies "
                  f"(rotation enabled)")
        elif cfg.scraper.proxy:
            self._single_proxy = make_proxy_config(cfg.scraper.proxy)
            if self._single_proxy:
                print(f"  [Zhilian] Proxy: {self._single_proxy['server']}")
        self._session: httpx.Client | None = None
        self._proxy_url: str | None = None
        self._current_proxy_cfg: dict | None = None
        self._current_keyword: str = ""

    # ------------------------------------------------------------------
    # Public API — BaseScraper implementation
    # ------------------------------------------------------------------
    def search(
        self,
        keyword: str,
        city: str = "",
        pages: int = 3,
        max_new: int = 5,
        existing_keys: set[tuple[str, str]] | None = None,
        crawl_all: bool = False,
        **kwargs,
    ) -> list[Job]:
        """Search 智联招聘 via fe-api JSON endpoint.

        Flow:
          1. Ensure we have valid cookies (load cache or Playwright login).
          2. For each page, GET fe-api.zhaopin.com/c/i/sou and parse results.
          3. On empty results (cookie expired), re-login and retry.

        When *crawl_all* is True, page / max_new limits are ignored.
        """
        if crawl_all:
            max_pages = 50  # hard safety cap
            max_new = 9999
        else:
            max_pages = min(pages, self._scraper_cfg.max_pages)

        self._current_keyword = keyword
        results: list[Job] = []

        if existing_keys is None:
            existing_keys = set()

        # ── Proxy for httpx ──────────────────────────────────────
        proxy_config = self._get_proxy_config()
        self._current_proxy_cfg = proxy_config
        self._proxy_url = None
        if proxy_config:
            server = proxy_config.get("server", "")
            user = proxy_config.get("username", "")
            pwd = proxy_config.get("password", "")
            auth = f"{user}:{pwd}@" if user else ""
            self._proxy_url = server.replace("://", f"://{auth}")
            print(f"  [Zhilian] Proxy: {server}")

        # ── Ensure cookies ───────────────────────────────────────
        if not self._ensure_cookies(keyword=keyword, city=city):
            print("  [Zhilian] ❌ Could not obtain valid cookies. Aborting.")
            self._close_session()
            return results

        # ── Iterate pages ────────────────────────────────────────
        for page_num in range(1, max_pages + 1):
            if len(results) >= max_new:
                break
            if page_num > 1:
                BehavioralMimicry.inter_page_delay(
                    page_num,
                    delay_min=self._scraper_cfg.delay_min,
                    delay_max=self._scraper_cfg.delay_max,
                )

            api_url = self._build_api_url(keyword, city, page_num)
            print(f"  [Zhilian] Page {page_num}: {api_url[:120]}...")

            page_data = self._call_api(api_url, page_num)

            # ── Retry on empty results (possible cookie/block) ──
            if page_data is None:
                print(f"  [Zhilian] Page {page_num} empty — "
                      f"retrying after delay...")
                time.sleep(random.uniform(5, 10))
                page_data = self._call_api(api_url, page_num)

            if page_data is None:
                # Rotate proxy first (if a pool is configured), then re-login
                if self._proxy_manager and self._proxy_manager.proxy_count > 1:
                    print(f"  [Zhilian] Retry failed — rotating proxy...")
                    self._proxy_manager.mark_failure()
                    next_cfg = self._get_proxy_config()
                    if next_cfg:
                        self._current_proxy_cfg = next_cfg
                        self._close_session()
                        user = next_cfg.get("username", "")
                        pwd = next_cfg.get("password", "")
                        auth = f"{user}:{pwd}@" if user else ""
                        self._proxy_url = next_cfg.get("server", "").replace("://", f"://{auth}")
                        self._session = self._make_session()
                        self._load_cached_cookies()
                        print(f"  [Zhilian] Switched proxy → {next_cfg.get('server', '')}")
                print(f"  [Zhilian] Page {page_num} — re-login...")
                if self._login_and_cache_cookies(keyword=keyword, city=city):
                    time.sleep(random.uniform(3, 6))
                    page_data = self._call_api(api_url, page_num)
                    if page_data and self._proxy_manager:
                        self._proxy_manager.mark_success()

            if page_data is None:
                print(f"  [Zhilian] Page {page_num} failed after "
                      f"retries, stopping.")
                break

            if not page_data:
                print(f"  [Zhilian] Page {page_num} has no results, "
                      f"stopping.")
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

            print(f"  [Zhilian] Page {page_num} done: {len(results)} "
                  f"new jobs (target {max_new}).")

        self._close_session()
        return results

    def get_job_detail(self, url: str) -> Job | None:
        """Fetch full detail for a single job listing.

        智联招聘's fe-api returns full job info in the search results,
        so this may not be needed unless the description is truncated.
        """
        # TODO: implement detail page scraping if needed
        return None

    # ------------------------------------------------------------------
    # Cookie management
    # ------------------------------------------------------------------
    def _make_session(self) -> httpx.Client:
        """Create an httpx.Client with proxy if configured."""
        if self._proxy_url:
            return httpx.Client(proxy=self._proxy_url, timeout=30)
        return httpx.Client(timeout=30)

    def _close_session(self) -> None:
        """Close and drop the current httpx.Client (frees its connection pool)."""
        if self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None

    def _ensure_cookies(self, keyword: str = "", city: str = "") -> bool:
        """Load cached cookies if still valid, else perform a fresh login.

        The cookie cache used to be written but never read — every run
        forced a 60s manual QR scan. Cached cookies are validated with a
        real API call; stale/invalid ones trigger a fresh login.

        NOTE: 智联's Aliyun-Shield anti-bot returns code=200 with EMPTY
        results for unauthenticated calls (never an error code).  The
        validation MUST therefore require non-empty results — an empty
        body means the cookies are dead, not that the keyword has no
        hits.  The probe uses a broad keyword (python, nationwide) so a
        cold word + small city can't false-positive the validation.
        """
        self._close_session()
        self._session = self._make_session()

        if self._load_cached_cookies():
            # Broad probe: "python" in 北京 (jl=530, a verified code).
            # MUST include a city — fe-api returns numTotal=0 for an
            # empty jl even when logged in.  If this returns results,
            # the cookies are alive.
            test_url = self._build_api_url("python", "北京", 1)
            test_data = self._call_api(test_url, 1)
            if test_data:
                print("  [Zhilian] ✅ Using cached cookies (validated against API).")
                return True
            print("  [Zhilian] ⚠️ Cached cookies failed validation "
                  "(empty results = not logged in) — fresh login.")
            self._close_session()
            self._session = self._make_session()

        print("  [Zhilian] Starting fresh browser login...")
        return self._login_and_cache_cookies(keyword=keyword, city=city)

    def _login_and_cache_cookies(
        self, keyword: str = "", city: str = ""
    ) -> bool:
        """Launch browser → navigate to search page → wait for QR scan
        → extract cookies → validate with API call.

        智联招聘 shows a login modal (not a separate login page) when
        an unauthenticated user tries to browse search results.
        """
        search_url = self._build_search_url(keyword, city, 1)
        if not keyword:
            search_url = f"{ZHILIAN_BASE}/sou/"

        # ── Clean profile ────────────────────────────────────────
        if self._profile_dir.exists():
            shutil.rmtree(str(self._profile_dir), ignore_errors=True)

        try:
            with sync_playwright() as p:
                # Login MUST go through the same proxy as the API calls —
                # cookies minted on the real IP but sent from a proxy IP
                # mismatch instantly (IP-based block).
                context = self._launch_browser(p, proxy=self._current_proxy_cfg)
                try:
                    page = context.new_page()

                    # ── Navigate to search URL ──────────────────
                    print(f"  [Zhilian] Navigating to: {search_url[:100]}")
                    try:
                        page.goto(search_url, wait_until="load",
                                  timeout=60_000)
                    except Exception as exc:
                        print(f"  [Zhilian] Goto interrupted: {exc}")
                        # Try to find any live page
                        for pg in context.pages:
                            try:
                                if pg.url and pg.url != "about:blank":
                                    page = pg
                                    break
                            except Exception:
                                pass

                    self._random_delay(3.0, 5.0)
                    current = page.url
                    print(f"  [Zhilian] After page load: {current[:120]}")

                    # ── Check if login is needed ─────────────────
                    on_login = self._is_on_login_page(page)

                    # ── Try scrolling to trigger login ───────────
                    if not on_login:
                        print("  [Zhilian] Scrolling to trigger login...")
                        for i in range(3):
                            try:
                                page.evaluate(
                                    "window.scrollBy(0, 800)")
                            except Exception:
                                pass
                            time.sleep(random.uniform(1.5, 2.5))
                            if self._is_on_login_page(page):
                                on_login = True
                                print(f"  [Zhilian] Login appeared "
                                      f"after scroll #{i + 1}.")
                                break

                    # ── Try clicking a job card ─────────────────
                    if not on_login:
                        print("  [Zhilian] Clicking first job "
                              "card to trigger login...")
                        # 智联招聘 job card selectors
                        selectors = [
                            ".joblist-box__item",
                            ".job-list-box .job-item",
                            "[class*='joblist'] a",
                            ".search-result-box a[href*='jobdetail']",
                        ]
                        for sel in selectors:
                            try:
                                el = page.locator(sel).first
                                if el.is_visible(timeout=3_000):
                                    el.click(timeout=5_000)
                                    time.sleep(2.0)
                                    if self._is_on_login_page(page):
                                        on_login = True
                                        break
                            except Exception:
                                continue

                    # ── Wait for QR-code scan ────────────────────
                    if not on_login:
                        print("  [Zhilian] ⚠️  Could not confirm "
                              "login modal. Waiting anyway...")

                    print("  [Zhilian] ⚠️  Please scan QR code "
                          "in the browser window.")
                    print("  [Zhilian] Waiting up to 60 seconds "
                          "for login...")

                    # Snapshot pre-login cookies
                    try:
                        pre_cookies = context.cookies(
                            "https://www.zhaopin.com"
                        )
                        initial_names = {c["name"] for c in pre_cookies}
                    except Exception:
                        initial_names = set()

                    deadline = time.time() + 60
                    logged_in = False
                    while time.time() < deadline:
                        # Detection A: URL-based (login modal gone)
                        for pg in context.pages:
                            try:
                                u = pg.url
                                if ("zhaopin.com" in u
                                        and "passport" not in u
                                        and "login" not in u.lower()):
                                    has_modal = pg.query_selector(
                                        ".login-modal, "
                                        ".login-popup, "
                                        ".login-register, "
                                        ".passport-login"
                                    ) is not None
                                    if not has_modal:
                                        page = pg
                                        logged_in = True
                                        break
                            except Exception:
                                continue
                        if logged_in:
                            break

                        # Detection B: new auth cookies
                        try:
                            cur = context.cookies(
                                "https://www.zhaopin.com"
                            )
                            new_auth = [
                                c for c in cur
                                if c["name"] not in initial_names
                                and len(c.get("value", "")) > 10
                            ]
                            if new_auth:
                                names = [c["name"] for c in new_auth]
                                print(f"  [Zhilian] New auth cookie(s): "
                                      f"{names} — login complete.")
                                logged_in = True
                                break
                        except Exception:
                            pass

                        time.sleep(2)

                    if not logged_in:
                        print("  [Zhilian] ⚠️  Login timed out (60s).")
                        return False

                    print("  [Zhilian] ✅ Login detected!")
                    self._random_delay(2.0, 3.0)

                    # ── Return to www.zhaopin.com to mint acw_tc ──
                    # Login happens on passport.zhaopin.com; acw_tc
                    # (阿里云盾 anti-bot cookie) is only generated when
                    # a www.zhaopin.com page loads.  Extracting cookies
                    # straight after login misses it → fe-api keeps
                    # returning empty results despite valid at/rt
                    # (observed: numFound=999999 but results=[]).
                    try:
                        print("  [Zhilian] Returning to search page "
                              "to mint acw_tc...")
                        page.goto(search_url, wait_until="load",
                                  timeout=60_000)
                        # Poll until acw_tc appears — the 云盾 JS may
                        # take a few seconds to run after page load.
                        for _ in range(10):
                            try:
                                if any(
                                    c["name"] == "acw_tc"
                                    for c in context.cookies()
                                ):
                                    print("  [Zhilian] acw_tc minted ✓")
                                    break
                            except Exception:
                                pass
                            time.sleep(1.0)
                        self._random_delay(2.0, 3.0)
                    except Exception as exc:
                        print(f"  [Zhilian] ⚠️ Return navigation "
                              f"failed: {exc}")

                    # ── Extract cookies from ALL domains ─────────
                    # context.cookies() with no args returns every
                    # cookie in the context (incl. www.zhaopin.com
                    # ones a passport-domain page wouldn't match).
                    try:
                        all_cookies = context.cookies()
                    except Exception:
                        all_cookies = []
                    if not all_cookies:
                        all_cookies = context.cookies(
                            "https://www.zhaopin.com"
                        )

                    if not all_cookies:
                        print("  [Zhilian] ⚠️ No cookies extracted.")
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

                    # ── Validate cookies with API call ───────────
                    # Broad probe: "python" + 北京 (jl=530) — fe-api
                    # returns numTotal=0 for an EMPTY jl even when
                    # logged in, so a city code is mandatory here.
                    # Cooldown first: fresh login right after a code-37
                    # window can re-trigger the block on an instant
                    # validation call.
                    print("  [Zhilian] Cooling 8-12s before cookie "
                          "validation...")
                    time.sleep(random.uniform(8, 12))
                    test_url = self._build_api_url(
                        "python", "北京", 1
                    )
                    test_data = self._call_api(test_url, 1)
                    if test_data:
                        print(f"  [Zhilian] ✅ {len(all_cookies)} "
                              f"cookies extracted & validated "
                              f"({len(test_data)} results).")
                        return True

                    print("  [Zhilian] ⚠️ Cookies extracted but "
                          "API validation returned empty.")
                    return False
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
        except Exception as exc:
            print(f"  [Zhilian] ⚠️ Login error: {exc}")
            return False

    # ------------------------------------------------------------------
    # Login page detection
    # ------------------------------------------------------------------
    @staticmethod
    def _is_on_login_page(page) -> bool:
        """Return True if the current page shows a 智联招聘 login UI."""
        try:
            u = page.url
        except Exception:
            return False
        if "passport.zhaopin.com" in u or "/login" in u.lower():
            return True
        try:
            return page.query_selector(
                ".login-modal, .login-popup, .login-register, "
                ".passport-login, .login-box, "
                "[class*='login-modal'], [class*='login-popup']"
            ) is not None
        except Exception:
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
        """Load cookies from disk into self._session.

        Returns False if the cache is missing or all cookies are expired
        (by expiry timestamp — server-side staleness is caught later by
        the API validation call).
        """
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

        now = time.time()
        valid = [c for c in cookies if c.get("expires", -1) == -1
                 or c.get("expires", 0) > now]
        if not valid:
            print("  [Zhilian] Cached cookies have expired.")
            return False

        if self._session is None:
            self._session = self._make_session()
        for c in valid:
            self._session.cookies.set(
                name=c.get("name", ""),
                value=c.get("value", ""),
                domain=c.get("domain", ""),
                path=c.get("path", "/"),
            )
        return True

    # ------------------------------------------------------------------
    # URL builders
    # ------------------------------------------------------------------
    @staticmethod
    def _build_search_url(keyword: str, city: str, page: int) -> str:
        """Build the browser search URL for 智联招聘.

        The SSR search page URL format:
          https://www.zhaopin.com/sou/?jl={city}&kw={keyword}&p={page}

        We use query parameters (not the encoded path format) for
        the browser navigation — the SPA may redirect to the new
        URL format automatically.
        """
        from urllib.parse import quote

        params = f"jl={quote(_resolve_city_param(city))}&kw={quote(keyword)}"
        if page > 1:
            params += f"&p={page}"
        return f"{ZHILIAN_BASE}/sou/?{params}"

    @staticmethod
    def _build_api_url(keyword: str, city: str, page_num: int) -> str:
        """Build the fe-api.zhaopin.com search URL.

        jl is resolved to a numeric city code where known (北京=530, ...);
        unmapped cities fall back to the Chinese name.
        """
        from urllib.parse import quote

        return (
            f"{ZHILIAN_API}"
            f"?jl={quote(_resolve_city_param(city))}"
            f"&kw={quote(keyword)}"
            f"&p={page_num}"
        )

    # ------------------------------------------------------------------
    # API call
    # ------------------------------------------------------------------
    def _call_api(
        self, api_url: str, page_num: int = 1
    ) -> list[dict] | None:
        """Make a GET request to the fe-api 智联招聘 endpoint.

        Returns:
            list[dict] — job items from data.results
            []        — empty results (isEndPage=true, no more results)
            None      — error / empty response / needs retry
        """
        if self._session is None:
            return None

        chosen = random.choice(_HEADER_POOL)

        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": f"{ZHILIAN_BASE}/sou/",
            "User-Agent": chosen["User-Agent"],
            "X-Requested-With": "XMLHttpRequest",
            "sec-ch-ua": chosen["sec-ch-ua"],
            "sec-ch-ua-mobile": chosen["sec-ch-ua-mobile"],
            "sec-ch-ua-platform": chosen["sec-ch-ua-platform"],
        }

        try:
            resp = self._session.get(api_url, headers=headers)
        except httpx.RequestError as exc:
            print(f"  [Zhilian] Request failed: {exc}")
            return None

        if resp.status_code != 200:
            print(f"  [Zhilian] HTTP {resp.status_code}: "
                  f"{resp.text[:200]}")
            return None

        try:
            data = resp.json()
        except json.JSONDecodeError:
            print(f"  [Zhilian] Invalid JSON: {resp.text[:200]}")
            return None

        body_len = len(resp.text)
        print(f"  [Zhilian] Response: {body_len} bytes")

        # fe-api response structure:
        # { "code": 200, "data": { "numTotal": N, "numFound": N,
        #   "results": [...], "isEndPage": 0/1 } }
        code = data.get("code")
        if code != 200:
            print(f"  [Zhilian] API code={code}, msg={data.get('message', '')}")
            return None

        inner = data.get("data", {})
        results = inner.get("results", [])
        is_end = inner.get("isEndPage", 0)

        if not results:
            num_total = inner.get("numTotal", 0)
            if is_end or num_total == 0:
                print(f"  [Zhilian] No results (numTotal={num_total}, "
                      f"isEndPage={is_end}).")
                return []
            print(f"  [Zhilian] ⚠️ Empty results but numFound="
                  f"{inner.get('numFound', '?')} — possible block.")
            return None

        print(f"  [Zhilian] Extracted {len(results)} jobs "
              f"(total available: {inner.get('numTotal', '?')}).")
        return results

    # ------------------------------------------------------------------
    # Response parsing
    # ------------------------------------------------------------------
    def _parse_api_item(self, item: dict) -> Job | None:
        """Parse a single job item from fe-api JSON into a Job model.

        Expected fe-api fields (may vary — handles multiple naming
        conventions AND nested structures, e.g. company:{name},
        city:{display}, workingExp:{name}, eduLevel:{name}):
          - title/jobName/positionName → title
          - companyName/company/brandName → company_name
          - salary/salaryDesc/salary60 → salary
          - city/areaDistrict/workCity → location
          - workingExp/experience/jobExperience → experience
          - eduLevel/education/degree → education
          - positionURL/jobUrl/jobHref → platform_url
        """
        try:
            def _s(keys: tuple[str, ...]) -> str:
                """Get a string field, unwrapping nested dicts.

                fe-api commonly nests values as {name: ...} or
                {display: ...} — flat .get() on those keys returns a dict,
                which previously got stringified into garbage text (or
                dropped the whole job when the key was missing).
                """
                for k in keys:
                    v = item.get(k)
                    if v is None:
                        continue
                    if isinstance(v, dict):
                        for sub in ("name", "display", "text", "value"):
                            sub_v = v.get(sub)
                            if isinstance(sub_v, str) and sub_v.strip():
                                return sub_v.strip()
                        continue
                    if isinstance(v, str):
                        return v.strip()
                    if v:  # numbers etc.
                        return str(v).strip()
                return ""

            title = _s(("title", "jobName", "positionName"))
            company = _s(("companyName", "company", "brandName"))
            salary = _s(("salary", "salaryDesc", "salary60"))
            location = _s(("city", "areaDistrict", "workCity"))
            experience = _s(("workingExp", "experience", "jobExperience"))
            education = _s(("eduLevel", "education", "degree"))

            # URL construction
            number = _s(("number", "positionId"))
            url = _s(("positionURL", "jobUrl", "jobHref", "jobDetailUrl"))
            if not url and number:
                url = (f"https://www.zhaopin.com/jobdetail/"
                       f"{number}.htm")

            # Description may be partial in search results
            description = _s(("description", "jobDescription", "jobContent"))

            if not title or not company:
                return None

            return Job(
                title=title,
                company_name=company,
                salary=salary,
                location=location,
                experience=experience,
                education=education,
                description=description,
                platform_url=url,
                source=self.platform_name,
                search_keyword=getattr(self, '_current_keyword', ''),
            )
        except Exception as exc:
            print(f"  [Zhilian] Parse error: {exc}")
            return None

    # ------------------------------------------------------------------
    # Browser launch
    # ------------------------------------------------------------------
    def _launch_browser(
        self, playwright, proxy: dict | None = None
    ) -> BrowserContext:
        """Launch a persistent-context Chromium with stealth patches.

        Sec-CH-UA is derived from the ACTUAL browser version after launch —
        a hardcoded version pool (v124/v126) contradicts the real
        User-Agent and is a classic bot fingerprint.
        """
        self._profile_dir.mkdir(parents=True, exist_ok=True)

        viewport = random.choice(_VIEWPORT_POOL)

        channel = self._scraper_cfg.browser_channel or None
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(self._profile_dir),
            headless=self._scraper_cfg.headless,
            channel=channel,
            viewport=viewport,
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
            proxy=proxy,
            extra_http_headers={
                "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-features=IsolateOrigins,site-per-process",
            ],
        )
        try:
            _real = context.browser.version  # e.g. "132.0.6834.83"
            _maj = _real.split(".")[0] if _real else ""
            if _maj:
                _brand = "Microsoft Edge" if (channel or "").lower() == "msedge" else "Google Chrome"
                context.set_extra_http_headers({
                    "sec-ch-ua": (
                        f'"Chromium";v="{_maj}", "{_brand}";v="{_maj}", "Not/A.Brand";v="99"'
                    ),
                    "sec-ch-ua-mobile": "?0",
                    "sec-ch-ua-platform": '"Windows"',
                    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
                })
        except Exception:
            pass
        Stealth().apply_stealth_sync(context)
        return context

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _random_delay(self, lo: float, hi: float) -> None:
        """Sleep for a random duration between *lo* and *hi* seconds."""
        time.sleep(random.uniform(lo, hi))

    def _get_proxy_config(self) -> dict | None:
        """Return the current proxy config (single or from rotation)."""
        if self._proxy_manager is not None:
            return self._proxy_manager.next_proxy()
        return self._single_proxy
